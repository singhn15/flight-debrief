"""Rendering an Analysis as JSON.

This used to carry a text renderer too, for the CLI's flight report. The
web app is the only interface now, so there is one serialisation and no
chance of the two disagreeing about how a number is formatted.
"""
from __future__ import annotations

from dataclasses import fields, is_dataclass
import math
from typing import Any

from .analysis import Analysis

# Fields holding raw series or parser internals -- useful in-process, far too
# large and too low-level for the JSON payload.
_JSON_EXCLUDE = {
    "flight",
    "airborne_fixes",
    "airborne_series",
    "trim",
    "terrain_profile",
}


def _clean(value: Any) -> Any:
    """Recursively convert dataclasses to dicts, turning NaN/inf into None
    so the result is valid JSON rather than Python-only literals."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _clean(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else round(value, 4)
    return value


def clean_json(value: Any) -> Any:
    """`_clean` under a public name, for callers serialising a dataclass that
    is not an Analysis.

    The pooled polar needs the same NaN-to-null rule: a value that could not
    be computed has to arrive as null, not as a NaN literal that no JSON
    parser accepts. One definition of that rule rather than two is the whole
    point of exporting it.
    """
    return _clean(value)


def to_dict(analysis: Analysis) -> dict:
    """JSON-serializable view of an Analysis.

    This is the ingestion format for later phases (report charts, the
    multi-flight trend store), so it carries every computed number rather
    than only what the text report prints.
    """
    payload = {
        f.name: _clean(getattr(analysis, f.name))
        for f in fields(analysis)
        if f.name not in _JSON_EXCLUDE
    }
    return payload
