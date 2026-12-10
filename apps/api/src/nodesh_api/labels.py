"""Limits and stable representations for graph labels."""

from hashlib import sha256

LEGACY_LABEL_LIMIT = 160
GRAPH_LABEL_LIMIT = 512


def bounded_graph_label(value: str) -> str:
    if len(value) <= GRAPH_LABEL_LIMIT:
        return value
    suffix = "…" + sha256(value.encode()).hexdigest()[:24]
    return value[:GRAPH_LABEL_LIMIT - len(suffix)] + suffix
