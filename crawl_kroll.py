#!/usr/bin/env python3
"""Backward-compatible entrypoint. Use `python -m kroll_crawler.cli` instead."""

from kroll_crawler.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
