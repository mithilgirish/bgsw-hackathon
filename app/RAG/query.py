"""Question -> search query: content words, Hadoop-specific expansions and simple filters.

Operators ask in plain words ("why did the disk fill up?"); Hadoop logs say "There is not enough space on
the disk" or "DiskErrorException". The expansions bridge that gap for the lexical (BM25) search.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

STOPWORDS = set(
    "a an the is are was were be been being am do does did done have has had i me my we our you your it its this "
    "that these those there here what which who whom whose why when where how can could should would will shall "
    "may might must of in on at to for from by with about into over after before and or not no yes any all some "
    "show find search list tell give explain please logs log line lines happen happened happening going on "
    "now next then than so just also only more most very much many".split()
)

# plain word -> what Hadoop logs actually say. Multi-word entries become phrase queries.
EXPANSIONS: dict[str, list[str]] = {
    "disk": ["space", "spill", "DiskErrorException", "not enough space", "no space left", "local dirs"],
    "space": ["disk", "spill", "not enough space", "no space left"],
    "full": ["space", "not enough space", "no space left"],
    "storage": ["disk", "space", "hdfs"],
    "network": ["connection", "connect", "socket", "route", "unreachable", "retrying", "ConnectException",
                "NoRouteToHostException", "address change"],
    "connection": ["connect", "socket", "refused", "reset", "retrying", "ConnectException"],
    "disconnect": ["connection", "unreachable", "route", "lost", "retrying"],
    "disconnected": ["connection", "unreachable", "route", "lost", "retrying"],
    "unreachable": ["route", "NoRouteToHostException", "connect"],
    "down": ["lost", "unreachable", "heartbeat", "expired", "shutdown", "killed"],
    "crash": ["lost", "killed", "exception", "fatal", "shutdown"],
    "crashed": ["lost", "killed", "exception", "fatal", "shutdown"],
    "machine": ["node", "host", "nodemanager"],
    "server": ["node", "host", "resourcemanager"],
    "node": ["host", "nodemanager"],
    "dead": ["lost", "expired", "heartbeat", "killed"],
    "memory": ["OutOfMemoryError", "heap", "gc", "killed"],
    "oom": ["OutOfMemoryError", "heap", "killed"],
    "slow": ["timeout", "retrying", "delay", "waiting"],
    "stuck": ["timeout", "silent", "waiting", "progress"],
    "hang": ["timeout", "silent", "waiting", "progress"],
    "timeout": ["timed out", "TimeoutException", "expired"],
    "retry": ["retrying", "retries", "attempt"],
    "fail": ["failed", "failure", "error", "exception", "fatal"],
    "failed": ["failure", "error", "exception", "fatal"],
    "failure": ["failed", "error", "exception", "fatal"],
    "error": ["exception", "fatal", "failed"],
    "errors": ["exception", "fatal", "failed"],
    "exception": ["error", "trace"],
    "shuffle": ["fetcher", "copy", "map output"],
    "hdfs": ["DFSClient", "DataStreamer", "block", "datanode"],
    "resourcemanager": ["RMCommunicator", "ApplicationMasterService", "rm", "contacting rm"],
    "resource": ["rm", "contacting rm", "RMCommunicator", "ResourceManager"],
    "manager": ["rm", "contacting rm", "RMCommunicator"],
    "task": ["attempt", "TaskAttempt", "container"],
    "container": ["attempt", "TaskAttempt"],
    "cause": ["root", "first", "exception", "error"],
    "root": ["cause", "first"],
}

LEVEL_WORDS = {
    "error": ("ERROR", "FATAL"), "errors": ("ERROR", "FATAL"), "fatal": ("FATAL",),
    "warn": ("WARN",), "warning": ("WARN",), "warnings": ("WARN",),
}
# What the question is about -> which kinds of agent output should rank higher.
INTENTS = (
    ("actions", r"what (should|can|do) (i|we)|\bfix|action|recommend|prevent|resolve|mitigat|next step|remed"),
    ("why", r"\bwhy\b|cause|reason|explain|how do (you|we) know|evidence"),
    ("timing", r"\bwhen\b|how (long|soon)|time (to|left|until)|\bttf\b|warn(ing)? (first|early)|early|before"),
    ("risk", r"\bwhich\b|\bnodes?\b|machine|\bhosts?\b|service|risk|affected|\bwhere\b"),
    ("history", r"\bbefore\b|\bagain\b|previous|\bpast\b|history|seen (this|it)|similar|recurr|other (runs?|jobs?)"),
)
KIND_BOOST = {
    "actions": {"recommendation": 1.6},
    "why": {"root_cause": 1.4, "graph": 1.3, "model": 1.2, "timeline": 1.1},
    "timing": {"prediction": 1.4, "timeline": 1.3},
    "risk": {"prediction": 1.4, "health": 1.3},
}
CONTAINER_RE = re.compile(r"container_\d+_\d+_\d+_\d+", re.I)
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-.]{1,}")


@dataclass
class Query:
    text: str
    terms: list[str]                         # content words from the question
    expansions: list[str]                    # extra words and phrases (lower weight)
    intents: list[str] = field(default_factory=list)
    levels: set[str] = field(default_factory=set)
    containers: set[str] = field(default_factory=set)
    nodes: set[str] = field(default_factory=set)

    @property
    def is_empty(self) -> bool:
        return not (self.terms or self.expansions or self.containers or self.nodes)

    def boost(self, kind: str) -> float:
        return max([KIND_BOOST.get(i, {}).get(kind, 1.0) for i in self.intents] or [1.0])

    def semantic_text(self) -> str:
        return " ".join([*self.terms, *self.terms, *self.expansions])  # question words count double


def content_words(text: str) -> list[str]:
    words = [w.strip("-.").lower() for w in WORD_RE.findall(text)]
    return [w for w in dict.fromkeys(words) if len(w) > 2 and w not in STOPWORDS]


def build(question: str, history: list[dict] | None = None, known_nodes: list[str] = ()) -> Query:
    terms = content_words(question)
    if len(terms) < 2 and history:  # follow-ups like "why?" borrow the previous question's subject
        earlier = [t["content"] for t in history if t.get("role") == "user"]
        if earlier:
            terms += [w for w in content_words(earlier[-1]) if w not in terms][:6]
    expansions: list[str] = []
    for term in terms:
        expansions += [e for e in EXPANSIONS.get(term, []) if e.lower() not in terms]
    low = question.lower()
    levels = {level for word, found in LEVEL_WORDS.items() if re.search(rf"\b{word}\b", low) for level in found}
    containers = {c.lower() for c in CONTAINER_RE.findall(question)}
    nodes = {n for n in known_nodes if n and (n.lower() in low or n.lower().rsplit("-", 1)[-1] in terms)}
    intents = [name for name, pattern in INTENTS if re.search(pattern, low)]
    return Query(question, terms, list(dict.fromkeys(expansions)), intents, levels, containers, nodes)


def fts(query: Query, with_expansions: bool = True) -> str | None:
    """FTS5 MATCH expression: OR over quoted words (prefix-matched) and phrases. Nothing user-typed is raw syntax."""
    parts = []
    for word in query.terms + (query.expansions if with_expansions else []):
        tokens = re.findall(r"[A-Za-z0-9]+", word.lower())
        if not tokens:
            continue
        if len(tokens) == 1:
            token = tokens[0]
            parts.append(f'"{token}"*' if len(token) >= 4 and not token.isdigit() else f'"{token}"')
        else:
            parts.append('"' + " ".join(tokens) + '"')
    for node in query.nodes:  # host names such as MSRA-SA-41 are split into tokens by FTS5
        parts.append('"' + " ".join(re.findall(r"[A-Za-z0-9]+", node.lower())) + '"')
    return " OR ".join(dict.fromkeys(parts)) or None
