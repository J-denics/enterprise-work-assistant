"""Compare frozen policies with exact source/order/batch settings; no training."""

import argparse
import hashlib
import json
import sys
import time
import gc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analysis import make_pairs, analyze_requirements
from src.inference import InferenceConfig, RequirementClassifier
from src.decision_policy import policy_hash
from src.inference import SYSTEM_PROMPT


def score(rows, pairs):
    expected = {pair["case_id"]: pair["expected"] for pair in pairs}
    errors = sum(row["status"] != "ok" for row in rows)
    correct = sum(row["status"] == "ok" and row["pred_label"] == expected[row["case_id"]] for row in rows)
    per_class = {}
    for label in ("중복", "유사·관련", "무관"):
        tp = sum(row["status"] == "ok" and row["pred_label"] == label and expected[row["case_id"]] == label for row in rows)
        predicted = sum(row["status"] == "ok" and row["pred_label"] == label for row in rows)
        support = sum(value == label for value in expected.values())
        per_class[label] = {"support": support, "correct": tp,
                            "f1": 2 * tp / (support + predicted) if support + predicted else 0.0}
    return {"total": len(pairs), "correct": correct, "errors": errors,
            "accuracy": correct / len(pairs), "macro_f1": sum(value["f1"] for value in per_class.values()) / 3,
            "per_class": per_class,
            "incorrect": [{"case_id": row["case_id"], "expected": expected[row["case_id"]],
                           "predicted": row["pred_label"], "status": row["status"]}
                          for row in rows if row["status"] != "ok" or row["pred_label"] != expected[row["case_id"]]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    args.out.mkdir(parents=True)
    demo = json.loads((ROOT / "docs/ui-review/analysis.json").read_text(encoding="utf-8"))["requirements"]
    document = make_pairs(demo)
    for pair in document:
        ids = {pair["req_a_id"], pair["req_b_id"]}
        pair["expected"] = ("중복" if ids == {"REQ-001", "REQ-002"} else
                            "유사·관련" if ids == {"REQ-003", "REQ-004"} else "무관")
    dataset = ROOT / "examples/relation-evaluation.json"
    cases = json.loads(dataset.read_text(encoding="utf-8"))["cases"]
    suites = {"document": document}
    for suite in ("development", "validation"):
        suites[suite] = [{"case_id": row["id"], "req_a_id": row["id"] + "A", "req_b_id": row["id"] + "B",
                          "req_a_text": row["a"], "req_b_text": row["b"], "expected": row["label"]}
                         for row in cases if row["suite"] == suite]
    report = {"date": "2026-12-08", "batch_size": 4, "annotation_status": "assistant_authored_pending_human_review",
              "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
              "policy_sha256": policy_hash("function_v1", SYSTEM_PROMPT), "suites": suites, "runs": {}}

    def write():
        (args.out / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Preserve old settings while changing only the explicit decision policy/mode.
    for name, policy, merge in (("legacy_merged", "legacy", True),
                                ("function_merged", "function_v1", True),
                                ("function_separate", "function_v1", False)):
        classifier = RequirementClassifier(InferenceConfig(
            cache_dir=args.model_root / ".cache/huggingface/hub", local_files_only=True,
            adapter=args.model_root / "artifacts/rfp3-qlora-relabelled-20261127/adapter",
            merge_adapter=merge, decision_policy=policy))
        run = {"policy": policy, "merged": merge, "environment": classifier.environment, "results": {}}
        report["runs"][name] = run
        selected_suites = suites if name != "function_separate" else {"document": document}
        for suite, pairs in selected_suites.items():
            started = time.perf_counter()
            rows = classifier.predict_relations(pairs, batch_size=4)
            run["results"][suite] = {"seconds": round(time.perf_counter() - started, 3),
                                     "score": score(rows, pairs), "predictions": rows}
            write()
            print(json.dumps({"run": name, "suite": suite, **run["results"][suite]["score"]}, ensure_ascii=False), flush=True)
        if name == "function_merged":
            result = analyze_requirements(demo, classifier, batch_size=4, detailed_pairs=True)
            # Retain useful model provenance without publishing local absolute paths.
            result["run"]["model"]["adapter"] = "<MODEL_ROOT>/artifacts/rfp3-qlora-relabelled-20261127/adapter"
            result["run"]["model"]["adapter_training"]["dataset"] = "<TRAINING_ROOT>/pairs_gt.csv"
            (args.out / "improved-analysis.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            print(json.dumps({"group_ids": [group["req_ids"] for group in result["groups"]], "stats": result["stats"]}, ensure_ascii=False), flush=True)
        del classifier
        gc.collect()
        import torch
        torch.cuda.empty_cache()
    write()


if __name__ == "__main__":
    main()
