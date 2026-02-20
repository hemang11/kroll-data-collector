#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

BAD_SUBSTRINGS = ["Home-DocketInfo?DockRelatedSearchValue="]


def is_bad_url(url: str) -> bool:
    return any(s in url for s in BAD_SUBSTRINGS)


def clean_metadata_file(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False

    changed = False
    download_url = data.get("download_url")
    if isinstance(download_url, str) and is_bad_url(download_url):
        data["download_url"] = ""
        data["resolved_url"] = ""
        changed = True

    attachments = data.get("attachments")
    if isinstance(attachments, list):
        new_attachments = []
        for att in attachments:
            if not isinstance(att, dict):
                continue
            url = att.get("download_url")
            if isinstance(url, str) and is_bad_url(url):
                changed = True
                continue
            new_attachments.append(att)
        data["attachments"] = new_attachments

    if changed:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    download_url = data.get("download_url")
    if not isinstance(download_url, str) or not download_url.strip():
        try:
            folder = path.parent
            for child in folder.iterdir():
                child.unlink()
            folder.rmdir()
            return True
        except Exception:
            return changed
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean bad Home-DocketInfo URLs from metadata.json files")
    parser.add_argument("--base", default="data", help="Base data directory")
    parser.add_argument("--company", default="ftx", help="Company slug")
    args = parser.parse_args()

    base = Path(args.base) / args.company / "dockets"
    if not base.exists():
        print(f"No dockets directory: {base}")
        return 1

    total = 0
    changed = 0
    for meta_path in base.rglob("metadata.json"):
        total += 1
        if clean_metadata_file(meta_path):
            changed += 1

    print(f"Scanned {total} metadata files; cleaned {changed}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
