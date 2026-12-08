"""Compare v1/v2 on known regressions and a separately frozen synthetic set."""

import argparse
import gc
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analysis import make_pairs, analyze_requirements
from src.inference import InferenceConfig, RequirementClassifier, SYSTEM_PROMPT
from src.decision_policy import policy_hash
from scripts.evaluate_function_policy import score


def load_suites():
    demo = json.loads((ROOT / "docs/ui-review/analysis.json").read_text(encoding="utf-8"))["requirements"]
    document = make_pairs(demo)
    for pair in document:
        ids = {pair["req_a_id"], pair["req_b_id"]}
        pair["expected"] = ("중복" if ids == {"REQ-001", "REQ-002"} else
                            "유사·관련" if ids == {"REQ-003", "REQ-004"} else "무관")
    suites = {"document": document}
    sources = {"known_regressions": ROOT / "examples/relation-evaluation.json",
               "new_validation": ROOT / "examples/relation-v2-validation.json"}
    for suite, path in sources.items():
        cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
        suites[suite] = [{"case_id": row["id"], "req_a_id": row["id"] + "A", "req_b_id": row["id"] + "B",
                          "req_a_text": row["a"], "req_b_text": row["b"], "expected": row["label"],
                          "category": row.get("category", "previously_seen")}
                         for row in cases]
    suites["new_validation_reversed"] = [
        {**row, "req_a_id": row["req_b_id"], "req_b_id": row["req_a_id"],
         "req_a_text": row["req_b_text"], "req_b_text": row["req_a_text"]}
        for row in suites["new_validation"]]
    return demo, suites, sources


def checked_score(rows, pairs):
    if [row["case_id"] for row in rows] != [pair["case_id"] for pair in pairs]:
        raise ValueError("Missing, reordered or repeated predictions")
    result = score(rows, pairs)
    categories = {p.get("category", "document") for p in pairs}
    result["by_category"] = {}
    for category in sorted(categories):
        selected = [(r, p) for r, p in zip(rows, pairs) if p.get("category", "document") == category]
        result["by_category"][category] = score([r for r, _ in selected], [p for _, p in selected])
    return result


def public_analysis(result):
    result["run"]["model"]["adapter"] = "<MODEL_ROOT>/artifacts/rfp3-qlora-relabelled-20261127/adapter"
    result["run"]["model"]["adapter_training"]["dataset"] = "<TRAINING_ROOT>/pairs_gt.csv"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    args.out.mkdir(parents=True)
    demo, suites, sources = load_suites()
    report = {"date": "2026-12-08", "batch_size": 4,
              "annotation_status": "assistant_authored_synthetic_pending_human_review",
              "previous_validation_usage": "Known development regressions for this iteration",
              "source_sha256": {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in sources.items()},
              "policy_sha256": {policy: policy_hash(policy, SYSTEM_PROMPT) for policy in ("function_v1", "function_v2")},
              "suites": suites, "runs": {}}

    def write():
        (args.out / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for policy, merge in (("function_v1", True), ("function_v2", True), ("function_v2", False)):
        name = policy + ("_merged" if merge else "_separate")
        classifier = RequirementClassifier(InferenceConfig(
            cache_dir=args.model_root / ".cache/huggingface/hub", local_files_only=True,
            adapter=args.model_root / "artifacts/rfp3-qlora-relabelled-20261127/adapter",
            merge_adapter=merge, decision_policy=policy))
        run = {"environment": classifier.environment, "policy": policy, "merged": merge, "results": {}}
        report["runs"][name] = run
        selected = suites if merge else {"document": suites["document"], "known_regressions": suites["known_regressions"]}
        for suite, pairs in selected.items():
            started = time.perf_counter()
            rows = classifier.predict_relations(pairs, batch_size=4)
            run["results"][suite] = {"seconds": round(time.perf_counter() - started, 3),
                                     "score": checked_score(rows, pairs), "predictions": rows}
            write()
            print(json.dumps({"run": name, "suite": suite, **run["results"][suite]["score"]}, ensure_ascii=False), flush=True)
        if policy == "function_v2" and merge:
            result = public_analysis(analyze_requirements(demo, classifier, batch_size=4))
            (args.out / "improved-analysis.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"group_ids": [g["req_ids"] for g in result["groups"]], "stats": result["stats"]}, ensure_ascii=False), flush=True)
        del classifier
        gc.collect()
        import torch
        torch.cuda.empty_cache()
    write()


if __name__ == "__main__":
    main()
