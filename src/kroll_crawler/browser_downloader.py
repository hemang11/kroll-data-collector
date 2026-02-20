from __future__ import annotations

from typing import Optional


class BrowserDownloader:
    def __init__(
        self,
        browser_type: str = "chromium",
        headless: bool = True,
        timeout_ms: int = 60000,
        user_agent: Optional[str] = None,
        warmup_url: Optional[str] = None,
        proxy_server: Optional[str] = None,
    ) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:  # pragma: no cover
            raise RuntimeError("playwright is required for browser downloads") from e

        self._pw = sync_playwright().start()
        browser_launcher = getattr(self._pw, browser_type, None)
        if browser_launcher is None:
            self._pw.stop()
            raise RuntimeError(f"Unsupported browser_type: {browser_type}")
        self._headless = headless
        self._proxy_server = proxy_server
        launch_kwargs = {"headless": headless}
        if proxy_server:
            launch_kwargs["proxy"] = {"server": proxy_server}
        self._browser = browser_launcher.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            accept_downloads=True,
            user_agent=user_agent,
        )
        self._timeout_ms = timeout_ms
        self._page = self._context.new_page()

        if warmup_url:
            try:
                self._page.goto(warmup_url, wait_until="domcontentloaded", timeout=timeout_ms)
            except Exception:
                pass

    def download(self, url: str, out_path: str, referer: Optional[str] = None) -> dict:
        if not self._headless:
            last_resp = {"status": None, "headers": {}, "body_snip": "", "url": ""}
            def capture_response(resp):
                try:
                    if url in resp.url:
                        last_resp["status"] = resp.status
                        last_resp["headers"] = dict(resp.headers)
                        last_resp["url"] = resp.url
                except Exception:
                    pass
            self._page.on("response", capture_response)
            try:
                with self._page.expect_download(timeout=self._timeout_ms) as dl_info:
                    self._page.goto(url, wait_until="domcontentloaded", referer=referer, timeout=self._timeout_ms)
                download = dl_info.value
                download.save_as(out_path)
                return {"ok": True, "status": last_resp["status"], "headers": last_resp["headers"], "body_snip": ""}
            except Exception as e:
                # Fallback: fetch bytes via request API (reuses context cookies)
                try:
                    headers = {"Referer": referer} if referer else {}
                    resp = self._page.request.get(url, headers=headers, timeout=self._timeout_ms)
                    status = resp.status
                    headers_map = dict(resp.headers)
                    body = resp.body()
                    # Accept only PDF-ish bytes
                    if body and body[:4] == b"%PDF":
                        with open(out_path, "wb") as f:
                            f.write(body)
                        return {"ok": True, "status": status, "headers": headers_map, "body_snip": ""}
                    body_snip = ""
                    if body:
                        body_snip = body[:1000].decode("utf-8", errors="ignore")
                    return {"ok": False, "error": str(e), "status": status, "headers": headers_map, "body_snip": body_snip}
                except Exception:
                    try:
                        last_resp["body_snip"] = self._page.content()[:1000]
                    except Exception:
                        last_resp["body_snip"] = ""
                    return {"ok": False, "error": str(e), "status": last_resp["status"], "headers": last_resp["headers"], "body_snip": last_resp["body_snip"]}
            finally:
                try:
                    self._page.remove_listener("response", capture_response)
                except Exception:
                    pass
        headers = {"Referer": referer} if referer else {}
        try:
            resp = self._page.request.get(url, headers=headers, timeout=self._timeout_ms)
            status = resp.status
            headers_map = dict(resp.headers)
            body = resp.body()
            body_snip = ""
            if body:
                try:
                    body_snip = body[:1000].decode("utf-8", errors="ignore")
                except Exception:
                    body_snip = ""
            if status != 200:
                return {"ok": False, "status": status, "headers": headers_map, "body_snip": body_snip}
            with open(out_path, "wb") as f:
                f.write(body)
            return {"ok": True, "status": status, "headers": headers_map, "body_snip": ""}
        except Exception as e:
            return {"ok": False, "error": str(e), "status": None, "headers": {}, "body_snip": ""}

    def close(self) -> None:
        try:
            try:
                self._page.close()
            except Exception:
                pass
            self._context.close()
        finally:
            self._browser.close()
            self._pw.stop()

    @property
    def proxy_server(self) -> Optional[str]:
        return self._proxy_server

    def navigate(self, url: str, referer: Optional[str] = None) -> None:
        self._page.goto(url, wait_until="domcontentloaded", referer=referer, timeout=self._timeout_ms)
