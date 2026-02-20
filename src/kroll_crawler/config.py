from __future__ import annotations

import json
import yaml
from typing import Any, Dict

def _merge_section(config: Dict[str, Any], section: str, keys: Dict[str, str]) -> None:
    section_data = config.get(section)
    if not isinstance(section_data, dict):
        return
    for key, dest in keys.items():
        if key not in section_data:
            continue
        if dest not in config:
            config[dest] = section_data[key]
            continue
        if dest == section and isinstance(config.get(dest), dict):
            config[dest] = section_data[key]


def _normalize_config(config: Dict[str, Any]) -> Dict[str, Any]:
    _merge_section(
        config,
        "case",
        {
            "company_name": "company_name",
            "case_info_url": "case_info_url",
        },
    )
    _merge_section(
        config,
        "api",
        {
            "api_url": "api_url",
            "api_payload_file": "api_payload_file",
            "referer": "referer",
            "fetch_all": "fetch_all",
            "debug_request": "debug_request",
        },
    )
    _merge_section(
        config,
        "download",
        {
            "download_referer": "download_referer",
            "metadata_only": "metadata_only",
            "download_from_metadata": "download_from_metadata",
            "download_with_browser": "download_with_browser",
            "browser_type": "browser_type",
            "browser_headless": "browser_headless",
            "browser_timeout": "browser_timeout",
            "browser_rules_file": "browser_rules_file",
            "browser_reset_on_statuses": "browser_reset_on_statuses",
            "browser_reset_on_waf_header": "browser_reset_on_waf_header",
            "browser_reset_on_body_keywords": "browser_reset_on_body_keywords",
            "browser_reset_after_consecutive": "browser_reset_after_consecutive",
            "browser_reset_pause_min": "browser_reset_pause_min",
            "browser_reset_pause_max": "browser_reset_pause_max",
            "browser_max_resets_in_window": "browser_max_resets_in_window",
            "browser_reset_window_seconds": "browser_reset_window_seconds",
            "browser_proactive_reset_every": "browser_proactive_reset_every",
            "browser_download_max_attempts": "browser_download_max_attempts",
            "browser_download_retry_min": "browser_download_retry_min",
            "browser_download_retry_max": "browser_download_retry_max",
            "browser_cooldown_after_failures": "browser_cooldown_after_failures",
            "browser_cooldown_min": "browser_cooldown_min",
            "browser_cooldown_max": "browser_cooldown_max",
            "browser_waf_reset_after_consecutive": "browser_waf_reset_after_consecutive",
            "browser_waf_cooldown_min": "browser_waf_cooldown_min",
            "browser_waf_cooldown_max": "browser_waf_cooldown_max",
            "target_dockets_file": "target_dockets_file",
        },
    )
    _merge_section(
        config,
        "proxy",
        {
            "proxy": "proxy",
            "proxy_cert_path": "proxy_cert_path",
            "toggle_proxy_fail_threshold": "toggle_proxy_fail_threshold",
            "max_proxy_toggles": "max_proxy_toggles",
        },
    )
    _merge_section(
        config,
        "runtime",
        {
            "user_agent": "user_agent",
            "rotate_user_agent": "rotate_user_agent",
            "timeout": "timeout",
            "max_retries": "max_retries",
            "max_workers": "max_workers",
            "limit": "limit",
            "sleep_min": "sleep_min",
            "sleep_max": "sleep_max",
            "download_jitter_min": "download_jitter_min",
            "download_jitter_max": "download_jitter_max",
            "long_pause_every": "long_pause_every",
            "long_pause_min": "long_pause_min",
            "long_pause_max": "long_pause_max",
            "session_reset_min": "session_reset_min",
            "session_reset_max": "session_reset_max",
            "metadata_flush_size": "metadata_flush_size",
        },
    )
    _merge_section(
        config,
        "paths",
        {
            "base_dir": "base_dir",
            "log_file": "log_file",
            "recap_map": "recap_map",
        },
    )
    _merge_section(
        config,
        "checkpoint",
        {
            "checkpoint_file": "checkpoint_file",
        },
    )
    return config


def load_config(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    if path.endswith(".json"):
        return _normalize_config(json.loads(content))

    if path.endswith(".yml") or path.endswith(".yaml"):
        return _normalize_config(yaml.safe_load(content) or {})

    # Fallback: try JSON first, then YAML if available
    try:
        return _normalize_config(json.loads(content))
    except Exception:
        if yaml is None:
            raise RuntimeError("Config format not recognized; use .json or install pyyaml")
        return _normalize_config(yaml.safe_load(content) or {})
