from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import requests

from .case_info import parse_case_info


def infer_home_index_url(api_url: str) -> str:
    parsed = urlparse(api_url)
    parts = parsed.path.strip("/").split("/")
    if len(parts) >= 2 and parts[-1].lower().startswith("home-loaddocketdata"):
        parts[-1] = "Home-Index"
        return parsed._replace(path="/" + "/".join(parts)).geturl()
    return api_url.rstrip("/") + "/Home-Index"


def fetch_case_info(
    url: str,
    user_agent: str,
    timeout: int,
) -> Tuple[Optional[Dict[str, Any]], str]:
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,*/*",
    }
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    html = resp.text
    data = parse_case_info(html, url)
    return data, html
