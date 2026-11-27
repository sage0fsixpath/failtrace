"""Select the configured diagnostic backend."""

from __future__ import annotations

from app.core.config import Settings
from app.inference.base import DiagnosticModel
from app.inference.rule_based import RuleBasedDiagnoser


class BackendUnavailable(RuntimeError):
    pass


BACKEND_NAMES = {"rule_based": "rule-based-baseline", "hf_local": "failtrace-slm"}


def backend_name(settings: Settings) -> str:
    """The configured backend's model name, without contacting any model server."""
    return BACKEND_NAMES.get(settings.inference_backend, settings.inference_backend)


def get_diagnoser(settings: Settings) -> DiagnosticModel:
    if settings.inference_backend == "rule_based":
        return RuleBasedDiagnoser()
    if settings.inference_backend == "hf_local":
        from app.inference.slm import SlmClient, SlmDiagnoser, SlmUnavailable

        try:
            return SlmDiagnoser(SlmClient(settings.slm_url, settings.slm_token, settings.slm_timeout_s))
        except SlmUnavailable as exc:
            raise BackendUnavailable(str(exc)) from exc
    raise BackendUnavailable(f"Inference backend '{settings.inference_backend}' is not implemented yet")
