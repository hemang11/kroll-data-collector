from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Tuple

import requests

from .checkpoint import completed_pages_set, save_checkpoint, update_completed_page
from .utils import build_browser_headers, origin_from_url


def fetch_api_page(
    session: requests.Session,
    api_url: str,
    referer: str,
    payload: Dict[str, Any],
    page: int,
    timeout: int,
    debug_request: bool,
    user_agent: str,
    logger,
) -> Dict[str, Any]:
    local_payload = dict(payload)
    local_payload["page"] = page

    origin = origin_from_url(referer) or origin_from_url(api_url)
    headers = build_browser_headers("api", user_agent, referer=referer, origin=origin)

    encoded = "&".join(f"{k}={v}" for k, v in local_payload.items() if v is not None)
    logger.debug("DEBUG API REQUEST")
    logger.debug("POST %s", api_url)
    logger.debug("Headers: %s", headers)
    logger.debug("Body: %s", encoded)
    try:
        logger.debug(
            "DEBUG API TYPES api_url=%s referer=%s ua=%s headers_types=%s payload_types=%s",
            type(api_url).__name__,
            type(referer).__name__,
            type(user_agent).__name__,
            {k: type(v).__name__ for k, v in headers.items()},
            {k: type(v).__name__ for k, v in local_payload.items()},
        )
    except Exception as e:
        logger.debug("DEBUG API TYPES failed error=%s", e)

    resp = session.post(api_url, data=local_payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def fetch_all_pages(
    session: requests.Session,
    api_url: str,
    referer: str,
    payload: Dict[str, Any],
    timeout: int,
    max_workers: int,
    debug_request: bool,
    user_agent: str,
    logger,
    checkpoint: Dict[str, Any] | None = None,
    checkpoint_path: str | None = None,
    proxy: str | None = None,
    proxy_fail_threshold: int = 5,
    proxy_cert_path: str | None = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    proxy_enabled = False
    failure_count = 0

    first = fetch_api_page(
        session,
        api_url,
        referer,
        payload,
        page=1,
        timeout=timeout,
        debug_request=debug_request,
        user_agent=user_agent,
        logger=logger,
    )

    total_records = int(first.get("records", 0) or 0)
    rows_per_page = int(payload.get("rows", 20) or 20)
    total_pages = int(first.get("total", 0) or 0)
    if not total_pages and rows_per_page > 0:
        total_pages = (total_records + rows_per_page - 1) // rows_per_page

    logger.info(
        "fetch_all enabled: records=%d rows_per_page=%d total_pages=%d",
        total_records,
        rows_per_page,
        total_pages,
    )

    page_results: Dict[int, Dict[str, Any]] = {1: first}
    cp = checkpoint or {"completed_pages": []}
    completed = completed_pages_set(cp)
    completed.add(1)
    cp["total_pages"] = total_pages
    update_completed_page(cp, 1)
    save_checkpoint(checkpoint_path or "", cp)

    if total_pages > 1:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(
                    fetch_api_page,
                    session,
                    api_url,
                    referer,
                    payload,
                    page,
                    timeout,
                    debug_request,
                    user_agent,
                    logger,
                ): page
                for page in range(2, total_pages + 1)
                if page not in completed
            }
            for future in as_completed(futures):
                page = futures[future]
                try:
                    page_data = future.result()
                    page_results[page] = page_data
                    update_completed_page(cp, page)
                    save_checkpoint(checkpoint_path or "", cp)
                    logger.info("fetched page=%d", page)
                    failure_count = 0
                except Exception as e:
                    logger.error("failed page=%d error=%s", page, e)
                    failure_count += 1
                    if (
                        proxy
                        and not proxy_enabled
                        and failure_count >= proxy_fail_threshold
                    ):
                        session.proxies.update({"http": proxy, "https": proxy})
                        if proxy_cert_path:
                            session.verify = proxy_cert_path
                        proxy_enabled = True
                        logger.warning("proxy_enabled url=%s", proxy)
                        # retry this page once with proxy
                        try:
                            page_data = fetch_api_page(
                                session,
                                api_url,
                                referer,
                                payload,
                                page,
                                timeout,
                                debug_request,
                                user_agent,
                                logger,
                            )
                            page_results[page] = page_data
                            update_completed_page(cp, page)
                            save_checkpoint(checkpoint_path or "", cp)
                            logger.info("fetched page=%d via proxy", page)
                            failure_count = 0
                        except Exception as e2:
                            logger.error("failed page=%d via proxy error=%s", page, e2)

    pages = [page_results[p] for p in sorted(page_results.keys())]
    meta = {
        "records": total_records,
        "rows_per_page": rows_per_page,
        "total_pages": total_pages,
    }
    return pages, meta
