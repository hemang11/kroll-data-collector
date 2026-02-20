#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 3 ]]; then
  echo "Usage: $0 <company_name> <api_url> <payload_file> [referer] [limit] [--fetch-all] [--max-workers N] [--debug-request]" >&2
  echo "Example: $0 ftx https://restructuring.ra.kroll.com/FTX/Home-LoadDocketData payload.txt 0 --fetch-all --max-workers 8 --debug-request" >&2
  exit 1
fi

COMPANY_NAME="$1"
API_URL="$2"
PAYLOAD_FILE="$3"
REFERER=""
LIMIT="0"

shift 3 || true

if [[ $# -gt 0 && "$1" == http* ]]; then
  REFERER="$1"
  shift 1
fi

if [[ $# -gt 0 && "$1" =~ ^[0-9]+$ ]]; then
  LIMIT="$1"
  shift 1
fi

EXTRA_ARGS=("$@")

CMD=(python3 -m kroll_crawler.cli --company-name "$COMPANY_NAME" --api-url "$API_URL" --api-payload-file "$PAYLOAD_FILE" --limit "$LIMIT")

if [[ -n "$REFERER" ]]; then
  CMD+=(--referer "$REFERER")
fi

"${CMD[@]}" "${EXTRA_ARGS[@]}"
