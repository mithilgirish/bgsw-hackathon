"""AECID template ids, so the backend can rebuild the exact sequences found in the hadoop_* split files.

A classifier trained on those files needs these ids. Matching rules follow the dataset repository's
hadoop_parse.py; templates come from data/hadoop_loghub/Hadoop_templates.csv (from that repo, GPL-3.0).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

# Template indexes (0-based) with special rules in the reference parser.
_SPACES_ALLOWED = {114, 115}
_NEEDS_TRAILING_SPACE = 247
_NEEDS_NOTHING_AFTER = 293


class TemplateMatcher:
    def __init__(self, path: Path) -> None:
        lines = path.read_text(encoding="utf-8").split("\n")
        self.templates = [line.rstrip("\r").rstrip(" ").split("<*>") for line in lines if line.strip()]
        self.match = lru_cache(maxsize=100_000)(self._match)

    def __len__(self) -> int:
        return len(self.templates)

    def _match(self, content: str) -> int | None:
        for index, parts in enumerate(self.templates):
            cursor, found = 0, True
            for part in parts:
                position = content.find(part, cursor)
                if position == -1 or (index not in _SPACES_ALLOWED and " " in content[cursor:position]):
                    found = False
                    break
                cursor = position + len(part)
            if not found:
                continue
            if index == _NEEDS_TRAILING_SPACE and content[cursor:] != " ":
                continue
            if index == _NEEDS_NOTHING_AFTER and content[cursor:] != "":
                continue
            return index + 1
        return None

    def id_of_line(self, raw: str) -> int | None:
        """`raw` is a physical log line: a timestamped one or a stack-trace continuation."""
        line = raw.replace("\t", " ").rstrip("\r\n")
        if line.startswith("2015-10") or (line[:4].isdigit() and line[4:5] == "-"):
            line = line[line.find(": ") + 2:]
        return self.match(line) if line else None


@lru_cache(maxsize=4)
def load_matcher(path: str) -> TemplateMatcher | None:
    return TemplateMatcher(Path(path)) if Path(path).exists() else None
