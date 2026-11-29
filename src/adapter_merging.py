"""Temporarily merge ordinary LoRA weights and restore the exact base afterward.

BF16 addition followed by subtraction does not recover the original weights.
Keep one CPU copy of adapted base weights while classifying, then restore those
bytes before a base-model summary. There is never a second GPU model here.
"""

from contextlib import contextmanager
from threading import RLock
from time import perf_counter


class ExactAdapterMerge:
    """A nestable, locked classification session for inference-only LoRA models.

The outermost session owns the snapshots and the merge. It restores the model
on success, inference failure, cancellation, or a partially failed merge. If
cleanup itself fails, the controller is unusable and the caller must discard
the classifier instead of using possibly inconsistent adapter state.
"""

    def __init__(self, model):
        self.model = model
        self._lock = RLock()
        self._depth = 0
        self._unusable = False
        self._snapshots = []
        self.last_snapshot_bytes = 0
        self.last_merge_seconds = 0.0
        self.last_restore_seconds = 0.0

    @property
    def active(self):
        return self._depth > 0

    @property
    def unusable(self):
        return self._unusable

    def _layers(self):
        import torch
        from peft.tuners.lora.layer import Linear, LoraLayer

        if not callable(getattr(self.model, "merge_adapter", None)) or not callable(
                getattr(self.model, "unmerge_adapter", None)):
            raise ValueError("Adapter 병합·복원 API가 없는 모델입니다.")
        if self.model.training:
            raise ValueError("Adapter 병합 가속은 eval 모드에서만 사용할 수 있습니다.")
        configurations = getattr(self.model, "peft_config", {})
        for config in configurations.values():
            if (str(config.peft_type) not in {"LORA", "PeftType.LORA"}
                    or config.bias != "none" or config.modules_to_save
                    or getattr(config, "lora_bias", False)
                    or getattr(config, "use_dora", False)
                    or getattr(config, "alora_invocation_tokens", None)
                    or getattr(config, "target_parameters", None)):
                raise ValueError("일반 bias-free Linear LoRA만 병합 가속을 지원합니다.")
        layers = [module for module in self.model.modules() if isinstance(module, LoraLayer)]
        if not layers:
            raise ValueError("병합할 LoRA Linear 계층이 없습니다.")
        base_parameters = set()
        for layer in layers:
            if not isinstance(layer, Linear) or type(layer.get_base_layer()) is not torch.nn.Linear:
                raise ValueError("일반 Linear 외의 LoRA 계층은 병합 가속을 지원하지 않습니다.")
            base = layer.get_base_layer()
            active = layer.active_adapters
            if (len(active) != 1 or active[0] not in layer.lora_A
                    or layer.lora_variant or layer.fan_in_fan_out
                    or any(layer.lora_bias.values()) or base.bias is not None
                    or not base.weight.is_floating_point()):
                raise ValueError("일반 bias-free Linear LoRA만 병합 가속을 지원합니다.")
            if layer.merged or layer.disable_adapters:
                raise ValueError("이미 병합되었거나 비활성화된 Adapter는 가속할 수 없습니다.")
            if id(base.weight) in base_parameters:
                # Distinct LoRA layers sharing one Parameter would both add their
                # deltas to it, affecting each other's merged forward passes.
                raise ValueError("기본 가중치를 공유하는 LoRA 계층은 병합 가속을 지원하지 않습니다.")
            base_parameters.add(id(base.weight))
        return layers

    def _restore(self, layers):
        import torch

        started = perf_counter()
        errors = []
        # Even if unmerge fails, attempt to restore every saved parameter. Adapter
        # flags may still be inconsistent, so any cleanup failure poisons reuse.
        try:
            self.model.unmerge_adapter()
        except BaseException as error:
            errors.append(error)
        with torch.no_grad():
            for parameter, original in self._snapshots:
                try:
                    parameter.copy_(original)
                except BaseException as error:
                    errors.append(error)
        if any(layer.merged for layer in layers):
            errors.append(RuntimeError("Adapter 병합 상태가 해제되지 않았습니다."))
        self.last_restore_seconds = perf_counter() - started
        if errors:
            self._unusable = True
            raise RuntimeError("Adapter 기본 가중치 복원에 실패했습니다. 모델을 다시 불러와야 합니다.") from errors[0]
        self._snapshots = []

    @contextmanager
    def session(self):
        import torch

        with self._lock:
            if self._unusable:
                raise RuntimeError("복원 실패로 사용할 수 없는 모델입니다. 모델을 다시 불러오세요.")
            if self._depth:
                self._depth += 1
                try:
                    yield self
                finally:
                    self._depth -= 1
                return

            layers = self._layers()
            seen, snapshots = set(), []
            for layer in layers:
                parameter = layer.get_base_layer().weight
                if id(parameter) not in seen:
                    seen.add(id(parameter))
                    # copy=True matters for CPU execution too: a mere .cpu()
                    # would alias and be mutated by the subsequent merge.
                    snapshots.append((parameter, parameter.detach().to(device="cpu", copy=True)))
            self._snapshots = snapshots
            self.last_snapshot_bytes = sum(original.numel() * original.element_size()
                                           for _, original in snapshots)
            self._depth = 1
            try:
                started = perf_counter()
                try:
                    with torch.no_grad():
                        self.model.merge_adapter(safe_merge=True)
                finally:
                    self.last_merge_seconds = perf_counter() - started
                yield self
            finally:
                self._depth = 0
                self._restore(layers)
