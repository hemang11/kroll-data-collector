from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import threading
from datetime import datetime, timezone
from typing import Any, Dict
from urllib.parse import urljoin, urlparse, parse_qs

import requests

from .api import fetch_api_page
from .case_info_fetch import fetch_case_info, infer_home_index_url
from .checkpoint import (
    completed_pages_set,
    load_checkpoint,
    save_checkpoint,
    update_completed_page,
)
from .config import load_config
from .downloader import download_pdf
from .parser import parse_api_rows
from .ua import UserAgentRotator
from .utils import (
    build_browser_headers,
    ensure_dir,
    load_api_payload,
    origin_from_url,
    safe_filename,
    sha256_file,
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/121.0.0.0 Safari/537.36"
)

DEFAULT_REFERER = "https://restructuring.ra.kroll.com/FTX/Home-DocketInfo"
DEFAULT_DOWNLOAD_REFERER = "https://restructuring.ra.kroll.com/FTX/"


def resolve_download_url(
    session: requests.Session, url: str, timeout: int, headers: Dict[str, str]
) -> str:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if "cid" in qs or "id1" in qs:
        try:
            resp = session.get(
                url, allow_redirects=False, timeout=timeout, headers=headers
            )
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location")
                if loc:
                    return urljoin(url, loc)
        except requests.RequestException:
            return url
    return url


def load_recap_mapping(path: str | None) -> Dict[str, str]:
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def setup_logger(log_file: str, debug: bool = False) -> logging.Logger:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(log_file, mode="a", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return logging.getLogger("kroll_crawler")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kroll docket crawler")
    parser.add_argument(
        "--config",
        default="",
        help="Optional config file (JSON or YAML). CLI args override config.",
    )
    parser.add_argument("--company-name", help="Company/case name slug")
    parser.add_argument("--api-url", help="Kroll JSON endpoint")
    parser.add_argument("--api-payload-file", help="Payload file (JSON or form text)")
    parser.add_argument(
        "--case-info-url",
        default=None,
        help="Case Info URL (Home-Index). If not set, inferred from api_url.",
    )
    parser.add_argument(
        "--referer", default=None, help="Referer header for API requests"
    )
    parser.add_argument(
        "--download-referer", default=None, help="Referer header for PDF downloads"
    )
    parser.add_argument("--base-dir", default=None, help="Base output dir")
    parser.add_argument(
        "--log-file",
        default=None,
        help="Log file path (defaults to ./data/<company>/crawl.log)",
    )
    parser.add_argument(
        "--user-agent", default=None, help="User-Agent header for requests"
    )
    parser.add_argument(
        "--proxy-cert-path",
        default=None,
        help="Path to CA bundle for TLS verification (e.g., mitmproxy CA)",
    )
    parser.add_argument(
        "--rotate-user-agent", action="store_true", help="Rotate User-Agent per request"
    )
    parser.add_argument(
        "--fetch-all",
        action="store_true",
        help="Fetch all API pages using payload rows/page",
    )
    parser.add_argument(
        "--debug-request",
        action="store_true",
        help="Log the exact API request (URL, headers, body)",
    )
    parser.add_argument(
        "--sleep-min",
        type=float,
        default=None,
        help="Minimum sleep seconds between items (enables jitter if set)",
    )
    parser.add_argument(
        "--sleep-max",
        type=float,
        default=None,
        help="Maximum sleep seconds between items (enables jitter if set)",
    )
    parser.add_argument(
        "--download-jitter-min",
        type=float,
        default=None,
        help="Minimum per-download jitter seconds (download-from-metadata)",
    )
    parser.add_argument(
        "--download-jitter-max",
        type=float,
        default=None,
        help="Maximum per-download jitter seconds (download-from-metadata)",
    )
    parser.add_argument(
        "--long-pause-every",
        type=int,
        default=None,
        help="Long pause every N docs (0 disables)",
    )
    parser.add_argument(
        "--long-pause-min", type=float, default=None, help="Minimum long pause seconds"
    )
    parser.add_argument(
        "--long-pause-max", type=float, default=None, help="Maximum long pause seconds"
    )
    parser.add_argument(
        "--session-reset-min",
        type=int,
        default=None,
        help="Reset session after N docs (min)",
    )
    parser.add_argument(
        "--session-reset-max",
        type=int,
        default=None,
        help="Reset session after N docs (max)",
    )
    parser.add_argument(
        "--metadata-only",
        action="store_true",
        help="Only save metadata.json; skip PDF downloads",
    )
    parser.add_argument(
        "--download-from-metadata",
        action="store_true",
        help="Download PDFs based on existing metadata.json files",
    )
    parser.add_argument(
        "--target-dockets-file",
        default=None,
        help="Optional file with docket folder names to download (one per line)",
    )
    parser.add_argument(
        "--download-with-browser",
        action="store_true",
        help="Use headless browser for PDF downloads",
    )
    parser.add_argument(
        "--browser-type",
        default=None,
        help="Browser type for downloads (chromium, firefox, webkit)",
    )
    parser.add_argument(
        "--browser-headless",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run browser in headless mode",
    )
    parser.add_argument(
        "--browser-timeout",
        type=int,
        default=None,
        help="Browser navigation timeout (ms)",
    )
    parser.add_argument(
        "--browser-rules-file",
        default=None,
        help="Separate config file for browser reset rules (YAML/JSON)",
    )
    parser.add_argument(
        "--browser-reset-on-statuses",
        default=None,
        help="Comma-separated statuses that trigger browser reset",
    )
    parser.add_argument(
        "--browser-reset-on-waf-header",
        default=None,
        help="Header=value trigger for WAF challenge (e.g., x-amzn-waf-action:challenge)",
    )
    parser.add_argument(
        "--browser-reset-on-body-keywords",
        default=None,
        help="Comma-separated body keywords that trigger reset",
    )
    parser.add_argument(
        "--browser-reset-after-consecutive",
        type=int,
        default=None,
        help="Reset browser after N consecutive download failures",
    )
    parser.add_argument(
        "--browser-reset-pause-min",
        type=float,
        default=None,
        help="Minimum pause seconds after browser reset",
    )
    parser.add_argument(
        "--browser-reset-pause-max",
        type=float,
        default=None,
        help="Maximum pause seconds after browser reset",
    )
    parser.add_argument(
        "--browser-max-resets-in-window",
        type=int,
        default=None,
        help="Max browser resets in time window before exit",
    )
    parser.add_argument(
        "--browser-reset-window-seconds",
        type=int,
        default=None,
        help="Time window seconds for reset limit",
    )
    parser.add_argument(
        "--browser-proactive-reset-every",
        type=int,
        default=None,
        help="Proactively reset browser after N downloads",
    )
    parser.add_argument(
        "--browser-download-max-attempts",
        type=int,
        default=None,
        help="Max browser download attempts per file",
    )
    parser.add_argument(
        "--browser-download-retry-min",
        type=float,
        default=None,
        help="Min seconds between browser download retries",
    )
    parser.add_argument(
        "--browser-download-retry-max",
        type=float,
        default=None,
        help="Max seconds between browser download retries",
    )
    parser.add_argument(
        "--browser-cooldown-after-failures",
        type=int,
        default=None,
        help="Cooldown after N consecutive browser download failures",
    )
    parser.add_argument(
        "--browser-cooldown-min",
        type=float,
        default=None,
        help="Min cooldown seconds after consecutive failures",
    )
    parser.add_argument(
        "--browser-cooldown-max",
        type=float,
        default=None,
        help="Max cooldown seconds after consecutive failures",
    )
    parser.add_argument(
        "--browser-waf-reset-after-consecutive",
        type=int,
        default=None,
        help="Reset browser after N consecutive WAF responses",
    )
    parser.add_argument(
        "--browser-waf-cooldown-min",
        type=float,
        default=None,
        help="Min cooldown seconds after WAF reset",
    )
    parser.add_argument(
        "--browser-waf-cooldown-max",
        type=float,
        default=None,
        help="Max cooldown seconds after WAF reset",
    )
    parser.add_argument(
        "--metadata-flush-size",
        type=int,
        default=None,
        help="Flush metadata buffer every N records (metadata-only)",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=None,
        help="Max worker threads for metadata-only page fetch",
    )
    parser.add_argument(
        "--timeout", type=int, default=None, help="HTTP timeout seconds"
    )
    parser.add_argument(
        "--max-retries", type=int, default=None, help="Download retries"
    )
    parser.add_argument(
        "--recap-map",
        default=None,
        help="Optional JSON map of docket_no -> recap_url to use as fallback",
    )
    parser.add_argument(
        "--checkpoint-file",
        default=None,
        help="Path to checkpoint file (defaults to ./data/<company>/case_info/checkpoint.json)",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Limit number of items (-1 = no limit)"
    )
    parser.add_argument(
        "--proxy",
        default=None,
        help="Proxy URL to enable after repeated failures (e.g., http://user:pass@host:port)",
    )
    parser.add_argument(
        "--toggle-proxy-fail-threshold",
        type=int,
        default=None,
        help="Toggle proxy after N consecutive failures",
    )
    parser.add_argument(
        "--max-proxy-toggles",
        type=int,
        default=None,
        help="Max proxy toggles per run before exiting",
    )
    return parser.parse_args()


def apply_config(args: argparse.Namespace) -> argparse.Namespace:
    if not args.config:
        args.referer = args.referer or DEFAULT_REFERER
        args.download_referer = args.download_referer or DEFAULT_DOWNLOAD_REFERER
        args.base_dir = args.base_dir or "./data"
        args.user_agent = args.user_agent or DEFAULT_USER_AGENT
        args.sleep_min = args.sleep_min if args.sleep_min is not None else 0.0
        args.sleep_max = args.sleep_max if args.sleep_max is not None else 0.0
        args.long_pause_every = (
            args.long_pause_every if args.long_pause_every is not None else 0
        )
        args.long_pause_min = (
            args.long_pause_min if args.long_pause_min is not None else 0.0
        )
        args.long_pause_max = (
            args.long_pause_max if args.long_pause_max is not None else 0.0
        )
        args.session_reset_min = (
            args.session_reset_min if args.session_reset_min is not None else 0
        )
        args.session_reset_max = (
            args.session_reset_max if args.session_reset_max is not None else 0
        )
        args.metadata_only = (
            args.metadata_only if args.metadata_only is not None else False
        )
        args.download_from_metadata = (
            args.download_from_metadata
            if args.download_from_metadata is not None
            else False
        )
        args.target_dockets_file = (
            args.target_dockets_file if args.target_dockets_file is not None else None
        )
        args.download_with_browser = (
            args.download_with_browser
            if args.download_with_browser is not None
            else False
        )
        args.browser_type = args.browser_type or "chromium"
        args.browser_headless = (
            args.browser_headless if args.browser_headless is not None else True
        )
        args.browser_timeout = (
            args.browser_timeout if args.browser_timeout is not None else 60000
        )
        args.browser_rules_file = (
            args.browser_rules_file if args.browser_rules_file is not None else None
        )
        args.metadata_flush_size = (
            args.metadata_flush_size if args.metadata_flush_size is not None else 100
        )
        args.max_workers = args.max_workers if args.max_workers is not None else 1
        args.timeout = args.timeout if args.timeout is not None else 30
        args.max_retries = args.max_retries if args.max_retries is not None else 3
        args.limit = args.limit if args.limit is not None else -1
        args.toggle_proxy_fail_threshold = (
            args.toggle_proxy_fail_threshold
            if args.toggle_proxy_fail_threshold is not None
            else 5
        )
        args.max_proxy_toggles = (
            args.max_proxy_toggles if args.max_proxy_toggles is not None else 3
        )
        return args

    config = load_config(args.config)

    def cfg(key: str, default: Any) -> Any:
        return config.get(key, default)

    args.company_name = args.company_name or cfg("company_name", "")
    args.api_url = args.api_url or cfg("api_url", "")
    args.api_payload_file = args.api_payload_file or cfg("api_payload_file", "")
    args.case_info_url = args.case_info_url or cfg("case_info_url", None)

    args.referer = args.referer or cfg("referer", DEFAULT_REFERER)
    args.download_referer = args.download_referer or cfg(
        "download_referer", DEFAULT_DOWNLOAD_REFERER
    )
    args.base_dir = args.base_dir or cfg("base_dir", "./data")
    args.log_file = args.log_file or cfg("log_file", "")
    args.user_agent = args.user_agent or cfg("user_agent", DEFAULT_USER_AGENT)
    args.proxy_cert_path = args.proxy_cert_path or cfg("proxy_cert_path", None)
    args.rotate_user_agent = args.rotate_user_agent or cfg("rotate_user_agent", False)
    args.fetch_all = args.fetch_all or cfg("fetch_all", False)
    args.debug_request = args.debug_request or cfg("debug_request", False)
    args.target_dockets_file = args.target_dockets_file or cfg("target_dockets_file", None)
    args.sleep_min = (
        args.sleep_min if args.sleep_min is not None else cfg("sleep_min", 0.0)
    )
    args.sleep_max = (
        args.sleep_max if args.sleep_max is not None else cfg("sleep_max", 0.0)
    )
    args.download_jitter_min = (
        args.download_jitter_min
        if args.download_jitter_min is not None
        else cfg("download_jitter_min", 0.0)
    )
    args.download_jitter_max = (
        args.download_jitter_max
        if args.download_jitter_max is not None
        else cfg("download_jitter_max", 0.0)
    )
    args.long_pause_every = (
        args.long_pause_every
        if args.long_pause_every is not None
        else cfg("long_pause_every", 0)
    )
    args.long_pause_min = (
        args.long_pause_min
        if args.long_pause_min is not None
        else cfg("long_pause_min", 0.0)
    )
    args.long_pause_max = (
        args.long_pause_max
        if args.long_pause_max is not None
        else cfg("long_pause_max", 0.0)
    )
    args.session_reset_min = (
        args.session_reset_min
        if args.session_reset_min is not None
        else cfg("session_reset_min", 0)
    )
    args.session_reset_max = (
        args.session_reset_max
        if args.session_reset_max is not None
        else cfg("session_reset_max", 0)
    )
    args.metadata_only = args.metadata_only or cfg("metadata_only", False)
    args.download_from_metadata = args.download_from_metadata or cfg(
        "download_from_metadata", False
    )
    args.download_with_browser = args.download_with_browser or cfg(
        "download_with_browser", False
    )
    args.browser_type = args.browser_type or cfg("browser_type", "chromium")
    args.browser_headless = (
        args.browser_headless
        if args.browser_headless is not None
        else cfg("browser_headless", True)
    )
    args.browser_timeout = (
        args.browser_timeout
        if args.browser_timeout is not None
        else cfg("browser_timeout", 60000)
    )
    args.browser_rules_file = args.browser_rules_file or cfg("browser_rules_file", None)
    args.metadata_flush_size = (
        args.metadata_flush_size
        if args.metadata_flush_size is not None
        else cfg("metadata_flush_size", 100)
    )
    args.max_workers = (
        args.max_workers if args.max_workers is not None else cfg("max_workers", 1)
    )
    args.timeout = args.timeout if args.timeout is not None else cfg("timeout", 30)
    args.max_retries = (
        args.max_retries if args.max_retries is not None else cfg("max_retries", 3)
    )
    args.recap_map = args.recap_map or cfg("recap_map", None)
    args.checkpoint_file = args.checkpoint_file or cfg("checkpoint_file", None)
    args.limit = args.limit if args.limit is not None else cfg("limit", -1)
    args.proxy = args.proxy or cfg("proxy", None)
    args.toggle_proxy_fail_threshold = (
        args.toggle_proxy_fail_threshold
        if args.toggle_proxy_fail_threshold is not None
        else cfg(
            "toggle_proxy_fail_threshold",
            cfg("toggle_proxy_threshold", cfg("proxy_fail_threshold", 5)),
        )
    )
    args.max_proxy_toggles = (
        args.max_proxy_toggles
        if args.max_proxy_toggles is not None
        else cfg("max_proxy_toggles", 3)
    )

    args.browser_reset_on_statuses = args.browser_reset_on_statuses or cfg(
        "browser_reset_on_statuses", None
    )
    args.browser_reset_on_waf_header = args.browser_reset_on_waf_header or cfg(
        "browser_reset_on_waf_header", None
    )
    args.browser_reset_on_body_keywords = args.browser_reset_on_body_keywords or cfg(
        "browser_reset_on_body_keywords", None
    )
    args.browser_reset_after_consecutive = (
        args.browser_reset_after_consecutive
        if args.browser_reset_after_consecutive is not None
        else cfg("browser_reset_after_consecutive", 1)
    )
    args.browser_reset_pause_min = (
        args.browser_reset_pause_min
        if args.browser_reset_pause_min is not None
        else cfg("browser_reset_pause_min", 0.0)
    )
    args.browser_reset_pause_max = (
        args.browser_reset_pause_max
        if args.browser_reset_pause_max is not None
        else cfg("browser_reset_pause_max", 0.0)
    )
    args.browser_max_resets_in_window = (
        args.browser_max_resets_in_window
        if args.browser_max_resets_in_window is not None
        else cfg("browser_max_resets_in_window", 0)
    )
    args.browser_reset_window_seconds = (
        args.browser_reset_window_seconds
        if args.browser_reset_window_seconds is not None
        else cfg("browser_reset_window_seconds", 0)
    )
    args.browser_proactive_reset_every = (
        args.browser_proactive_reset_every
        if args.browser_proactive_reset_every is not None
        else cfg("browser_proactive_reset_every", 0)
    )
    args.browser_download_max_attempts = (
        args.browser_download_max_attempts
        if args.browser_download_max_attempts is not None
        else cfg("browser_download_max_attempts", 3)
    )
    args.browser_download_retry_min = (
        args.browser_download_retry_min
        if args.browser_download_retry_min is not None
        else cfg("browser_download_retry_min", 2.0)
    )
    args.browser_download_retry_max = (
        args.browser_download_retry_max
        if args.browser_download_retry_max is not None
        else cfg("browser_download_retry_max", 6.0)
    )
    args.browser_cooldown_after_failures = (
        args.browser_cooldown_after_failures
        if args.browser_cooldown_after_failures is not None
        else cfg("browser_cooldown_after_failures", 5)
    )
    args.browser_cooldown_min = (
        args.browser_cooldown_min
        if args.browser_cooldown_min is not None
        else cfg("browser_cooldown_min", 30.0)
    )
    args.browser_cooldown_max = (
        args.browser_cooldown_max
        if args.browser_cooldown_max is not None
        else cfg("browser_cooldown_max", 60.0)
    )
    args.browser_waf_reset_after_consecutive = (
        args.browser_waf_reset_after_consecutive
        if args.browser_waf_reset_after_consecutive is not None
        else cfg("browser_waf_reset_after_consecutive", 4)
    )
    args.browser_waf_cooldown_min = (
        args.browser_waf_cooldown_min
        if args.browser_waf_cooldown_min is not None
        else cfg("browser_waf_cooldown_min", 30.0)
    )
    args.browser_waf_cooldown_max = (
        args.browser_waf_cooldown_max
        if args.browser_waf_cooldown_max is not None
        else cfg("browser_waf_cooldown_max", 60.0)
    )

    if args.browser_rules_file:
        rules_cfg = load_config(args.browser_rules_file)

        def r(key: str, current):
            return rules_cfg.get(key, current)

        args.browser_reset_on_statuses = r(
            "browser_reset_on_statuses", args.browser_reset_on_statuses
        )
        args.browser_reset_on_waf_header = r(
            "browser_reset_on_waf_header", args.browser_reset_on_waf_header
        )
        args.browser_reset_on_body_keywords = r(
            "browser_reset_on_body_keywords", args.browser_reset_on_body_keywords
        )
        args.browser_reset_after_consecutive = r(
            "browser_reset_after_consecutive", args.browser_reset_after_consecutive
        )
        args.browser_reset_pause_min = r(
            "browser_reset_pause_min", args.browser_reset_pause_min
        )
        args.browser_reset_pause_max = r(
            "browser_reset_pause_max", args.browser_reset_pause_max
        )
        args.browser_max_resets_in_window = r(
            "browser_max_resets_in_window", args.browser_max_resets_in_window
        )
        args.browser_reset_window_seconds = r(
            "browser_reset_window_seconds", args.browser_reset_window_seconds
        )
        args.browser_proactive_reset_every = r(
            "browser_proactive_reset_every", args.browser_proactive_reset_every
        )
        args.browser_download_max_attempts = r(
            "browser_download_max_attempts", args.browser_download_max_attempts
        )
        args.browser_download_retry_min = r(
            "browser_download_retry_min", args.browser_download_retry_min
        )
        args.browser_download_retry_max = r(
            "browser_download_retry_max", args.browser_download_retry_max
        )
        args.browser_cooldown_after_failures = r(
            "browser_cooldown_after_failures", args.browser_cooldown_after_failures
        )
        args.browser_cooldown_min = r("browser_cooldown_min", args.browser_cooldown_min)
        args.browser_cooldown_max = r("browser_cooldown_max", args.browser_cooldown_max)
        args.browser_waf_reset_after_consecutive = r(
            "browser_waf_reset_after_consecutive",
            args.browser_waf_reset_after_consecutive,
        )
        args.browser_waf_cooldown_min = r(
            "browser_waf_cooldown_min", args.browser_waf_cooldown_min
        )
        args.browser_waf_cooldown_max = r(
            "browser_waf_cooldown_max", args.browser_waf_cooldown_max
        )

    return args


def validate_args(args: argparse.Namespace) -> None:
    missing = []
    if not args.company_name:
        missing.append("--company-name")
    if not args.download_from_metadata:
        if not args.api_url:
            missing.append("--api-url")
        if not args.api_payload_file:
            missing.append("--api-payload-file")
    if missing:
        raise SystemExit(f"Missing required args: {', '.join(missing)}")


def main() -> int:
    args = parse_args()
    args = apply_config(args)
    validate_args(args)

    company_slug = safe_filename(args.company_name)
    base_dir = os.path.join(args.base_dir, company_slug)
    case_info_dir = os.path.join(base_dir, "case_info")
    dockets_dir = os.path.join(base_dir, "dockets")
    claims_dir = os.path.join(base_dir, "claims")

    ensure_dir(case_info_dir)
    ensure_dir(dockets_dir)
    ensure_dir(claims_dir)

    log_file = args.log_file or os.path.join(base_dir, "crawl.log")
    logger = setup_logger(log_file, debug=args.debug_request)

    logger.info("Starting crawl")
    logger.info("company=%s", args.company_name)
    logger.info("output_base=%s", os.path.abspath(base_dir))

    session = requests.Session()
    session.headers.update({"User-Agent": args.user_agent})

    import random

    docs_since_reset = 0
    docs_since_pause = 0
    next_long_pause = 0
    next_session_reset = 0

    def schedule_long_pause() -> None:
        nonlocal next_long_pause
        if args.long_pause_every and args.long_pause_every > 0:
            next_long_pause = args.long_pause_every
        elif (
            args.long_pause_min
            and args.long_pause_max
            and args.long_pause_max >= args.long_pause_min
        ):
            next_long_pause = random.randint(12, 20)
        else:
            next_long_pause = 0

    def schedule_session_reset() -> None:
        nonlocal next_session_reset
        if (
            args.session_reset_min
            and args.session_reset_max
            and args.session_reset_max >= args.session_reset_min
        ):
            next_session_reset = random.randint(
                args.session_reset_min, args.session_reset_max
            )
        elif args.session_reset_min and args.session_reset_min > 0:
            next_session_reset = args.session_reset_min
        else:
            next_session_reset = 0

    def reset_session(keep_proxy: bool | None = None) -> None:
        nonlocal session, docs_since_reset
        old = session
        session = requests.Session()
        if keep_proxy is None:
            if old.proxies:
                session.proxies.update(old.proxies)
                session.verify = old.verify
        elif keep_proxy and args.proxy:
            apply_proxy(session)
        session.headers.update({"User-Agent": args.user_agent})
        docs_since_reset = 0
        schedule_session_reset()
        logger.info("session_reset")

    schedule_long_pause()
    schedule_session_reset()

    ua_rotator = UserAgentRotator()

    def pick_ua() -> str:
        return ua_rotator.pick() if args.rotate_user_agent else args.user_agent

    def sleep_with_jitter():
        if args.sleep_min and args.sleep_max and args.sleep_max >= args.sleep_min:
            time.sleep(random.uniform(args.sleep_min, args.sleep_max))
        else:
            return

    def maybe_long_pause() -> None:
        nonlocal docs_since_pause
        if not next_long_pause:
            return
        if docs_since_pause < next_long_pause:
            return
        long_min = (
            args.long_pause_min
            if args.long_pause_min and args.long_pause_min > 0
            else 20.0
        )
        long_max = (
            args.long_pause_max
            if args.long_pause_max and args.long_pause_max >= long_min
            else max(long_min, 60.0)
        )
        pause_for = random.uniform(long_min, long_max)
        logger.info("long_pause seconds=%.2f", pause_for)
        time.sleep(pause_for)
        docs_since_pause = 0
        schedule_long_pause()

    def after_doc_processed() -> None:
        nonlocal docs_since_reset, docs_since_pause
        docs_since_reset += 1
        docs_since_pause += 1
        if next_session_reset and docs_since_reset >= next_session_reset:
            reset_session()
        maybe_long_pause()

    payload = (
        {} if args.download_from_metadata else load_api_payload(args.api_payload_file)
    )
    recap_map = load_recap_mapping(args.recap_map)

    if args.metadata_only and args.download_from_metadata:
        logger.error("Choose only one mode: metadata-only or download-from-metadata")
        return 1

    # Case info scrape
    case_info_data: Dict[str, Any] = {}
    case_info_url = args.case_info_url or (
        infer_home_index_url(args.api_url) if args.api_url else ""
    )
    if case_info_url:
        try:
            case_info_data, html = fetch_case_info(
                case_info_url, pick_ua(), args.timeout
            )
            if html:
                with open(
                    os.path.join(case_info_dir, "home_index.html"),
                    "w",
                    encoding="utf-8",
                ) as f:
                    f.write(html)
            if case_info_data:
                logger.info("case_info_scraped url=%s", case_info_url)
            else:
                logger.warning("case_info_empty url=%s", case_info_url)
        except Exception as e:
            logger.warning("case_info_scrape_failed url=%s error=%s", case_info_url, e)
    else:
        logger.info("case_info_skipped (no case_info_url/api_url)")

    checkpoint_path = args.checkpoint_file or os.path.join(
        case_info_dir, "checkpoint.json"
    )
    checkpoint = load_checkpoint(checkpoint_path)
    checkpoint["last_failure_kind"] = ""
    checkpoint["last_failed_page"] = None
    checkpoint["last_failed_docket"] = None
    save_checkpoint(checkpoint_path, checkpoint)
    completed_pages = completed_pages_set(checkpoint)

    processed_docs = int(checkpoint.get("processed_docs", 0) or 0)
    total_pages = 1
    checkpoint["consecutive_failures"] = 0
    save_checkpoint(checkpoint_path, checkpoint)
    consecutive_failures = 0

    proxy_lock = threading.Lock()
    proxy_enabled = bool(checkpoint.get("proxy_enabled", False))

    def apply_proxy(target: requests.Session) -> None:
        target.proxies.update({"http": args.proxy, "https": args.proxy})
        if args.proxy_cert_path:
            target.verify = args.proxy_cert_path

    if proxy_enabled and args.proxy:
        apply_proxy(session)

    def enable_proxy_if_needed():
        nonlocal proxy_enabled
        if args.proxy:
            with proxy_lock:
                if proxy_enabled:
                    return
                apply_proxy(session)
                proxy_enabled = True
                checkpoint["proxy_enabled"] = True
                save_checkpoint(checkpoint_path, checkpoint)
            logger.warning("proxy_enabled url=%s", args.proxy)
            if args.sleep_min == 0.0 and args.sleep_max == 0.0:
                args.sleep_min = 2.0
                args.sleep_max = 6.0

    proxy_toggles = 0

    def toggle_proxy_mode() -> None:
        nonlocal proxy_enabled, consecutive_failures, proxy_toggles
        proxy_toggles += 1
        if args.max_proxy_toggles and proxy_toggles > args.max_proxy_toggles:
            logger.error("max_proxy_toggles_reached count=%d", proxy_toggles)
            raise SystemExit(2)
        with proxy_lock:
            proxy_enabled = not proxy_enabled
            checkpoint["proxy_enabled"] = proxy_enabled
            save_checkpoint(checkpoint_path, checkpoint)
        reset_session(keep_proxy=proxy_enabled)
        consecutive_failures = 0
        with checkpoint_lock:
            checkpoint["consecutive_failures"] = 0
            checkpoint["last_failure_kind"] = "toggle_proxy"
            save_checkpoint(checkpoint_path, checkpoint)
        logger.warning("proxy_toggled enabled=%s", proxy_enabled)

    def record_failure(
        kind: str, page: int | None = None, docket_no: str | None = None
    ) -> None:
        nonlocal consecutive_failures
        consecutive_failures += 1
        with checkpoint_lock:
            checkpoint["consecutive_failures"] = consecutive_failures
            if page is not None:
                checkpoint["last_failed_page"] = page
            if docket_no:
                checkpoint["last_failed_docket"] = docket_no
            checkpoint["last_failure_kind"] = kind
            save_checkpoint(checkpoint_path, checkpoint)
        if args.proxy and consecutive_failures >= args.toggle_proxy_fail_threshold:
            toggle_proxy_mode()

    def record_success() -> None:
        nonlocal consecutive_failures
        if consecutive_failures:
            consecutive_failures = 0
            checkpoint["consecutive_failures"] = 0
            save_checkpoint(checkpoint_path, checkpoint)

    def build_docket_paths(item, page: int, idx: int) -> tuple[str, str]:
        docket_slug = safe_filename(item.docket_no or f"row_{page}_{idx}")
        title_slug = safe_filename(item.title or "document")
        date_slug = safe_filename(item.date_filed or "")
        pdf_filename = f"{date_slug}_{title_slug}.pdf".strip("_")
        docket_dir = os.path.join(dockets_dir, docket_slug)
        final_pdf_path = os.path.join(docket_dir, pdf_filename)
        return docket_dir, final_pdf_path

    def build_metadata_record(
        item,
        final_pdf_path: str,
        resolved_url: str | None = None,
        file_hash: str | None = None,
    ) -> tuple[str, Dict[str, Any]]:
        record = {
            "docket_number": item.docket_no,
            "document_name": item.title,
            "date_filed": item.date_filed,
            "download_url": resolved_url or item.download_url,
            "local_path": os.path.abspath(final_pdf_path),
            "sha256": file_hash or "",
            "attachments": item.attachments,
        }
        meta_path = os.path.join(os.path.dirname(final_pdf_path), "metadata.json")
        return meta_path, record

    def save_metadata(
        item,
        final_pdf_path: str,
        resolved_url: str | None = None,
        file_hash: str | None = None,
    ) -> None:
        meta_path, record = build_metadata_record(
            item, final_pdf_path, resolved_url, file_hash
        )
        ensure_dir(os.path.dirname(final_pdf_path))
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)

    def fetch_page_with_retry(
        page: int, session_override: requests.Session | None = None
    ) -> Dict[str, Any]:
        attempts = 0
        while True:
            attempts += 1
            try:
                if session_override and proxy_enabled and not session_override.proxies:
                    apply_proxy(session_override)
                data = fetch_api_page(
                    session_override or session,
                    args.api_url,
                    args.referer,
                    payload,
                    page=page,
                    timeout=args.timeout,
                    debug_request=args.debug_request,
                    user_agent=pick_ua(),
                    logger=logger,
                )
                record_success()
                return data
            except Exception as e:
                logger.error("page_fetch_failed page=%d error=%s", page, e)
                record_failure("page_fetch", page=page)
                if session_override and proxy_enabled and not session_override.proxies:
                    apply_proxy(session_override)
                if attempts >= 3:
                    raise
                time.sleep(2.0 * attempts)

    checkpoint_lock = threading.Lock()

    def bump_processed(parallel_mode: bool) -> None:
        nonlocal processed_docs
        with checkpoint_lock:
            processed_docs += 1
            checkpoint["processed_docs"] = processed_docs
            save_checkpoint(checkpoint_path, checkpoint)
        if not parallel_mode:
            after_doc_processed()

    def mark_last_attempted(page: int) -> None:
        with checkpoint_lock:
            checkpoint["last_attempted_page"] = page
            save_checkpoint(checkpoint_path, checkpoint)

    def mark_page_complete(page: int) -> None:
        with checkpoint_lock:
            update_completed_page(checkpoint, page)
            checkpoint["last_successful_page"] = page
            save_checkpoint(checkpoint_path, checkpoint)

    def process_page(
        page: int,
        page_data: Dict[str, Any],
        session_override: requests.Session | None = None,
        parallel_mode: bool = False,
    ) -> bool:
        nonlocal processed_docs
        items = parse_api_rows(page_data, args.api_url, logger=logger)
        page_failed = False
        meta_buffer: list[tuple[str, Dict[str, Any]]] = []
        mark_last_attempted(page)

        def flush_metadata_buffer() -> None:
            nonlocal meta_buffer
            if not meta_buffer:
                return
            for meta_path, record in meta_buffer:
                ensure_dir(os.path.dirname(meta_path))
                with open(meta_path, "w", encoding="utf-8") as f:
                    json.dump(record, f, indent=2)
                bump_processed(parallel_mode)
            meta_buffer = []

        for idx, item in enumerate(items, start=1):
            if args.limit and args.limit > 0 and processed_docs >= args.limit:
                flush_metadata_buffer()
                return False
            # Per-docket logging is noisy; keep failure logs only.
            doc_ua = pick_ua()
            local_session = session_override or session
            docket_dir, final_pdf_path = build_docket_paths(item, page, idx)

            if os.path.exists(final_pdf_path):
                # skip_existing is common; avoid per-docket log noise
                bump_processed(parallel_mode)
                continue

            if args.metadata_only:
                if not item.download_url:
                    logger.info(
                        "skip_no_download_url docket=%s title=%s",
                        item.docket_no,
                        item.title,
                    )
                    continue
                meta_path, record = build_metadata_record(
                    item, final_pdf_path, resolved_url=item.download_url
                )
                meta_buffer.append((meta_path, record))
                if len(meta_buffer) >= args.metadata_flush_size:
                    flush_metadata_buffer()
                # buffered metadata is common; avoid per-docket log noise
                sleep_with_jitter()
                continue

            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix="docket_")
            os.close(tmp_fd)

            download_origin = origin_from_url(args.download_referer) or origin_from_url(
                item.download_url
            )
            resolve_headers = build_browser_headers(
                "download",
                doc_ua,
                referer=args.download_referer,
                origin=download_origin,
            )
            resolved = resolve_download_url(
                local_session, item.download_url, args.timeout, headers=resolve_headers
            )
            ok = download_pdf(
                local_session,
                resolved,
                tmp_path,
                timeout=args.timeout,
                max_retries=args.max_retries,
                logger=logger,
                debug_request=args.debug_request,
                referer=args.download_referer,
                user_agent=doc_ua,
            )

            if not ok and item.docket_no in recap_map:
                recap_url = recap_map[item.docket_no]
                ok = download_pdf(
                    session,
                    recap_url,
                    tmp_path,
                    timeout=args.timeout,
                    max_retries=args.max_retries,
                    logger=logger,
                    debug_request=args.debug_request,
                    referer=args.download_referer,
                    user_agent=pick_ua(),
                )
                if ok:
                    resolved = recap_url

            if not ok:
                record_failure("download", page=page, docket_no=item.docket_no)
                if args.proxy and session.proxies:
                    ok = download_pdf(
                        local_session,
                        resolved,
                        tmp_path,
                        timeout=args.timeout,
                        max_retries=args.max_retries,
                        logger=logger,
                        debug_request=args.debug_request,
                        referer=args.download_referer,
                        user_agent=doc_ua,
                    )
                if not ok:
                    logger.error(
                        "download_failed docket=%s title=%s", item.docket_no, item.title
                    )
                    page_failed = True
                    try:
                        os.remove(tmp_path)
                    except FileNotFoundError:
                        pass
                    sleep_with_jitter()
                    continue

            ensure_dir(docket_dir)
            shutil.move(tmp_path, final_pdf_path)
            file_hash = sha256_file(final_pdf_path)
            save_metadata(
                item, final_pdf_path, resolved_url=resolved, file_hash=file_hash
            )
            # saved pdf logged at page-level completion to reduce noise
            bump_processed(parallel_mode)
            record_success()
            sleep_with_jitter()

        if args.metadata_only:
            flush_metadata_buffer()
        return not page_failed

    # Streaming mode
    try:
        if args.download_from_metadata:
            browser_dl = None
            try:
                if args.download_with_browser and args.max_workers <= 1:
                    try:
                        from .browser_downloader import BrowserDownloader
                        proxy_server = args.proxy if (proxy_enabled and args.proxy) else None
                        if proxy_server is not None and not isinstance(proxy_server, str):
                            logger.warning("proxy_invalid_type type=%s", type(proxy_server).__name__)
                            proxy_server = None
                        browser_dl = BrowserDownloader(
                            browser_type=args.browser_type,
                            headless=args.browser_headless,
                            timeout_ms=args.browser_timeout,
                            user_agent=args.user_agent,
                            warmup_url=args.download_referer,
                            proxy_server=proxy_server,
                        )
                    except Exception as e:
                        logger.error("browser_download_init_failed error=%s", e)
                        return 1

                def parse_status_list(value):
                    if value is None:
                        return set()
                    if isinstance(value, list):
                        return {int(v) for v in value}
                    if isinstance(value, str):
                        return {int(v.strip()) for v in value.split(",") if v.strip()}
                    return set()

                reset_statuses = parse_status_list(args.browser_reset_on_statuses) or {
                    202,
                    403,
                    503,
                }
                waf_header = (
                    args.browser_reset_on_waf_header or "x-amzn-waf-action:challenge"
                )
                body_keywords = args.browser_reset_on_body_keywords or [
                    "ERROR: The request could not be satisfied",
                    "Request blocked",
                    "x-amzn-waf-action",
                    "challenge",
                ]
                consecutive_browser_failures = 0
                consecutive_waf = 0
                resets = []
                downloads_since_reset = 0

                def should_reset_from_result(result: dict) -> bool:
                    status = result.get("status")
                    headers = {
                        k.lower(): v for k, v in (result.get("headers") or {}).items()
                    }
                    body = (result.get("body_snip") or "").lower()
                    if status in reset_statuses:
                        return True
                    if waf_header:
                        key, _, value = waf_header.partition(":")
                        key = key.strip().lower()
                        val = value.strip().lower()
                        if key in headers and (
                            not val or val in headers.get(key, "").lower()
                        ):
                            return True
                    for kw in body_keywords:
                        if kw.lower() in body:
                            return True
                    return False

                def maybe_reset_browser(reason: str, url: str | None = None) -> None:
                    nonlocal \
                        browser_dl, \
                        consecutive_browser_failures, \
                        consecutive_waf, \
                        downloads_since_reset, \
                        resets
                    if not browser_dl:
                        return
                    logger.warning(
                        "browser_reset_triggered reason=%s consecutive_failures=%d downloads_since_reset=%d",
                        reason,
                        consecutive_browser_failures,
                        downloads_since_reset,
                    )
                    now = time.time()
                    resets = [
                        t
                        for t in resets
                        if not args.browser_reset_window_seconds
                        or (now - t) <= args.browser_reset_window_seconds
                    ]
                    if (
                        args.browser_max_resets_in_window
                        and len(resets) >= args.browser_max_resets_in_window
                    ):
                        logger.error("browser_max_resets_reached count=%d", len(resets))
                        raise SystemExit(3)
                    logger.warning("browser_reset reason=%s", reason)
                    try:
                        browser_dl.close()
                    except Exception:
                        pass
                    browser_dl = BrowserDownloader(
                        browser_type=args.browser_type,
                        headless=args.browser_headless,
                        timeout_ms=args.browser_timeout,
                        user_agent=args.user_agent,
                        warmup_url=args.download_referer,
                    )
                    resets.append(now)
                    consecutive_browser_failures = 0
                    consecutive_waf = 0
                    downloads_since_reset = 0
                    if url and not args.browser_headless:
                        try:
                            browser_dl.navigate(url, referer=args.download_referer)
                        except Exception:
                            pass
                    if args.browser_reset_pause_min and args.browser_reset_pause_max:
                        pause_for = random.uniform(
                            args.browser_reset_pause_min, args.browser_reset_pause_max
                        )
                        logger.info("browser_reset_pause seconds=%.2f", pause_for)
                        time.sleep(pause_for)

                target_dockets = None
                if args.target_dockets_file:
                    try:
                        with open(args.target_dockets_file, "r", encoding="utf-8") as f:
                            target_dockets = {
                                line.strip()
                                for line in f
                                if line.strip() and not line.startswith("#")
                            }
                    except Exception as e:
                        logger.error("target_dockets_load_failed path=%s error=%s", args.target_dockets_file, e)
                        return 1

                meta_files = []
                for root, _, files in os.walk(dockets_dir):
                    if "metadata.json" in files:
                        if target_dockets is not None:
                            docket_dir = os.path.basename(root)
                            if docket_dir not in target_dockets:
                                continue
                        meta_files.append(os.path.join(root, "metadata.json"))
                total_docs = len(meta_files)
                logger.info("download_from_metadata files=%d", total_docs)
                meta_lock = threading.Lock()
                progress_lock = threading.Lock()
                already_downloaded = 0
                session_downloads = 0
                session_failures = 0
                session_processed = 0
                last_progress_ts = time.time()
                start_ts = time.time()
                progress_path = os.path.join("resources", "download_progress.json")

                def save_progress(now: float) -> None:
                    ensure_dir(os.path.dirname(progress_path))
                    snapshot = {
                        "already_downloaded": already_downloaded,
                        "session_downloads": session_downloads,
                        "session_failures": session_failures,
                        "session_processed": session_processed,
                        "total_docs": total_docs,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "elapsed_seconds": round(now - start_ts, 2),
                    }
                    with open(progress_path, "w", encoding="utf-8") as f:
                        json.dump(snapshot, f, indent=2)

                def log_progress(force: bool = False) -> None:
                    nonlocal last_progress_ts
                    now = time.time()
                    if not force and now - last_progress_ts < 60:
                        return
                    last_progress_ts = now
                    with progress_lock:
                        logger.info(
                            "download_progress already_downloaded=%d session_downloads=%d session_failures=%d session_processed=%d total_docs=%d",
                            already_downloaded,
                            session_downloads,
                            session_failures,
                            session_processed,
                            total_docs,
                        )
                        save_progress(now)

                def download_one(meta_path: str, browser_box: dict | None = None) -> None:
                    nonlocal \
                        consecutive_browser_failures, \
                        consecutive_waf, \
                        downloads_since_reset
                    nonlocal \
                        already_downloaded, \
                        session_downloads, \
                        session_failures, \
                        session_processed
                    with open(meta_path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    download_url = meta.get("download_url")
                    resolved_existing = meta.get("resolved_url")
                    local_path = meta.get("local_path")
                    if not download_url or not local_path:
                        logger.warning("metadata_missing_fields path=%s", meta_path)
                        return
                    if os.path.exists(local_path):
                        logger.info("skip_existing pdf=%s", local_path)
                        with progress_lock:
                            already_downloaded += 1
                            session_processed += 1
                        if session_processed % 100 == 0:
                            log_progress()
                        return
                    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".pdf", prefix="docket_")
                    os.close(tmp_fd)
                    doc_ua = pick_ua()
                    download_origin = origin_from_url(
                        args.download_referer
                    ) or origin_from_url(download_url)
                    resolve_headers = build_browser_headers(
                        "download",
                        doc_ua,
                        referer=args.download_referer,
                        origin=download_origin,
                    )
                    if proxy_enabled and args.proxy and not session.proxies:
                        apply_proxy(session)
                    resolved = resolved_existing or resolve_download_url(
                        session, download_url, args.timeout, headers=resolve_headers
                    )
                    if resolved and resolved != resolved_existing:
                        meta["resolved_url"] = resolved
                        with meta_lock:
                            with open(meta_path, "w", encoding="utf-8") as f:
                                json.dump(meta, f, indent=2)

                    if (
                        args.download_jitter_min
                        and args.download_jitter_max
                        and args.download_jitter_max >= args.download_jitter_min
                    ):
                        time.sleep(
                            random.uniform(
                                args.download_jitter_min, args.download_jitter_max
                            )
                        )

                    if args.download_with_browser:
                        browser = browser_dl
                        if browser_box is not None:
                            desired_proxy = args.proxy if (proxy_enabled and args.proxy) else None
                            if desired_proxy is not None and not isinstance(desired_proxy, str):
                                logger.warning(
                                    "proxy_invalid_type type=%s", type(desired_proxy).__name__
                                )
                                desired_proxy = None
                            current_proxy = browser_box.get("proxy_server")
                            browser = browser_box.get("browser")
                            if browser is None or current_proxy != desired_proxy:
                                logger.debug(
                                    "browser_proxy_switch old=%s new=%s",
                                    current_proxy,
                                    desired_proxy,
                                )
                                if browser is not None:
                                    try:
                                        browser.close()
                                    except Exception:
                                        pass
                                from .browser_downloader import BrowserDownloader
                                browser = BrowserDownloader(
                                    browser_type=args.browser_type,
                                    headless=args.browser_headless,
                                    timeout_ms=args.browser_timeout,
                                    user_agent=args.user_agent,
                                    warmup_url=args.download_referer,
                                    proxy_server=desired_proxy,
                                )
                                browser_box["browser"] = browser
                                browser_box["proxy_server"] = desired_proxy
                        ok = False
                        local_consecutive_failures = 0
                        local_consecutive_waf = 0
                        for attempt in range(1, args.browser_download_max_attempts + 1):
                            result = browser.download(
                                resolved, tmp_path, referer=args.download_referer
                            )
                            ok = bool(result.get("ok"))
                            if ok:
                                break
                            logger.error(
                                "browser_download_failed attempt=%d/%d url=%s status=%s headers=%s",
                                attempt,
                                args.browser_download_max_attempts,
                                resolved,
                                result.get("status"),
                                result.get("headers"),
                            )
                            local_consecutive_failures += 1
                            headers = result.get("headers") or {}
                            waf_action = ""
                            for k, v in headers.items():
                                if k.lower() == "x-amzn-waf-action":
                                    waf_action = str(v).lower()
                                    break
                            if waf_action:
                                local_consecutive_waf += 1
                                if (
                                    args.browser_waf_reset_after_consecutive
                                    and local_consecutive_waf
                                    >= args.browser_waf_reset_after_consecutive
                                ):
                                    if (
                                        args.browser_waf_cooldown_min
                                        and args.browser_waf_cooldown_max
                                    ):
                                        pause_for = random.uniform(
                                            args.browser_waf_cooldown_min,
                                            args.browser_waf_cooldown_max,
                                        )
                                        logger.warning(
                                            "browser_waf_cooldown seconds=%.2f",
                                            pause_for,
                                        )
                                        time.sleep(pause_for)
                                    local_consecutive_waf = 0
                            if (
                                local_consecutive_failures
                                >= args.browser_reset_after_consecutive
                            ):
                                if (
                                    args.browser_cooldown_after_failures
                                    and local_consecutive_failures
                                    >= args.browser_cooldown_after_failures
                                ):
                                    pause_for = random.uniform(
                                        args.browser_cooldown_min,
                                        args.browser_cooldown_max,
                                    )
                                    logger.warning(
                                        "browser_cooldown seconds=%.2f", pause_for
                                    )
                                    time.sleep(pause_for)
                                    local_consecutive_failures = 0
                            if attempt < args.browser_download_max_attempts:
                                pause_for = random.uniform(
                                    args.browser_download_retry_min,
                                    args.browser_download_retry_max,
                                )
                                time.sleep(pause_for)
                    else:
                        if proxy_enabled and not session.proxies:
                            apply_proxy(session)
                        ok = download_pdf(
                            session,
                            resolved,
                            tmp_path,
                            timeout=args.timeout,
                            max_retries=args.max_retries,
                            logger=logger,
                            debug_request=args.debug_request,
                            referer=args.download_referer,
                            user_agent=doc_ua,
                        )
                    if not ok:
                        record_failure("download")
                        logger.error(
                            "download_failed metadata=%s url=%s",
                            meta_path,
                            download_url,
                        )
                        try:
                            os.remove(tmp_path)
                        except FileNotFoundError:
                            pass
                        with progress_lock:
                            session_failures += 1
                            session_processed += 1
                        if session_processed % 100 == 0:
                            log_progress()
                        sleep_with_jitter()
                        return
                    ensure_dir(os.path.dirname(local_path))
                    shutil.move(tmp_path, local_path)
                    file_hash = sha256_file(local_path)
                    meta["sha256"] = file_hash
                    meta["local_path"] = os.path.abspath(local_path)
                    meta["resolved_url"] = resolved
                    with meta_lock:
                        with open(meta_path, "w", encoding="utf-8") as f:
                            json.dump(meta, f, indent=2)
                    logger.info("saved pdf=%s", os.path.abspath(local_path))
                    with progress_lock:
                        session_downloads += 1
                        session_processed += 1
                    if session_processed % 100 == 0:
                        log_progress()
                    after_doc_processed()
                    sleep_with_jitter()

                if args.download_with_browser and args.max_workers > 1:
                    from concurrent.futures import ThreadPoolExecutor, as_completed

                    def worker(paths: list[str]) -> None:
                        browser_box: dict = {"browser": None, "proxy_server": None}
                        try:
                            for p in paths:
                                download_one(p, browser_box=browser_box)
                        finally:
                            browser = browser_box.get("browser")
                            if browser is not None:
                                browser.close()

                    chunks = [
                        meta_files[i :: args.max_workers]
                        for i in range(args.max_workers)
                    ]
                    with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
                        futures = {
                            executor.submit(worker, chunk): idx
                            for idx, chunk in enumerate(chunks)
                        }
                        for future in as_completed(futures):
                            try:
                                future.result()
                            except Exception as e:
                                logger.exception("download_worker_failed error=%s", e)
                else:
                    browser_box = {
                        "browser": browser_dl,
                        "proxy_server": (args.proxy if (proxy_enabled and args.proxy) else None),
                    }
                    for meta_path in meta_files:
                        download_one(meta_path, browser_box=browser_box)
            finally:
                try:
                    log_progress(force=True)
                    elapsed = time.time() - start_ts
                    logger.info(
                        "download_summary already_downloaded=%d session_downloads=%d session_failures=%d session_processed=%d total_docs=%d elapsed_seconds=%.2f",
                        already_downloaded,
                        session_downloads,
                        session_failures,
                        session_processed,
                        total_docs,
                        elapsed,
                    )
                except Exception:
                    pass
                if browser_dl:
                    try:
                        browser_dl.close()
                    except Exception:
                        pass
            case_info_data = case_info_data or {}
            case_info = {
                "company_name": args.company_name,
                "api_url": args.api_url,
                "referer": args.referer,
                "download_referer": args.download_referer,
                "case_info_url": case_info_url,
                "crawled_at": datetime.now(timezone.utc).isoformat(),
                "items_found": processed_docs,
                "user_agent": args.user_agent,
                "payload_file": os.path.abspath(args.api_payload_file)
                if args.api_payload_file
                else "",
                "api_meta": {},
                "case_info_sections": case_info_data or {},
            }
            with open(
                os.path.join(case_info_dir, "case_info.json"), "w", encoding="utf-8"
            ) as f:
                json.dump(case_info, f, indent=2)
            logger.info("Download-only complete")
            return 0

        if args.fetch_all:
            first = fetch_page_with_retry(1)
            total_records = int(first.get("records", 0) or 0)
            rows_per_page = int(payload.get("rows", 20) or 20)
            total_pages = int(first.get("total", 0) or 0)
            if not total_pages and rows_per_page > 0:
                total_pages = (total_records + rows_per_page - 1) // rows_per_page
            meta = {
                "records": total_records,
                "rows_per_page": rows_per_page,
                "total_pages": total_pages,
            }
            logger.info(
                "fetch_all enabled: records=%d rows_per_page=%d total_pages=%d",
                total_records,
                rows_per_page,
                total_pages,
            )

            if 1 not in completed_pages:
                ok_page = process_page(1, first)
                if ok_page:
                    mark_page_complete(1)
                logger.info(
                    "page_complete page=%d status=%s", 1, "ok" if ok_page else "partial"
                )

            if args.metadata_only and args.max_workers and args.max_workers > 1:
                from concurrent.futures import ThreadPoolExecutor, as_completed

                def worker(p: int) -> tuple[int, bool]:
                    worker_session = requests.Session()
                    worker_session.headers.update({"User-Agent": pick_ua()})
                    if proxy_enabled:
                        apply_proxy(worker_session)
                    data = fetch_page_with_retry(p, session_override=worker_session)
                    ok = process_page(
                        p, data, session_override=worker_session, parallel_mode=True
                    )
                    return p, ok

                pages = [
                    p for p in range(2, total_pages + 1) if p not in completed_pages
                ]
                with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
                    futures = {executor.submit(worker, p): p for p in pages}
                    for future in as_completed(futures):
                        page = futures[future]
                        try:
                            _, ok_page = future.result()
                            if ok_page:
                                mark_page_complete(page)
                            logger.info(
                                "page_complete page=%d status=%s",
                                page,
                                "ok" if ok_page else "partial",
                            )
                        except Exception as e:
                            logger.error("page_worker_failed page=%d error=%s", page, e)
                            record_failure("page_worker", page=page)
                        if (
                            args.limit
                            and args.limit > 0
                            and processed_docs >= args.limit
                        ):
                            break
            else:
                for page in range(2, total_pages + 1):
                    if page in completed_pages:
                        continue
                    page_data = fetch_page_with_retry(page)
                    ok_page = process_page(page, page_data)
                    if ok_page:
                        mark_page_complete(page)
                    logger.info(
                        "page_complete page=%d status=%s",
                        page,
                        "ok" if ok_page else "partial",
                    )
                    if args.limit and args.limit > 0 and processed_docs >= args.limit:
                        break
        else:
            data = fetch_page_with_retry(int(payload.get("page", 1) or 1))
            _ = process_page(1, data)
    except requests.RequestException as e:
        logger.error("Failed to fetch API data: %s", e)
        return 1
    except ValueError as e:
        logger.error("Failed to parse API JSON: %s", e)
        return 1

    case_info = {
        "company_name": args.company_name,
        "api_url": args.api_url,
        "referer": args.referer,
        "download_referer": args.download_referer,
        "case_info_url": case_info_url,
        "crawled_at": datetime.now(timezone.utc).isoformat(),
        "items_found": processed_docs,
        "user_agent": args.user_agent,
        "payload_file": os.path.abspath(args.api_payload_file)
        if args.api_payload_file
        else "",
        "api_meta": meta,
        "case_info_sections": case_info_data or {},
    }
    with open(
        os.path.join(case_info_dir, "case_info.json"), "w", encoding="utf-8"
    ) as f:
        json.dump(case_info, f, indent=2)

    logger.info("Crawl complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
