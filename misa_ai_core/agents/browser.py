"""Optional Playwright control for a trusted local Chromium CDP endpoint."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from ..config.settings import get_secret
from .files import _resolve


def _endpoint() -> str:
    value = get_secret("MISA_BROWSER_CDP_URL")
    if not value:
        raise RuntimeError("Set MISA_BROWSER_CDP_URL to enable Playwright browser control.")
    parsed = urlparse(value)
    try:
        loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"} or ipaddress.ip_address(parsed.hostname).is_loopback
    except (ValueError, TypeError):
        loopback = False
    if parsed.scheme not in {"http", "https"} or not loopback or not parsed.port:
        raise ValueError("MISA_BROWSER_CDP_URL must be a loopback HTTP(S) URL with a port.")
    return value.rstrip("/")


def _page(browser, index: int = -1):
    pages = [page for context in browser.contexts for page in context.pages]
    if not pages:
        context = browser.new_context(accept_downloads=True)
        return context.new_page()
    if index < 0:
        return pages[-1]
    if index >= len(pages):
        raise ValueError("Browser tab index is out of range.")
    return pages[index]


def browser_agent(parameters: dict | None = None, **_) -> dict:
    """Run one DOM/accessibility-oriented browser operation and verify its result."""
    p = parameters or {}
    action = str(p.get("action", "")).lower().strip()
    if action == "status":
        return {"ok": True, "configured": bool(get_secret("MISA_BROWSER_CDP_URL"))}
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(_endpoint(), timeout=5000)
        try:
            pages = [page for context in browser.contexts for page in context.pages]
            if action == "tabs":
                return {"ok": True, "tabs": [
                    {"index": index, "title": page.title(), "url": page.url}
                    for index, page in enumerate(pages)
                ]}
            if action == "new_tab":
                context = browser.contexts[0] if browser.contexts else browser.new_context(accept_downloads=True)
                page = context.new_page()
                return {"ok": True, "index": len(pages), "url": page.url}
            page = _page(browser, int(p.get("tab_index", -1)))
            timeout = max(1000, min(int(p.get("timeout_ms", 10000)), 30000))
            page.set_default_timeout(timeout)
            if action == "navigate":
                url = str(p.get("url", "")).strip()
                parsed = urlparse(url)
                if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                    raise ValueError("Browser navigation requires a complete HTTP or HTTPS URL.")
                page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            elif action == "search":
                query = str(p.get("query", "")).strip()
                selector = str(p.get("selector", "input[type=search], input[name=q], input[placeholder*=Search i]")).strip()
                if not query or len(query) > 1000:
                    raise ValueError("Give a search query between 1 and 1000 characters.")
                control = page.locator(selector).first
                control.fill(query)
                control.press("Enter")
                page.wait_for_load_state("domcontentloaded", timeout=timeout)
            elif action == "click":
                selector = str(p.get("selector", "")).strip()
                if not selector:
                    raise ValueError("A Playwright CSS/text selector is required.")
                page.locator(selector).first.click(timeout=timeout)
            elif action == "fill":
                selector, value = str(p.get("selector", "")).strip(), str(p.get("value", ""))
                if not selector:
                    raise ValueError("A Playwright selector is required.")
                page.locator(selector).first.fill(value, timeout=timeout)
            elif action == "extract":
                text = page.locator("body").inner_text(timeout=timeout)
                return {"ok": True, "title": page.title(), "url": page.url, "text": text[:20000]}
            elif action == "upload":
                if not p.get("confirmed"):
                    return {"ok": False, "status": "waiting_approval",
                            "error": "Ask the owner to approve uploading these files."}
                selector = str(p.get("selector", "input[type=file]")).strip()
                paths = [_resolve(item) for item in p.get("paths", [])]
                if not paths or any(not path.is_file() for path in paths):
                    raise ValueError("Choose existing upload files from an approved file root.")
                page.locator(selector).set_input_files([str(path) for path in paths], timeout=timeout)
            elif action == "download":
                selector = str(p.get("selector", "")).strip()
                destination = _resolve(str(p.get("path", "")))
                if not selector:
                    raise ValueError("A download link selector is required.")
                if destination.exists():
                    raise ValueError("That download destination already exists. Choose a new filename to avoid overwriting it.")
                destination.parent.mkdir(parents=True, exist_ok=True)
                with page.expect_download(timeout=timeout) as event:
                    page.locator(selector).first.click(timeout=timeout)
                download = event.value
                download.save_as(str(destination))
                return {"ok": True, "path": str(destination), "suggested_name": download.suggested_filename,
                        "title": page.title(), "url": page.url}
            elif action == "close_tab":
                page.close()
                return {"ok": True, "action": action, "remaining_tabs": max(0, len(pages) - 1)}
            else:
                raise ValueError("Unsupported browser operation.")
            return {"ok": True, "action": action, "title": page.title(), "url": page.url,
                    "text_excerpt": page.locator("body").inner_text(timeout=timeout)[:4000]}
        except PlaywrightTimeout:
            return {"ok": False, "error": "Browser action timed out; its result is unverified."}
