"""Evaluate frozen v3 with its same-run v2 intermediate as the paired baseline."""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.inference import InferenceConfig, RequirementClassifier, SYSTEM_PROMPT
from src.decision_policy import policy_hash
from src.analysis import analyze_requirements
from scripts.evaluate_semantic_policy import load_suites, checked_score, public_analysis


def suites_for_v3():
    demo, old, sources = load_suites()
    suites = {"document": old["document"], "known_regressions": old["known_regressions"],
              "previous_validation": old["new_validation"]}
    fresh = ROOT / "examples/relation-v3-validation.json"
    cases = json.loads(fresh.read_text(encoding="utf-8"))["cases"]
    suites["new_validation"] = [dict(case_id=r["id"], req_a_id=r["id"]+"A", req_b_id=r["id"]+"B",
                                      req_a_text=r["a"], req_b_text=r["b"], expected=r["label"], category=r["category"])
                                for r in cases]
    suites["new_validation_reversed"] = [dict(p, req_a_text=p["req_b_text"], req_b_text=p["req_a_text"],
                                               req_a_id=p["req_b_id"], req_b_id=p["req_a_id"])
                                         for p in suites["new_validation"]]
    targets = [(suite,p) for suite, pairs in suites.items() if suite in ("document","known_regressions","previous_validation")
               for p in pairs if p["case_id"] in ("DOC-000001","DEV-01","VAL-01","NEW-06","DEV-06","VAL-15")]
    suites["targets_single_reversed"] = [dict(p, req_a_text=p["req_b_text"], req_b_text=p["req_a_text"],
                                              req_a_id=p["req_b_id"], req_b_id=p["req_a_id"])
                                        for _,p in targets]
    sources["v3_validation"] = fresh
    guard = ROOT / "examples/relation-v3-guard-validation.json"
    if guard.is_file():
        guard_cases = json.loads(guard.read_text(encoding="utf-8"))["cases"]
        suites["guard_validation"] = [dict(case_id=r["id"], req_a_id=r["id"]+"A", req_b_id=r["id"]+"B",
                                           req_a_text=r["a"], req_b_text=r["b"], expected=r["label"], category=r["category"])
                                      for r in guard_cases]
        sources["guard_validation"] = guard
    return demo, suites, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--suites", nargs="+", help="Optional subset of named suites")
    parser.add_argument("--skip-document-analysis", action="store_true")
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    args.out.mkdir(parents=True)
    demo, suites, sources = suites_for_v3()
    if args.suites:
        unknown = set(args.suites) - suites.keys()
        if unknown:
            raise ValueError(f"Unknown suites: {sorted(unknown)}")
        suites = {name: suites[name] for name in args.suites}
    report = {"date":"2026-12-08", "annotation_status":"assistant_authored_synthetic_pending_human_review",
              "baseline_method":"v2 intermediate predictions captured within the same v3 run; not a separately timed v2 run",
              "previous_validation_usage":"Both prior validation sets are known development regressions in this iteration",
              "validation_usage":{"new_validation":"Rechecked development set after candidate exposed business-day regression",
                                    "guard_validation":"Development set: its G-09 error informed the final explicit-time-anchor guard; not held out"},
              "source_sha256":{name:hashlib.sha256(p.read_bytes()).hexdigest() for name,p in sources.items()},
              "policy_sha256":{p:policy_hash(p,SYSTEM_PROMPT) for p in ("function_v2","function_v3")},
              "suites":suites, "results":{}}
    classifier = RequirementClassifier(InferenceConfig(
        cache_dir=args.model_root/".cache/huggingface/hub", local_files_only=True,
        adapter=args.model_root/"artifacts/rfp3-qlora-relabelled-20261127/adapter",
        merge_adapter=True, decision_policy="function_v3"))
    report["environment"] = classifier.environment
    def write():
        (args.out/"evaluation.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    for suite,pairs in suites.items():
        batch = 1 if suite=="targets_single_reversed" else 4
        start = time.perf_counter()
        rows = classifier.predict_relations(pairs,batch_size=batch)
        before = [{**row, **row["equivalence_review"]["v2_prediction"]} for row in rows]
        result = {"batch_size":batch,"seconds":round(time.perf_counter()-start,3),
                  "before":checked_score(before,pairs),"after":checked_score(rows,pairs),
                  "predictions":rows,
                  "review_failures":sum(row["equivalence_review"]["status"]=="failed_kept_v2" for row in rows)}
        report["results"][suite]=result
        write()
        print(json.dumps({"suite":suite,"before":result["before"]["correct"],"after":result["after"]["correct"],
                          "total":len(pairs),"errors":result["after"]["errors"],"review_failures":result["review_failures"]}),flush=True)
    if not args.skip_document_analysis:
        result = public_analysis(analyze_requirements(demo,classifier,batch_size=4))
        (args.out/"improved-analysis.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(json.dumps({"groups":[g["req_ids"] for g in result["groups"]],"stats":result["stats"]}),flush=True)
    write()


if __name__=="__main__":
    main()
