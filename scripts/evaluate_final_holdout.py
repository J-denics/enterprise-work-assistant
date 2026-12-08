"""One-shot evaluation of a frozen, newly authored requirement set. No tuning."""
import argparse
import copy
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.inference import InferenceConfig, RequirementClassifier, SYSTEM_PROMPT, build_messages
from src.decision_policy import apply_policy, policy_hash
from scripts.evaluate_semantic_policy import checked_score

LABELS = ("중복", "유사·관련", "무관")
DEFAULT_FREEZE = ROOT / "docs/final-validation-20261208/freeze.json"


def text_hash(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest()


def load_frozen(freeze_path, model_root):
    frozen = json.loads(freeze_path.read_text(encoding="utf-8"))
    for name, expected in frozen["files_sha256_lf"].items():
        if text_hash(ROOT / name) != expected:
            raise ValueError(f"Frozen file changed: {name}")
    if policy_hash("function_v3", SYSTEM_PROMPT) != frozen["policy_sha256"]:
        raise ValueError("Frozen inference policy changed")
    for name, expected in frozen["model_assets_sha256"].items():
        if hashlib.sha256((model_root/name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Frozen model asset changed: {name}")
    dataset = json.loads((ROOT/frozen["dataset"]).read_text(encoding="utf-8"))
    cases = dataset["cases"]
    if len(cases) != 30 or len({c["id"] for c in cases}) != 30:
        raise ValueError("Expected 30 distinct cases")
    if Counter(c["label"] for c in cases) != Counter({label:10 for label in LABELS}):
        raise ValueError("Expected ten cases per label")
    if any(not all(isinstance(c.get(k),str) and c[k].strip() for k in ("a","b","rationale","category")) for c in cases):
        raise ValueError("Missing source, annotation or category")
    by_id = {c["id"]:c for c in cases}
    if set(frozen["case_order"]) != set(by_id) or len(frozen["case_order"]) != 30:
        raise ValueError("Invalid frozen case order")
    return frozen, [by_id[key] for key in frozen["case_order"]]


def pairs_from_cases(cases, reverse=False):
    return [dict(case_id=c["id"],req_a_id=c["id"]+("B" if reverse else "A"),
                 req_b_id=c["id"]+("A" if reverse else "B"),
                 req_a_text=c["b"] if reverse else c["a"],req_b_text=c["a"] if reverse else c["b"],
                 expected=c["label"],category=c["category"]) for c in cases]


def model_inputs(pairs):
    # Explicit allowlist: annotations, categories and expected labels stay outside inference.
    return [{key:p[key] for key in ("case_id","req_a_id","req_b_id","req_a_text","req_b_text")} for p in pairs]


def metrics(rows, pairs):
    score = checked_score(rows, pairs)
    truth = {p["case_id"]:p["expected"] for p in pairs}
    confusion = {label:{pred:0 for pred in (*LABELS,"판정실패")} for label in LABELS}
    for row in rows:
        pred = row["pred_label"] if row["status"]=="ok" and row["pred_label"] in LABELS else "판정실패"
        confusion[truth[row["case_id"]]][pred] += 1
    for label in LABELS:
        predicted = sum(confusion[actual][label] for actual in LABELS)
        tp = confusion[label][label]
        score["per_class"][label].update(predicted=predicted,
            precision=tp/predicted if predicted else None,
            recall=tp/score["per_class"][label]["support"] if score["per_class"][label]["support"] else None)
    score["confusion_matrix"] = confusion
    score["duplicate_false_positives"] = [r["case_id"] for r in rows if r["status"]=="ok" and r["pred_label"]=="중복" and truth[r["case_id"]]!="중복"]
    return score


def summarize_suite(rows, pairs, elapsed, batches):
    baseline = [{**r, **r["equivalence_review"]["v2_prediction"]} for r in rows]
    truth = {p["case_id"]:p["expected"] for p in pairs}
    correct = lambda r: r["status"]=="ok" and r["pred_label"]==truth[r["case_id"]]
    return {"before":metrics(baseline,pairs), "after":metrics(rows,pairs),
            "improved":[r["case_id"] for b,r in zip(baseline,rows) if not correct(b) and correct(r)],
            "regressed":[r["case_id"] for b,r in zip(baseline,rows) if correct(b) and not correct(r)],
            "semantic_review_failures":sum(r.get("semantic_review",{}).get("status")=="failed_kept_primary" for r in rows),
            "equivalence_review_failures":sum(r["equivalence_review"]["status"]=="failed_kept_v2" for r in rows),
            "equivalence_status_counts":dict(Counter(r["equivalence_review"]["status"] for r in rows)),
            "seconds":round(elapsed,3),"batches":batches,"predictions":rows}


def summarize_orders(forward, reverse, pairs):
    if [r["case_id"] for r in forward] != [r["case_id"] for r in reverse]:
        raise ValueError("Order comparison requires matching case IDs")
    truth = {p["case_id"]:p["expected"] for p in pairs}
    consistent = lambda a,b: a["status"]==b["status"]=="ok" and a["pred_label"]==b["pred_label"]
    agreement = sum(consistent(a,b) for a,b in zip(forward,reverse))
    both_correct = sum(consistent(a,b) and a["pred_label"]==truth[a["case_id"]] for a,b in zip(forward,reverse))
    return {"unique_cases":len(pairs),"agreement":agreement,"agreement_rate":agreement/len(pairs),
            "both_directions_correct":both_correct,
            "disagreements":[{"case_id":a["case_id"],"forward":a["pred_label"],"reverse":b["pred_label"],
                              "forward_status":a["status"],"reverse_status":b["status"]}
                             for a,b in zip(forward,reverse) if not consistent(a,b)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root",type=Path,required=True)
    parser.add_argument("--freeze",type=Path,default=DEFAULT_FREEZE)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--preflight-only",action="store_true")
    args = parser.parse_args()
    frozen,cases = load_frozen(args.freeze,args.model_root)
    suites = {name:pairs_from_cases(cases,reverse=name=="reverse") for name in ("forward","reverse")}
    for pairs in suites.values():
        for pair in model_inputs(pairs):
            # Exercise serialization before loading weights; gold cannot enter the message builder.
            apply_policy(build_messages(pair),"function_v3")
    if args.preflight_only:
        print(json.dumps({"preflight":"passed","unique_cases":len(cases),"policy_sha256":frozen["policy_sha256"]}))
        return
    if args.out is None:
        raise ValueError("--out is required for model execution")
    args.out.mkdir(parents=True,exist_ok=False)
    run = {"date":"2026-12-08","started_utc":datetime.now(timezone.utc).isoformat(),
           "annotation_status":"assistant_authored_synthetic_pending_human_review",
           "inference_git_commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
           "frozen_protocol":frozen,"suites":suites,"results":{},"completed":False,
           "baseline_method":"v2 intermediate from the same run; not a separately timed v2 run",
           "no_post_result_policy_tuning":True}
    def write():
        (args.out/"evaluation.json").write_text(json.dumps(run,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    write()
    config = InferenceConfig(cache_dir=args.model_root/".cache/huggingface/hub",local_files_only=True,
                             adapter=args.model_root/"artifacts/rfp3-qlora-relabelled-20261127/adapter",
                             merge_adapter=True,decision_policy="function_v3",
                             max_new_tokens=frozen["max_new_tokens"],seed=frozen["generation_seed"])
    classifier = RequirementClassifier(config)
    metadata=copy.deepcopy(classifier.metadata)
    metadata["adapter"]="<MODEL_ROOT>/artifacts/rfp3-qlora-relabelled-20261127/adapter"
    metadata["adapter_training"]["dataset"]="<TRAINING_ROOT>/pairs_gt.csv"
    run["model"]=metadata
    if metadata["revision"] != frozen["base_revision"]:
        raise ValueError("Unexpected base-model revision")
    with classifier.classification_session():
        for name,pairs in suites.items():
            started=time.perf_counter(); rows=[]; batches=[]
            for offset in range(0,len(pairs),frozen["batch_size"]):
                batch=pairs[offset:offset+frozen["batch_size"]]
                tick=time.perf_counter()
                rows.extend(classifier.predict_relations(model_inputs(batch),batch_size=frozen["batch_size"]))
                batches.append({"case_ids":[p["case_id"] for p in batch],"seconds":round(time.perf_counter()-tick,3)})
                # Save partial raw evidence, but do not inspect metrics or select retries mid-run.
                run["in_progress"]={"suite":name,"predictions":rows,"batches":batches}; write()
                print(json.dumps({"suite":name,"completed":len(rows),"total":len(pairs)}),flush=True)
            run["results"][name]=summarize_suite(rows,pairs,time.perf_counter()-started,batches)
            run.pop("in_progress",None); write()
    load_frozen(args.freeze,args.model_root)
    run["order_check"]=summarize_orders(run["results"]["forward"]["predictions"],run["results"]["reverse"]["predictions"],suites["forward"])
    gates={}
    for name,result in run["results"].items():
        gates[name]={"at_least_27_of_30":result["after"]["correct"]>=27,
                     "no_duplicate_false_positives":not result["after"]["duplicate_false_positives"],
                     "no_final_classification_errors":result["after"]["errors"]==0,
                     "no_regression_against_v2":not result["regressed"]}
    gates["order_agreement_at_least_27_of_30"]=run["order_check"]["agreement"]>=27
    run["provisional_internal_gates"]=gates
    run["all_internal_gates_met"]=all(all(g.values()) if isinstance(g,dict) else g for g in gates.values())
    run.update(completed=True,finished_utc=datetime.now(timezone.utc).isoformat(),freeze_verified_after_run=True)
    write()
    print(json.dumps({"completed":True,"forward_correct":run["results"]["forward"]["after"]["correct"],
                      "reverse_correct":run["results"]["reverse"]["after"]["correct"],
                      "order_agreement":run["order_check"]["agreement"],"internal_gates_met":run["all_internal_gates_met"]}),flush=True)


if __name__=="__main__":
    main()
