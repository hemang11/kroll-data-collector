from __future__ import annotations

import os
import time

import requests

from .utils import build_browser_headers, origin_from_url


def download_pdf(
    session: requests.Session,
    url: str,
    out_path: str,
    timeout: int,
    max_retries: int,
    logger,
    debug_request: bool,
    referer: str,
    user_agent: str,
) -> bool:
    for attempt in range(1, max_retries + 1):
        try:
            origin = origin_from_url(referer) or origin_from_url(url)
            headers = build_browser_headers("download", user_agent, referer=referer, origin=origin)
            with session.get(url, stream=True, timeout=timeout, headers=headers) as resp:
                if resp.status_code == 202:
                    retry_after = resp.headers.get("Retry-After", "")
                    location = resp.headers.get("Location", "")
                    headers_dump = dict(resp.headers)
                    logger.debug(
                        "download_pending url=%s status=202 retry_after=%s location=%s headers=%s",
                        url,
                        retry_after,
                        location,
                        headers_dump,
                    )
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        time.sleep(int(retry_after))
                    else:
                        time.sleep(2.5 * attempt)
                    continue
                if resp.status_code != 200:
                    content_type = resp.headers.get("Content-Type", "")
                    try:
                        text_snip = resp.text[:500]
                    except Exception:
                        text_snip = "<non-text response>"
                    logger.debug(
                        "download_http_error url=%s status=%s content_type=%s body_snip=%s",
                        url,
                        resp.status_code,
                        content_type,
                        text_snip,
                    )
                    raise requests.RequestException(f"HTTP {resp.status_code}")
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                with open(out_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
            return True
        except requests.RequestException:
            if attempt == max_retries:
                return False
            time.sleep(1.5 * attempt)
    return False
