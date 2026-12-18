"""Controlled web search and webpage retrieval with SSRF and injection defenses.

Uses Python standard-library networking so offline desktop installations stay
lightweight. All retrieved content is fenced as untrusted data and scanned for
prompt-injection patterns while preserving source attribution.
"""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any

from app.ai.ai_security import (
    AISecurityError,
    inspect_for_injection,
    redact_secrets,
    validate_safe_url,
    wrap_untrusted_content,
)
from app.ai.model_config import AISettings, load_ai_settings

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
USER_AGENT = "AdeebManagementSystem-AI/1.0 (+desktop-assistant)"


class WebSearchError(RuntimeError):
    """Raised when online search or webpage fetch fails safely."""


class _TextExtractor(HTMLParser):
    """Minimal HTML-to-plain-text extractor skipping script/style tags."""

    def __init__(self):
        super().__init__()
        self._skip = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag_l = tag.lower()
        if tag_l in {"script", "style", "noscript", "svg"}:
            self._skip += 1
        elif tag_l == "title":
            self._in_title = True
        elif tag_l in {"p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr"}:
            self.text_parts.append("\n")

    def handle_endtag(self, tag):
        tag_l = tag.lower()
        if tag_l in {"script", "style", "noscript", "svg"} and self._skip > 0:
            self._skip -= 1
        elif tag_l == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
        self.text_parts.append(data)


class _DuckDuckGoParser(HTMLParser):
    """Extract titles, URLs and snippets from DuckDuckGo's lite HTML endpoint."""

    def __init__(self):
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_link = False
        self._in_snippet = False
        self._current_url = ""
        self._current_title: list[str] = []
        self._current_snippet: list[str] = []

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        cls = attr_map.get("class", "")
        if tag == "a" and "result__a" in cls:
            href = attr_map.get("href", "")
            self._current_url = _unwrap_ddg_url(href)
            self._current_title = []
            self._in_link = True
        elif tag in {"a", "div", "span"} and "result__snippet" in cls:
            self._current_snippet = []
            self._in_snippet = True

    def handle_endtag(self, tag):
        if self._in_link and tag == "a":
            self._in_link = False
            title = " ".join("".join(self._current_title).split())
            if self._current_url and title:
                self.results.append({"title": title, "url": self._current_url, "snippet": ""})
        elif self._in_snippet and tag in {"a", "div", "span"}:
            self._in_snippet = False
            snippet = " ".join("".join(self._current_snippet).split())
            if self.results and snippet:
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data):
        if self._in_link:
            self._current_title.append(data)
        elif self._in_snippet:
            self._current_snippet.append(data)


def _unwrap_ddg_url(href: str) -> str:
    parsed = urllib.parse.urlparse(href)
    if "uddg=" in parsed.query:
        params = urllib.parse.parse_qs(parsed.query)
        target = params.get("uddg", [""])[0]
        if target:
            return target
    if href.startswith("//"):
        return "https:" + href
    return href


def _assert_public_host(url: str) -> None:
    """Block SSRF attempts targeting loopback, private, link-local, or metadata IPs."""
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname
    if not host:
        raise AISecurityError("URL host is missing.")
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            raise AISecurityError("Access to private or local network addresses is blocked.")
        return
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        # Offline/DNS error will be handled cleanly by the HTTP fetch layer.
        return
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
            if not addr.is_global:
                raise AISecurityError("Resolved host points to a private or local network address.")
        except ValueError:
            continue


def _http_get(url: str, *, timeout: float, allow_loopback: bool = False) -> tuple[str, str]:
    safe_url = validate_safe_url(url, allow_loopback=allow_loopback)
    if not allow_loopback:
        _assert_public_host(safe_url)
    req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        validate_safe_url(final_url, allow_loopback=allow_loopback)
        if not allow_loopback:
            _assert_public_host(final_url)
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raw = raw[:MAX_RESPONSE_BYTES]
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace"), final_url


def check_internet_status(timeout: float = 2.0) -> bool:
    """Best-effort lightweight connectivity check (returns False offline)."""
    try:
        with urllib.request.urlopen(
            urllib.request.Request("https://duckduckgo.com/", method="HEAD", headers={"User-Agent": USER_AGENT}),
            timeout=timeout,
        ):
            return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def search_web(query: str, *, max_results: int | None = None,
               settings: AISettings | None = None) -> dict[str, Any]:
    """Search the web and return attributed, untrusted-fenced results."""
    cfg = settings or load_ai_settings()
    if not cfg.web_search_enabled:
        return {
            "ok": False,
            "query": query,
            "results": [],
            "fenced_context": "",
            "injection_warnings": [],
            "error": "Web search is disabled in AI Settings.",
        }
    clean_query = (query or "").strip()
    if not clean_query:
        raise WebSearchError("Search query cannot be empty.")
    limit = max(1, min(int(max_results or cfg.web_max_results), 10))
    timeout = cfg.web_timeout_seconds

    try:
        if cfg.web_search_provider == "custom_json" and cfg.web_search_endpoint:
            target = f"{cfg.web_search_endpoint}?q={urllib.parse.quote_plus(clean_query)}"
            body, _ = _http_get(target, timeout=timeout, allow_loopback=False)
            payload = json.loads(body)
            if isinstance(payload, list):
                raw_items = payload
            elif isinstance(payload, dict):
                raw_items = payload.get("results") or payload.get("items") or []
            else:
                raw_items = []
            results = []
            if not isinstance(raw_items, list):
                raw_items = []
            for item in raw_items[:limit]:
                if isinstance(item, dict) and item.get("url"):
                    url = validate_safe_url(str(item["url"]), allow_loopback=False)
                    results.append({
                        "title": str(item.get("title", url))[:200],
                        "url": url,
                        "snippet": str(item.get("snippet", item.get("content", "")))[:600],
                    })
        else:
            target = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(clean_query)}"
            body, _ = _http_get(target, timeout=timeout, allow_loopback=False)
            parser = _DuckDuckGoParser()
            parser.feed(body)
            results = []
            for item in parser.results:
                try:
                    safe_url = validate_safe_url(item["url"], allow_loopback=False)
                except AISecurityError:
                    continue
                results.append({
                    "title": html.unescape(item["title"])[:200],
                    "url": safe_url,
                    "snippet": html.unescape(item.get("snippet", ""))[:600],
                })
                if len(results) >= limit:
                    break
    except (AISecurityError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "ok": False,
            "query": clean_query,
            "results": [],
            "fenced_context": "",
            "injection_warnings": [],
            "error": f"Web search unavailable: {redact_secrets(str(exc))}",
        }

    warnings: list[str] = []
    text_lines = []
    for idx, item in enumerate(results, 1):
        snippet = item["snippet"]
        hits = inspect_for_injection(f"{item['title']}\n{snippet}")
        if hits:
            warnings.extend(hits)
            item["injection_warning"] = True
        text_lines.append(f"{idx}. {item['title']}\n   URL: {item['url']}\n   {snippet}")
    fenced = wrap_untrusted_content("web_search:" + clean_query[:40], "\n".join(text_lines)) if text_lines else ""
    return {
        "ok": True,
        "query": clean_query,
        "results": results,
        "fenced_context": fenced,
        "injection_warnings": sorted(set(warnings)),
        "error": None if results else "No search results found.",
    }


def fetch_webpage(url: str, *, max_chars: int = 8000, settings: AISettings | None = None) -> dict[str, Any]:
    """Retrieve a public webpage as clean plain text wrapped as untrusted data."""
    cfg = settings or load_ai_settings()
    if not cfg.web_search_enabled:
        return {
            "ok": False,
            "url": url,
            "title": "",
            "text": "",
            "fenced_content": "",
            "injection_warnings": [],
            "error": "Web retrieval is disabled in AI Settings.",
        }
    try:
        raw_html, final_url = _http_get(url, timeout=cfg.web_timeout_seconds, allow_loopback=False)
    except (AISecurityError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "ok": False,
            "url": url,
            "title": "",
            "text": "",
            "fenced_content": "",
            "injection_warnings": [],
            "error": f"Webpage retrieval failed: {redact_secrets(str(exc))}",
        }
    parser = _TextExtractor()
    parser.feed(raw_html)
    title = " ".join("".join(parser.title_parts).split())[:200]
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(parser.text_parts))
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n...[truncated]"
    warnings = inspect_for_injection(f"{title}\n{cleaned}")
    fenced = wrap_untrusted_content(final_url, cleaned, max_chars=max_chars)
    return {
        "ok": True,
        "url": final_url,
        "title": title,
        "text": cleaned,
        "fenced_content": fenced,
        "injection_warnings": warnings,
        "error": None,
    }
