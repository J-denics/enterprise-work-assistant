import threading
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.analysis import analyze_requirements
from src.inference import InferenceConfig, RequirementClassifier


class Sessions:
    def __init__(self):
        self.depth = self.entered = self.restored = 0
        self.unusable = False

    @property
    def active(self):
        return bool(self.depth)

    @contextmanager
    def session(self):
        if not self.depth:
            self.entered += 1
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1
            if not self.depth:
                self.restored += 1


def rows():
    return [{"req_id": f"R{i}", "req_text": f"접속 이력을 {i}년 보관", "source_location": f"p.{i}"}
            for i in (1, 2, 3)]


def classifier():
    model = RequirementClassifier.__new__(RequirementClassifier)
    model.config = InferenceConfig()
    model._generation_lock = threading.RLock()
    model._adapter_merge = Sessions()
    model.metadata = {"adapter_execution": {"pair_mode": "merged"}}

    def classify(batch):
        if not model._adapter_merge.active:
            raise AssertionError("batch executed without the merge session")
        return [{**p, "status": "ok", "error": "", "pred_label": "유사·관련",
                 "pred_reason": "", "pred_diff_conditions": "", "explanation_status": "not_requested",
                 "response_format": "label_prefix"} for p in batch]

    model._predict_relation_batch = classify
    model._predict_batch = classify
    model._predict_pair = lambda p: classify([p])[0]
    return model


class MergedExecutionTests(unittest.TestCase):
    def test_document_uses_one_session_and_restores_before_summary(self):
        model = classifier()

        def summary(_):
            self.assertFalse(model._adapter_merge.active)
            self.assertEqual(model._adapter_merge.restored, 1)
            return {"title_unit_id": "U001", "summary_unit_ids": ["U001"]}

        model.generate_group_summary = Mock(side_effect=summary)
        result = analyze_requirements(rows(), model, batch_size=1)
        self.assertEqual((model._adapter_merge.entered, model._adapter_merge.restored), (1, 1))
        self.assertEqual(result["stats"]["successful_pairs"], 3)
        model.generate_group_summary.assert_called_once()

    def test_progress_cancellation_restores_the_document_session(self):
        model = classifier()
        def cancel(*_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            analyze_requirements(rows(), model, progress_callback=cancel, batch_size=1)
        self.assertFalse(model._adapter_merge.active)
        self.assertEqual((model._adapter_merge.entered, model._adapter_merge.restored), (1, 1))

    def test_all_public_prediction_methods_nest_and_empty_batch_does_not_merge(self):
        model = classifier()
        pair = {"case_id": "C1", "req_a_id": "A", "req_a_text": "one", "req_b_id": "B", "req_b_text": "two"}
        self.assertEqual(model.predict_relations([]), [])
        self.assertEqual(model.predict_pairs([]), [])
        self.assertEqual(model._adapter_merge.entered, 0)
        with model.classification_session():
            model.predict_pair(pair)
            model.predict_pairs([pair])
            model.predict_relations([pair])
        self.assertEqual((model._adapter_merge.entered, model._adapter_merge.restored), (1, 1))

    def test_summary_rejects_active_or_unusable_controller_before_generation(self):
        model = classifier()
        model.tokenizer = Mock()
        with patch.dict("sys.modules", {"torch": SimpleNamespace()}):
            for active, unusable in ((1, False), (0, True)):
                model._adapter_merge.depth, model._adapter_merge.unusable = active, unusable
                with self.assertRaisesRegex(RuntimeError, "복원이 끝나기 전"):
                    model.generate_group_summary(rows())
        model.tokenizer.apply_chat_template.assert_not_called()

    def test_merge_configuration_is_explicit_and_validated(self):
        self.assertFalse(InferenceConfig().merge_adapter)
        self.assertTrue(InferenceConfig(merge_adapter=True).merge_adapter)
        with self.assertRaisesRegex(ValueError, "merge_adapter"):
            InferenceConfig(merge_adapter="true")


if __name__ == "__main__":
    unittest.main()
