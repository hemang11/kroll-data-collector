from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Set


def load_checkpoint(path: str) -> Dict[str, Any]:
    if not path or not os.path.exists(path):
        return {"completed_pages": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_checkpoint(path: str, data: Dict[str, Any]) -> None:
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def completed_pages_set(data: Dict[str, Any]) -> Set[int]:
    pages = data.get("completed_pages", [])
    return set(int(p) for p in pages if isinstance(p, int) or str(p).isdigit())


def update_completed_page(data: Dict[str, Any], page: int) -> None:
    pages = set(data.get("completed_pages", []))
    pages.add(int(page))
    data["completed_pages"] = sorted(pages)
