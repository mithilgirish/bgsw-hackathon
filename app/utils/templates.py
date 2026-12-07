"""Log template IDs. Drain3 is fitted offline (ml/build_baseline.py) and used match-only."""

import re
import zlib
from functools import lru_cache
from pathlib import Path

from drain3 import TemplateMiner
from drain3.file_persistence import FilePersistence
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

MASKS = [
    (r"(application|appattempt|container|attempt|task|job)_[0-9_a-z]+", "ID"),
    (r"blk_-?\d+(_\d+)?", "BLOCK"),
    (r"\d{1,3}(\.\d{1,3}){3}(:\d+)?", "IP"),
    (r"(?i)msra-sa-\d+(\.[a-z.]+)?(:\d+)?", "HOST"),
    (r"(?<![A-Za-z0-9])-?\d+(\.\d+)?", "NUM"),
]
_COMPILED = [(re.compile(pattern), name) for pattern, name in MASKS]


def miner_config() -> TemplateMinerConfig:
    config = TemplateMinerConfig()
    config.masking_instructions = [MaskingInstruction(p, name) for p, name in MASKS]
    config.profiling_enabled = False
    return config


def mask(message: str) -> str:
    for pattern, name in _COMPILED:
        message = pattern.sub(f"<{name}>", message)
    return message


class Templates:
    """Match-only lookup. Without a fitted state file, falls back to a hash of the masked text."""

    def __init__(self, state_file: Path | None):
        self.miner = (
            TemplateMiner(FilePersistence(str(state_file)), miner_config())
            if state_file and state_file.exists()
            else None
        )
        self._cache: dict[str, tuple[int, str]] = {}

    def match(self, message: str) -> tuple[int, str]:
        key = mask(message)
        if (hit := self._cache.get(key)) is None:
            if self.miner is None:
                hit = (zlib.crc32(key.encode()) & 0x7FFFFFFF, key)
            elif cluster := self.miner.match(message):
                hit = (cluster.cluster_id, cluster.get_template())
            else:
                hit = (0, key)  # never seen in training
            self._cache[key] = hit
        return hit


@lru_cache
def load_templates(state_file: Path) -> Templates:
    return Templates(state_file)
