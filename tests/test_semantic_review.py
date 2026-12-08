import copy
import json
import unittest
from unittest.mock import patch

from src import inference
from src.decision_policy import apply_policy, policy_hash


class SemanticReviewTests(unittest.TestCase):
    def test_schema_rejects_malformed_and_unrecognized_review_without_guessing(self):
        valid = dict(reason="원문 비교", diff_conditions="비교한 조건", relation_kind="equivalent")
        result = inference.parse_semantic_prediction(json.dumps(valid))
        self.assertEqual(result["relation_kind"], "equivalent")
        self.assertEqual(result["pred_diff_conditions"], "비교한 조건")
        invalid = [[], {**valid, "label": "중복"}, {**valid, "relation_kind": "maybe"},
                   {**valid, "reason": ""}, {**valid, "diff_conditions": None}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                inference.parse_semantic_prediction(json.dumps(value))
        with self.assertRaises(ValueError):
            inference.parse_semantic_prediction('{"reason":"a","reason":"b","diff_conditions":"없음","relation_kind":"equivalent"}')

    def test_review_keeps_source_and_gold_out_of_model_messages(self):
        pair = dict(case_id="C", req_a_id="A", req_b_id="B", req_a_text="조건 A", req_b_text="조건 B", expected="SECRET")
        old = inference.build_messages(pair)
        messages = apply_policy(old, "function_v2")
        self.assertEqual(messages[-1], old[-1])
        self.assertNotIn("SECRET", json.dumps(messages))
        self.assertNotEqual(policy_hash("function_v1", inference.SYSTEM_PROMPT), policy_hash("function_v2", inference.SYSTEM_PROMPT))
        self.assertEqual(policy_hash("function_v1", inference.SYSTEM_PROMPT),
                         "5c6d7cc1f9d2a1e513f0f66f5efd653ed15f8b24c5b3643c8f4d40e0334ac1a0")

    def test_review_preserves_uncertain_or_failed_primary_and_checks_both_input_orders(self):
        classifier = object.__new__(inference.RequirementClassifier)
        classifier.config = inference.InferenceConfig(decision_policy="function_v2")
        pairs = [dict(case_id=str(i), req_a_id=f"A{i}", req_b_id=f"B{i}",
                      req_a_text=f"첫 원문 {i}", req_b_text=f"둘째 원문 {i}",
                      req_a_source_location="p.1", req_b_source_location="p.2") for i in range(7)]
        original = copy.deepcopy(pairs)
        labels = ["유사·관련", "무관", "유사·관련", "유사·관련", "", "중복", "무관"]
        calls = []
        def generate(inputs, policy):
            calls.append((copy.deepcopy(inputs), policy))
            if len(calls) == 1:
                return [{**p, "pred_label": label, "pred_reason": "1차 근거", "pred_diff_conditions": "1차 차이",
                         "raw_response": "primary", "status": "error" if i == 4 else "ok", "error": "failed" if i == 4 else "",
                         "input_tokens": 10, "output_tokens": 5} for i, (p, label) in enumerate(zip(inputs, labels))]
            kinds = (['equivalent', 'direct_link', 'equivalent', 'equivalent', 'direct_link', 'independent']
                     if len(calls) == 2 else ['equivalent', 'independent', 'overlap', 'equivalent', 'independent', 'direct_link'])
            return [{**p, "status": "error" if len(calls) == 2 and i == 3 else "ok", "error": "bad JSON" if i == 3 else "",
                     "relation_kind": kind, "pred_label": "中", "pred_reason": "연결 근거", "pred_diff_conditions": "원래 비교 문구",
                     "raw_response": "review", "input_tokens": 20, "output_tokens": 8}
                    for i, (p, kind) in enumerate(zip(inputs, kinds))]
        with patch.object(classifier, "_generate_batch", side_effect=generate):
            rows = classifier._predict_batch(pairs)
        self.assertEqual(pairs, original)
        self.assertEqual([r["pred_label"] for r in rows], ["중복", "유사·관련", "유사·관련", "유사·관련", "", "중복", "유사·관련"])
        self.assertEqual(rows[0]["pred_diff_conditions"], "없음")
        self.assertEqual(rows[0]["semantic_review"]["forward"]["pred_diff_conditions"], "원래 비교 문구")
        self.assertEqual(rows[0]["input_tokens"], 50)
        self.assertEqual(rows[3]["semantic_review"]["status"], "failed_kept_primary")
        self.assertEqual(rows[3]["pred_reason"], "1차 근거")
        self.assertEqual(rows[4]["status"], "error")
        self.assertEqual(rows[6]["decision_evidence_order"], "reverse")
        self.assertEqual([r["case_id"] for r in rows], [p["case_id"] for p in pairs])
        for forward, reverse in zip(calls[1][0], calls[2][0]):
            self.assertEqual(reverse["req_a_text"], forward["req_b_text"])
            self.assertEqual(reverse["req_a_id"], forward["req_b_id"])
            self.assertEqual(reverse["req_a_source_location"], "p.2")


if __name__ == "__main__":
    unittest.main()
