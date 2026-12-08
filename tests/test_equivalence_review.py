import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from src import inference
from src.decision_policy import apply_policy, policy_hash


class EquivalenceReviewTests(unittest.TestCase):
    def test_explicit_different_reference_events_keep_v2(self):
        classifier = object.__new__(inference.RequirementClassifier)
        classifier.config = inference.InferenceConfig(decision_policy="function_v3")
        pair = dict(case_id="C", req_a_id="A", req_b_id="B", req_a_text="작업 요청 후 12시간 이내 처리", req_b_text="작업 승인 후 12시간 이내 처리")
        baseline = {**pair, "status": "ok", "pred_label": "유사·관련", "pred_reason": "기준 사건 차이"}
        for forward in (True, False):
            inputs = pair if forward else {**pair, "req_a_text":pair["req_b_text"], "req_b_text":pair["req_a_text"]}
            with patch.object(classifier, "_predict_semantic_batch", return_value=[{**baseline, **inputs}]), \
                    patch.object(classifier, "_generate_batch", side_effect=AssertionError("must retain v2")):
                row = classifier._predict_batch([inputs])[0]
            self.assertEqual(row["pred_label"], "유사·관련")
            self.assertEqual(row["equivalence_review"]["status"], "time_anchor_kept_v2")

    def test_business_day_pair_never_promoted_by_extra_equivalence_review(self):
        classifier = object.__new__(inference.RequirementClassifier)
        classifier.config = inference.InferenceConfig(decision_policy="function_v3")
        pair = dict(case_id="C", req_a_id="A", req_b_id="B", req_a_text="96시간 이내 처리", req_b_text="4영업일 이내 처리")
        baseline = {**pair, "status": "ok", "pred_label": "유사·관련", "pred_reason": "달력이 필요함"}
        for forward in (True, False):
            inputs = pair if forward else {**pair, "req_a_text":pair["req_b_text"], "req_b_text":pair["req_a_text"]}
            with patch.object(classifier, "_predict_semantic_batch", return_value=[{**baseline, **inputs}]), \
                    patch.object(classifier, "_generate_batch", side_effect=AssertionError("must retain v2")):
                row = classifier._predict_batch([inputs])[0]
            self.assertEqual(row["pred_label"], "유사·관련")
            self.assertEqual(row["equivalence_review"]["status"], "calendar_context_kept_v2")

    def test_strict_schema_and_false_hypothesis_does_not_assign_related(self):
        good = dict(reason="같은 의무", same_obligation=True, differences=[])
        self.assertTrue(inference.parse_equivalence_prediction(json.dumps(good))["equivalent"])
        for value in ({**good, "same_obligation": False}, {**good, "differences": ["권한이 다름"]}):
            parsed = inference.parse_equivalence_prediction(json.dumps(value))
            self.assertFalse(parsed["equivalent"])
            self.assertEqual(parsed["pred_label"], "")
        for value in ([], {**good, "label": "중복"}, {**good, "same_obligation": "true"},
                      {**good, "reason": " "}, {**good, "differences": "없음"}, {**good, "differences": [False]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                inference.parse_equivalence_prediction(json.dumps(value))
        with self.assertRaises(ValueError):
            inference.parse_equivalence_prediction('{"reason":"a","reason":"b","same_obligation":true,"differences":[]}')

    def test_comparison_normalization_preserves_source_and_excludes_gold(self):
        pair = dict(case_id="C", req_a_id="A", req_b_id="B", req_a_text="매일 새벽 2시에 백업한다.",
                    req_b_text="매일 오전 2시에 백업한다.", expected="SECRET", reason="SECRET")
        original = copy.deepcopy(pair)
        messages = apply_policy(inference.build_messages(pair), "function_v3")
        self.assertEqual(pair, original)
        self.assertNotIn("SECRET", json.dumps(messages))
        payload = json.loads(messages[-1]["content"])
        self.assertEqual(payload["requirement_a"]["text"], "매일 02:00에 백업한다.")
        self.assertEqual(payload["requirement_a"], payload["requirement_b"])
        self.assertIn("normalized mechanically", messages[0]["content"])
        unchanged = {**pair, "req_a_text": "원문 A", "req_b_text": "원문 B"}
        self.assertNotIn("normalized mechanically", apply_policy(inference.build_messages(unchanged), "function_v3")[0]["content"])
        history = json.loads((Path(__file__).resolve().parents[1]/"docs/semantic-review/evaluation.json").read_text(encoding="utf-8"))
        # Historical policies must remain reproducible after adding v3.
        self.assertEqual(policy_hash("function_v1", inference.SYSTEM_PROMPT),
                         "5c6d7cc1f9d2a1e513f0f66f5efd653ed15f8b24c5b3643c8f4d40e0334ac1a0")
        self.assertEqual(policy_hash("function_v2", inference.SYSTEM_PROMPT), history["policy_sha256"]["function_v2"])
        self.assertNotEqual(policy_hash("function_v2", inference.SYSTEM_PROMPT), policy_hash("function_v3", inference.SYSTEM_PROMPT))

    def test_confirmation_gating_failures_and_source_direction(self):
        classifier = object.__new__(inference.RequirementClassifier)
        classifier.config = inference.InferenceConfig(decision_policy="function_v3")
        pairs = [dict(case_id=str(i), req_a_id=f"A{i}", req_b_id=f"B{i}", req_a_text="새벽 2시에 백업한다.",
                      req_b_text="오전 2시에 백업한다.", req_a_source_location="p.1", req_b_source_location="p.2") for i in range(8)]
        baseline = [{**p, "pred_label": "유사·관련", "pred_reason": "기존 근거", "pred_diff_conditions": "기존 차이",
                     "status": "ok", "error": "", "raw_response": "old", "input_tokens": 30, "output_tokens": 10,
                     "decision_evidence_order": "reverse", "semantic_review": {"status": "complete",
                         "forward": {"relation_kind": "overlap"}, "reverse": {"relation_kind": "direct_link"}}} for p in pairs]
        baseline[4]["pred_label"] = "중복"
        baseline[5]["semantic_review"] = {"status": "complete", "forward": {"relation_kind": "independent"}, "reverse": {"relation_kind": "independent"}}
        baseline[6]["status"] = "error"
        baseline[7]["semantic_review"]["status"] = "failed_kept_primary"
        original = copy.deepcopy(baseline)
        calls = []
        def generate(inputs, policy):
            self.assertEqual(len(inputs), 1)
            self.assertEqual(policy, "function_v3")
            p = inputs[0]
            i = int(p["case_id"])
            reverse = p["req_a_id"].startswith("B")
            calls.append((i, reverse))
            if reverse:
                self.assertEqual(p["req_a_source_location"], "p.2")
            return [{**p, "status": "error" if i == 3 else "ok", "error": "bad JSON" if i == 3 else "",
                     "equivalent": not (i == 1 or (i == 2 and reverse)), "pred_reason": "동등 근거", "raw_response": "new",
                     "input_tokens": 20, "output_tokens": 5}]
        with patch.object(classifier, "_predict_semantic_batch", return_value=baseline), \
                patch.object(classifier, "_generate_batch", side_effect=generate):
            rows = classifier._predict_batch(pairs)
        self.assertEqual([r["equivalence_review"]["status"] for r in rows],
                         ["confirmed", "not_equivalent", "disagreed", "failed_kept_v2", "already_duplicate", "not_candidate", "primary_failed", "not_candidate"])
        self.assertEqual(calls, [(0, False), (0, True), (1, False), (2, False), (2, True), (3, False)])
        self.assertEqual(rows[0]["pred_label"], "중복")
        self.assertEqual(rows[0]["decision_evidence_order"], "forward")
        self.assertEqual(rows[0]["input_tokens"], 70)
        self.assertEqual(rows[0]["equivalence_review"]["v2_prediction"]["pred_label"], "유사·관련")
        self.assertEqual(rows[0]["req_a_text"], pairs[0]["req_a_text"])
        self.assertTrue(rows[0]["equivalence_review"]["forward"]["normalized_a"]["changes"])
        for i in range(1, 8):
            for key in ("pred_label", "pred_reason", "raw_response", "status", "decision_evidence_order"):
                self.assertEqual(rows[i][key], original[i][key])


if __name__ == "__main__":
    unittest.main()
