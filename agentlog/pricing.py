"""Pricing table loading and cost estimation (USD per 1M tokens)."""
from __future__ import annotations

import json
import math
from pathlib import Path

_RATE_FIELDS = ("input", "output", "cache_read", "cache_write")

DEFAULT_PRICING: dict[str, dict[str, float]] = {
    "claude-sonnet-4-5": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    "gpt-5-codex": {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 0.0},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.0, "cache_read": 0.31, "cache_write": 0.0},
}


def _validate_pricing(data, path: str) -> dict[str, dict[str, float]]:
    if not isinstance(data, dict):
        raise ValueError(f"{path}: pricing file must contain a JSON object")
    for model, rates in data.items():
        if not isinstance(rates, dict):
            raise ValueError(f"{path}: model {model!r} must map to an object of rates")
        for field in _RATE_FIELDS:
            if field not in rates:
                continue
            value = rates[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(
                    f"{path}: model {model!r} field {field!r} must be a finite non-negative number (got {value!r})"
                )
            try:
                numeric = float(value)
            except OverflowError:
                numeric = math.inf
            if not math.isfinite(numeric) or numeric < 0:
                raise ValueError(
                    f"{path}: model {model!r} field {field!r} must be a finite non-negative number (got {value!r})"
                )
    return data


def load_pricing(path: str | None) -> dict[str, dict[str, float]]:
    """Load a pricing JSON file, or return the built-in estimate table."""
    if not path:
        return DEFAULT_PRICING
    try:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc}") from exc
    return _validate_pricing(data, path)


def _rate(rates: dict, field: str, model: str) -> float:
    value = rates.get(field, 0) or 0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"cost out of range or invalid rate: model {model!r} field {field!r} must be a finite non-negative number"
        )
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ValueError(
            f"cost out of range: model {model!r} field {field!r} is too large ({value!r})"
        ) from exc
    if not math.isfinite(numeric) or numeric < 0:
        raise ValueError(
            f"cost out of range or invalid rate: model {model!r} field {field!r} must be a finite non-negative number"
        )
    return numeric


def cost_usd(tokens: dict[str, int], model: str, pricing: dict[str, dict[str, float]]) -> float:
    """Estimated cost in USD for the given token counts and model.

    Raises ValueError when a rate or the resulting cost is not finite (never emits Infinity/NaN).
    """
    p = pricing.get(model) if pricing else None
    if not isinstance(p, dict):
        return 0.0
    total = 0.0
    for field in _RATE_FIELDS:
        count = int(tokens.get(field, 0) or 0)
        if count:
            total += count * _rate(p, field, model)
    result = total / 1_000_000
    if not math.isfinite(result):
        raise ValueError(
            f"cost out of range for model {model!r}: token counts times rates exceed float range"
        )
    return result
