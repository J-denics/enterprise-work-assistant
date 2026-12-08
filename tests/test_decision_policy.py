import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src import app, inference
from src.decision_policy import FUNCTION_EXAMPLES, apply_policy, policy_hash
from src.analysis import analyze_requirements
from test_app import create_adapter, sample_requirements, FakeClassifier


class DecisionPolicyTests(unittest.TestCase):
    def pair(self):
        return dict(case_id="C1", req_a_id="A", req_a_text="검토할 본문 A", req_b_id="B", req_b_text="검토할 본문 B",
                    label="SECRET_GOLD", reason="SECRET_REASON")

    def test_legacy_training_prompt_unchanged_and_new_input_excludes_gold(self):
        legacy = inference.build_messages(self.pair())
        self.assertEqual(legacy[0]["content"], inference.SYSTEM_PROMPT)
        messages = apply_policy(legacy, "function_v1")
        self.assertEqual(messages[-1], legacy[-1])
        self.assertNotIn("SECRET", json.dumps(messages))
        self.assertEqual(len(messages), 2 + len(FUNCTION_EXAMPLES) * 2)
        self.assertEqual(list(json.loads(messages[2]["content"])), ["reason", "diff_conditions", "label"])
        self.assertNotEqual(policy_hash("legacy", inference.SYSTEM_PROMPT), policy_hash("function_v1", inference.SYSTEM_PROMPT))

    def test_unknown_policy_rejected(self):
        with self.assertRaises(ValueError):
            inference.InferenceConfig(decision_policy="unknown")

    def test_quality_mode_does_not_stop_before_reason_or_use_sampled_single_pair(self):
        classifier = object.__new__(inference.RequirementClassifier)
        pair = self.pair()
        for policy in ("function_v1", "function_v2", "function_v3"):
            classifier.config = inference.InferenceConfig(decision_policy=policy)
            with self.subTest(policy=policy), patch.object(classifier, "predict_pairs", return_value=[{"complete": True}]) as full:
                self.assertEqual(classifier.predict_relations([pair], batch_size=2), [{"complete": True}])
                full.assert_called_with([pair], batch_size=2)
                self.assertEqual(classifier.predict_pair(pair), {"complete": True})
                full.assert_called_with([pair], batch_size=1)

    def test_same_weights_different_policy_reloads_slot(self):
        models = {"legacy": {"adapter": Path("adapter")},
                  "functional": {"adapter": Path("adapter"), "decision_policy": "function_v1"}}
        slot = app._ModelSlot()
        with patch.object(app, "selected_model", side_effect=models.__getitem__), \
                patch.object(inference, "RequirementClassifier", side_effect=lambda config: FakeClassifier()) as loader:
            slot.load("legacy")
            slot.load("functional")
            self.assertEqual(loader.call_count, 2)
            self.assertEqual(loader.call_args.args[0].decision_policy, "function_v1")
            slot.load("functional")
            self.assertEqual(loader.call_count, 2)

    def test_document_quality_policy_reports_actual_full_generation_without_detail_flag(self):
        classifier = FakeClassifier()
        classifier.config = inference.InferenceConfig(decision_policy="function_v1")
        with patch.object(classifier, "predict_relations", create=True, side_effect=AssertionError("prefix mode")):
            result = analyze_requirements(sample_requirements(), classifier, detailed_pairs=False)
        self.assertEqual(result["run"]["pair_inference_method"], "predict_pairs")
        self.assertEqual(result["run"]["pair_explanations"], "generated")
        self.assertIsNone(result["run"]["document_generation"]["relation_max_new_tokens"])

    def test_function_model_default_uses_full_comparisons_and_never_legacy_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = create_adapter(Path(directory) / "latest", "a" * 64)
            classifier = FakeClassifier()
            with patch.object(app, "LATEST_ADAPTER", adapter), \
                    patch.object(app, "PREVIOUS_ADAPTER", Path(directory) / "missing"), \
                    patch.object(app, "parse_rfp", return_value=sample_requirements()), \
                    patch.object(app, "load_classifier", return_value=classifier), \
                    patch.object(app, "render_model_comparison") as old_scores:
                at = AppTest.from_string("from src.app import main\nmain()", default_timeout=15).run()
                self.assertEqual(at.selectbox(key="analysis_model_choice").value, "equivalence")
                old_scores.assert_not_called()
                at.file_uploader[0].set_value(("example.pdf", b"content", "application/pdf")).run()
                at.button[0].click().run()
                at.button[1].click().run()
                self.assertFalse(at.exception)
                result = at.session_state["analysis_result"]
                self.assertTrue(result["run"]["detailed_pairs_requested"])
                self.assertEqual(result["run"]["pair_inference_method"], "predict_pairs")
                at.selectbox(key="analysis_model_choice").set_value("latest").run()
                self.assertNotIn("analysis_result", at.session_state)


if __name__ == "__main__":
    unittest.main()
