"""CPU-only tests of LoRA state transitions and exact base-weight restoration."""

import unittest

from src.adapter_merging import ExactAdapterMerge

try:
    import torch
    from peft.tuners.lora.layer import Linear
except ImportError:
    torch = None


if torch is not None:
    class TinyAdapterModel(torch.nn.Module):
        def __init__(self, bias=False):
            super().__init__()
            self.layers = torch.nn.ModuleList([
                Linear(torch.nn.Linear(4, 4, bias=bias, dtype=torch.bfloat16),
                       "default", r=2, lora_alpha=3, lora_dropout=0.0)
                for _ in range(2)
            ])
            with torch.no_grad():
                for index, layer in enumerate(self.layers):
                    layer.get_base_layer().weight.copy_(torch.linspace(-0.37, 0.43, 16).reshape(4, 4))
                    layer.lora_A["default"].weight.fill_(0.17 + 0.01 * index)
                    layer.lora_B["default"].weight.fill_(0.13 + 0.01 * index)
            self.merge_calls = self.unmerge_calls = 0
            self.fail_merge = self.fail_unmerge = False
            self.eval()

        def merge_adapter(self, safe_merge=False):
            self.merge_calls += 1
            if not safe_merge:
                raise AssertionError("Safe merge is required")
            for index, layer in enumerate(self.layers):
                layer.merge(safe_merge=safe_merge)
                if self.fail_merge and index == 0:
                    raise ValueError("simulated partial merge")

        def unmerge_adapter(self):
            self.unmerge_calls += 1
            if self.fail_unmerge:
                raise RuntimeError("simulated unmerge failure")
            for layer in self.layers:
                if layer.merged:
                    layer.unmerge()

        def originals(self):
            return [layer.get_base_layer().weight.detach().clone() for layer in self.layers]


@unittest.skipIf(torch is None, "optional inference dependencies are not installed")
class AdapterMergingTests(unittest.TestCase):
    def assert_restored(self, model, originals):
        for layer, original in zip(model.layers, originals, strict=True):
            self.assertTrue(torch.equal(layer.get_base_layer().weight, original))
            self.assertFalse(layer.merged)

    def test_nested_session_merges_once_and_restores_exactly_across_repeated_cycles(self):
        model = TinyAdapterModel()
        originals = model.originals()
        controller = ExactAdapterMerge(model)
        for cycle in range(3):
            with controller.session():
                self.assertTrue(controller.active)
                self.assertTrue(all(layer.merged for layer in model.layers))
                with controller.session():
                    self.assertEqual(model.merge_calls, cycle + 1)
                    self.assertEqual(model.unmerge_calls, cycle)
                self.assertTrue(controller.active)
            self.assertFalse(controller.active)
            self.assertFalse(controller.unusable)
            self.assertFalse(controller._snapshots)
            self.assert_restored(model, originals)
        self.assertEqual((model.merge_calls, model.unmerge_calls), (3, 3))
        self.assertEqual(controller.last_snapshot_bytes, 64)

    def test_cpu_snapshot_does_not_alias_mutated_weight(self):
        model = TinyAdapterModel()
        originals = model.originals()
        controller = ExactAdapterMerge(model)
        with controller.session():
            for (parameter, saved), original in zip(controller._snapshots, originals, strict=True):
                self.assertEqual(saved.device.type, "cpu")
                self.assertNotEqual(parameter.data_ptr(), saved.data_ptr())
                self.assertTrue(torch.equal(saved, original))
                self.assertFalse(torch.equal(parameter, saved))
        self.assert_restored(model, originals)

    def test_inference_failure_and_keyboard_interrupt_restore_before_propagating(self):
        for error in (RuntimeError("inference failed"), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                model = TinyAdapterModel()
                originals = model.originals()
                controller = ExactAdapterMerge(model)
                with self.assertRaises(type(error)):
                    with controller.session():
                        with controller.session():
                            raise error
                self.assert_restored(model, originals)
                self.assertFalse(controller.active)
                self.assertFalse(controller.unusable)
                self.assertFalse(controller._snapshots)

    def test_partially_failed_merge_restores_every_base_weight(self):
        model = TinyAdapterModel()
        originals = model.originals()
        controller = ExactAdapterMerge(model)
        model.fail_merge = True
        with self.assertRaisesRegex(ValueError, "partial merge"):
            with controller.session():
                self.fail("The session body must not run after a failed merge")
        self.assert_restored(model, originals)
        self.assertFalse(controller._snapshots)
        model.fail_merge = False
        with controller.session():
            pass
        self.assert_restored(model, originals)

    def test_failed_unmerge_restores_weights_but_poisons_reuse(self):
        model = TinyAdapterModel()
        originals = model.originals()
        controller = ExactAdapterMerge(model)
        model.fail_unmerge = True
        with self.assertRaisesRegex(RuntimeError, "복원에 실패"):
            with controller.session():
                pass
        for layer, original in zip(model.layers, originals, strict=True):
            self.assertTrue(torch.equal(layer.get_base_layer().weight, original))
        self.assertTrue(controller.unusable)
        self.assertFalse(controller.active)
        with self.assertRaisesRegex(RuntimeError, "사용할 수 없는"):
            with controller.session():
                self.fail("Poisoned state cannot be reused")

    def test_unsupported_states_are_rejected_before_mutating_weights(self):
        for state in ("bias", "training", "disabled", "merged", "variant"):
            with self.subTest(state=state):
                model = TinyAdapterModel(bias=state == "bias")
                if state == "training":
                    model.train()
                elif state == "disabled":
                    model.layers[0].enable_adapters(False)
                elif state == "merged":
                    model.layers[0].merge(safe_merge=True)
                elif state == "variant":
                    model.layers[0].lora_variant["default"] = object()
                originals = model.originals()
                with self.assertRaises(ValueError):
                    with ExactAdapterMerge(model).session():
                        self.fail("Unsupported states must not enter")
                self.assertEqual(model.merge_calls, 0)
                for layer, original in zip(model.layers, originals, strict=True):
                    self.assertTrue(torch.equal(layer.get_base_layer().weight, original))

    def test_restore_is_needed_because_naive_bf16_unmerge_changes_weights(self):
        model = TinyAdapterModel()
        originals = model.originals()
        model.merge_adapter(safe_merge=True)
        model.unmerge_adapter()
        self.assertTrue(any(not torch.equal(layer.get_base_layer().weight, original)
                            for layer, original in zip(model.layers, originals, strict=True)))

    def test_distinct_lora_layers_sharing_base_parameter_are_rejected_before_merge(self):
        model = TinyAdapterModel()
        model.layers[1].get_base_layer().weight = model.layers[0].get_base_layer().weight
        originals = model.originals()
        controller = ExactAdapterMerge(model)
        with self.assertRaisesRegex(ValueError, "가중치를 공유"):
            with controller.session():
                self.fail("Shared base weights must not enter merged execution")
        self.assertEqual((model.merge_calls, model.unmerge_calls), (0, 0))
        self.assertFalse(controller.active)
        self.assertFalse(controller._snapshots)
        self.assert_restored(model, originals)


if __name__ == "__main__":
    unittest.main()
