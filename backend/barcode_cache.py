from __future__ import annotations

import json
from pathlib import Path

from backend.config import ROOT_DIR
from backend.wb_api import generate_barcodes


OUTPUT_DIR = ROOT_DIR / "output"
CACHE_PATH = OUTPUT_DIR / "generated_barcodes.json"


def reserve_barcodes(cache_key: str, count: int) -> list[str]:
    if count <= 0:
        return []

    cache = _load_cache()
    existing = cache.get(cache_key, [])
    if len(existing) >= count:
        return existing[:count]

    missing = count - len(existing)
    generated = generate_barcodes(missing)
    cache[cache_key] = existing + generated
    _save_cache(cache)
    return cache[cache_key][:count]


def _load_cache() -> dict[str, list[str]]:
    if not CACHE_PATH.exists():
        return {}
    try:
        payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        str(key): [str(item) for item in value if str(item).strip()]
        for key, value in payload.items()
        if isinstance(value, list)
    }


def _save_cache(cache: dict[str, list[str]]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
