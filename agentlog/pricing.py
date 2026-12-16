"""Pricing table loading and cost estimation (USD per 1M tokens)."""
from __future__ import annotations

import json
from pathlib import Path

DEFAULT_PRICING: dict[str, dict[str, float]] = {
    "claude-sonnet-4-5": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    "gpt-5-codex": {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write": 0.0},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.0, "cache_read": 0.31, "cache_write": 0.0},
}


def load_pricing(path: str | None) -> dict[str, dict[str, float]]:
    """Load a pricing JSON file, or return the built-in estimate table."""
    if not path:
        return DEFAULT_PRICING
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("pricing file must contain a JSON object")
    return data


def cost_usd(tokens: dict[str, int], model: str, pricing: dict[str, dict[str, float]]) -> float:
    """Estimated cost in USD for the given token counts and model."""
    p = pricing.get(model) if pricing else None
    if not isinstance(p, dict):
        return 0.0
    return (
        tokens.get("input", 0) * float(p.get("input", 0) or 0)
        + tokens.get("output", 0) * float(p.get("output", 0) or 0)
        + tokens.get("cache_read", 0) * float(p.get("cache_read", 0) or 0)
        + tokens.get("cache_write", 0) * float(p.get("cache_write", 0) or 0)
    ) / 1_000_000
