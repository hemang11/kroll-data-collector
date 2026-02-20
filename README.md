# Kroll Docket Crawler

Fetches docket PDFs from Kroll case sites and stores them as raw data with per-docket metadata.
Includes metadata-first crawling, target list filtering, proxy support, and browser-based downloads.

## Install (uv)
```bash
uv venv
source .venv/bin/activate
uv sync
```

## Run (config file)
```bash
python3 -m kroll_crawler.cli --config config/crawl_config.yaml
```

## Run (module)
```bash
python3 -m kroll_crawler.cli --company-name "ftx" \
  --api-url "https://restructuring.ra.kroll.com/FTX/Home-LoadDocketData" \
  --api-payload-file resources/payloads/ftx_payload.json \
  --case-info-url "https://restructuring.ra.kroll.com/FTX/Home-Index" \
  --fetch-all \
  --rotate-user-agent
```

## Tests
```bash
uv sync --extra test
pytest
```

## Playwright (for browser downloads)
If you enable `download_with_browser`, install Playwright's browser binaries:
```bash
python3 -m playwright install
```

## Targeted Downloads
Generate a high-signal target list (plan/order/motion/objection/report/declaration/omnibus),
excluding transfer/assignment/claim, and skip already-downloaded PDFs:
```bash
python3 scripts/target_dockets.py --company ftx
```

The target list is written to:
- `resources/target_dockets.txt`

The crawler can be configured to only download these:
```yaml
download:
  target_dockets_file: resources/target_dockets.txt
```

## Progress Tracking
While running download-from-metadata, progress snapshots are written to:
- `resources/download_progress.json`

Example fields:
- `already_downloaded`
- `session_downloads`
- `session_failures`
- `session_processed`
- `total_docs`

## Layout
- `config/` config files for runs
- `resources/` static inputs like API payloads
- `src/` package source
- `tests/` unit tests
- `data/` outputs (PDFs + metadata)

## Output Structure
- `data/<company_name>/case_info/case_info.json`
- `data/<company_name>/case_info/home_index.html`
- `resources/checkpoint.json`
- `data/<company_name>/crawl.log`
- `data/<company_name>/dockets/<docket_number>/<date>_<document_name>.pdf`
- `data/<company_name>/dockets/<docket_number>/metadata.json`
- `data/<company_name>/downloaded_dockets/` (downloaded PDFs moved here)
- `data/<company_name>/claims/`
