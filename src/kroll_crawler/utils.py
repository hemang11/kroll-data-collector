from __future__ import annotations

import hashlib
import json
import os
import re
from html import unescape
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_filename(text: str) -> str:
    text = unescape(text)
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")
    return text[:180] if text else "file"


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def load_api_payload(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        content = f.read().strip()
    if not content:
        return {}
    if content.lstrip().startswith("{"):
        return json.loads(content)
    parsed = parse_qs(content, keep_blank_values=True)
    return {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}


def origin_from_url(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def build_browser_headers(
    kind: str,
    user_agent: str,
    referer: str | None = None,
    origin: str | None = None,
) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "User-Agent": user_agent,
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
    }

    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin

    if kind == "api":
        headers.update(
            {
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "empty",
            }
        )
    else:
        headers.update(
            {
                "Accept": "application/pdf,application/octet-stream;q=0.9,*/*;q=0.8",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-User": "?1",
            }
        )

    return headers
