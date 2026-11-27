"""Drain3 log template mining with in-memory state (one miner per incident)."""

from __future__ import annotations

import hashlib

from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

_MASKS = [
    (r"\[REDACTED:[a-z_]+\]", "REDACTED"),
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "UUID"),
    (r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b", "IP"),
    (r"\b0x[0-9a-fA-F]+\b", "HEX"),
    (r"\b[0-9a-f]{16,}\b", "HEXID"),
    (r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?(?:ms|s|MB|KB|GB|%)?(?![A-Za-z])", "NUM"),
]


def _config() -> TemplateMinerConfig:
    config = TemplateMinerConfig()
    config.profiling_enabled = False
    config.drain_sim_th = 0.5
    config.drain_depth = 4
    config.masking_instructions = [MaskingInstruction(p, name) for p, name in _MASKS]
    return config


class TemplateExtractor:
    """Assigns stable template IDs (content hash of the final template text)."""

    def __init__(self) -> None:
        self._miner = TemplateMiner(config=_config())

    def add(self, message: str) -> int:
        result = self._miner.add_log_message(message[:2000])
        return int(result["cluster_id"])

    def template_for(self, cluster_id: int) -> str:
        for cluster in self._miner.drain.clusters:
            if cluster.cluster_id == cluster_id:
                return cluster.get_template()
        return ""

    @staticmethod
    def stable_id(template: str) -> str:
        return "T" + hashlib.sha1(template.encode(), usedforsecurity=False).hexdigest()[:10]
