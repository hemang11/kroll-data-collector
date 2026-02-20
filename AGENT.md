# Kroll Docket Crawler Agent Notes

This repo crawls Kroll restructuring dockets (e.g., FTX) and stores PDFs + per‑docket metadata.
It supports metadata‑only collection, targeted downloads, proxy toggling, and browser‑based PDF retrieval.

## Key Concepts
- **Metadata-only**: Pulls docket lists and writes `metadata.json` per docket folder.
- **Download-from-metadata**: Reads existing metadata and downloads PDFs.
- **Target list**: `resources/target_dockets.txt` limits downloads to selected docket folders.
- **Progress tracking**: `resources/download_progress.json` is updated during download-from-metadata.
- **Checkpoint**: `resources/checkpoint.json` tracks crawl state and proxy toggles.

## Common Commands
Run with YAML config:
```bash
python3 -m kroll_crawler.cli --config config/crawl_config.yaml
```

Generate target list:
```bash
python3 scripts/target_dockets.py --company ftx
```

Install Playwright (for browser downloads):
```bash
python3 -m playwright install
```

## Data Layout
- `data/<company>/dockets/` = not-yet-downloaded (metadata-only or pending)
- `data/<company>/downloaded_dockets/` = downloaded PDFs
- `data/<company>/case_info/` = case info snapshots

## Proxy & Browser Notes
- Proxy is applied to requests sessions and Playwright via `proxy.server`.
- Browser instances are rebuilt when proxy toggles.
- WAF/captcha is handled in headful mode; minimize resets to avoid repeated challenges.

## Configuration
Main config: `config/crawl_config.yaml`
- `download.target_dockets_file` for targeted downloads
- `proxy.proxy` for HTTP proxy server
- `runtime.max_workers` to scale parallel browser sessions
- `runtime.download_jitter_min/max` for per-download pacing
