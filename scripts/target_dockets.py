#!/usr/bin/env python3
import argparse
import json
import os
from typing import List


DEFAULT_INCLUDE = [
    "plan",
    "order",
    "motion",
    "objection",
    "report",
    "declaration",
    "omnibus",
]

DEFAULT_EXCLUDE = [
    "transfer",
    "assignment",
    "transfer/assignment",
    "claim",
]


def split_csv(value: str) -> List[str]:
    if not value:
        return []
    return [v.strip().lower() for v in value.split(",") if v.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description="Create target docket list by keyword filtering.")
    parser.add_argument("--base", default="data", help="Base data directory")
    parser.add_argument("--company", required=True, help="Company slug (e.g., ftx)")
    parser.add_argument(
        "--include",
        default=",".join(DEFAULT_INCLUDE),
        help="Comma-separated keywords to include (case-insensitive)",
    )
    parser.add_argument(
        "--exclude",
        default=",".join(DEFAULT_EXCLUDE),
        help="Comma-separated keywords to exclude (case-insensitive)",
    )
    parser.add_argument(
        "--out",
        default="resources/target_dockets.txt",
        help="Output file path (newline-separated docket folder names)",
    )
    args = parser.parse_args()

    include = split_csv(args.include)
    exclude = split_csv(args.exclude)

    dockets_dir = os.path.join(args.base, args.company, "dockets")
    if not os.path.isdir(dockets_dir):
        raise SystemExit(f"Missing dockets dir: {dockets_dir}")

    targets: List[str] = []
    for root, _, files in os.walk(dockets_dir):
        if "metadata.json" not in files:
            continue
        meta_path = os.path.join(root, "metadata.json")
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            continue
        title = (meta.get("document_name") or "").lower()
        if include and not any(k in title for k in include):
            continue
        if exclude and any(k in title for k in exclude):
            continue
        local_path = meta.get("local_path")
        if local_path and os.path.exists(local_path):
            continue
        docket_dir = os.path.basename(root)
        targets.append(docket_dir)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for d in sorted(set(targets)):
            f.write(d + "\n")

    print(f"targets={len(set(targets))} out={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
