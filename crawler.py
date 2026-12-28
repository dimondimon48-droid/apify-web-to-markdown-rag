"""Pure-stdlib fast Website-to-Markdown & Sitemap RAG Crawler for AI agents, n8n & MCP."""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import html
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any

USER_AGENT = "Mozilla/5.0 (compatible; WebToMarkdownRAG/1.0; +https://apify.com/dmkwon)"

SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "iframe", "form"}
BLOCK_TAGS = {"p", "div", "section", "article", "main", "blockquote", "tr", "br", "hr"}
HEADING_MAP = {"h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "##### ", "h6": "###### "}
JSON_LD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
CANONICAL_RE = re.compile(
    r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
OG_IMAGE_RE = re.compile(
    r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
META_DESC_RE = re.compile(
    r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']*)["\']',
    re.IGNORECASE,
)
META_DESC_ALT_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+name=["\']description["\']',
    re.IGNORECASE,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _normalize_url(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if not s.startswith(("http://", "https://")):
        s = "https://" + s
    return s


def _fetch_text(url: str, timeout: int = 15, max_bytes: int = 1_200_000) -> tuple[int, str, str, int]:
    t0 = time.monotonic()
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "gzip, identity",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read(max_bytes)
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            charset = resp.headers.get_content_charset() or "utf-8"
            body = raw.decode(charset, errors="replace")
            return int(resp.status), resp.geturl(), body, int((time.monotonic() - t0) * 1000)
    except urllib.error.HTTPError as exc:
        return int(exc.code), url, "", int((time.monotonic() - t0) * 1000)
    except Exception:
        return 0, url, "", int((time.monotonic() - t0) * 1000)


class _MarkdownExtractor(HTMLParser):
    """Lightweight HTML-to-Markdown converter stripping boilerplate chrome."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.base_host = urllib.parse.urlparse(base_url).netloc.lower().removeprefix("www.")
        self.skip_depth = 0
        self.in_pre = False
        self.in_code = False
        self.in_li = False
        self.current_href: str | None = None
        self.link_buf: list[str] = []
        self.chunks: list[str] = []
        self.internal_links: set[str] = set()
        self.external_links: set[str] = set()

    def _record_link(self, href: str) -> str:
        clean = (href or "").strip()
        if not clean or clean.startswith(("#", "javascript:", "mailto:", "tel:")):
            return ""
        abs_url = urllib.parse.urljoin(self.base_url, clean)
        parsed = urllib.parse.urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            return ""
        host = parsed.netloc.lower().removeprefix("www.")
        if host == self.base_host:
            self.internal_links.add(abs_url.split("#", 1)[0])
        else:
            self.external_links.add(abs_url.split("#", 1)[0])
        return abs_url

    def _emit(self, text: str) -> None:
        self.chunks.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "a" and self.skip_depth == 0:
            abs_u = self._record_link(attr_map.get("href", ""))
            if abs_u:
                self.current_href = abs_u
                self.link_buf = []
        elif t == "a":
            self._record_link(attr_map.get("href", ""))

        if t in SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if t in HEADING_MAP:
            self._emit(f"\n\n{HEADING_MAP[t]}")
        elif t == "li":
            self.in_li = True
            self._emit("\n- ")
        elif t == "pre":
            self.in_pre = True
            self._emit("\n\n```\n")
        elif t == "code" and not self.in_pre:
            self.in_code = True
            self._emit("`")
        elif t == "hr":
            self._emit("\n\n---\n\n")
        elif t == "br":
            self._emit("\n")
        elif t in ("td", "th"):
            self._emit(" | ")
        elif t in BLOCK_TAGS:
            self._emit("\n\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return

        if t == "a" and self.current_href is not None:
            label = " ".join("".join(self.link_buf).split())
            href = self.current_href
            self.current_href = None
            self.link_buf = []
            if label:
                self._emit(f"[{label}]({href})")
        elif t in HEADING_MAP:
            self._emit("\n\n")
        elif t == "li":
            self.in_li = False
            self._emit("\n")
        elif t == "pre":
            self.in_pre = False
            self._emit("\n```\n\n")
        elif t == "code" and self.in_code:
            self.in_code = False
            self._emit("`")
        elif t == "tr":
            self._emit("\n")
        elif t in BLOCK_TAGS:
            self._emit("\n\n")

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.current_href is not None:
            self.link_buf.append(data)
            return
        if self.in_pre:
            self._emit(data)
        else:
            cleaned = re.sub(r"[ \t\r\f\v]+", " ", data)
            self._emit(cleaned)

    def get_markdown(self) -> str:
        raw = "".join(self.chunks)
        lines = [re.sub(r"[ \t]+$", "", ln) for ln in raw.splitlines()]
        collapsed: list[str] = []
        blank_run = 0
        for ln in lines:
            stripped = ln.strip()
            if not stripped or stripped in ("|", "| |"):
                blank_run += 1
                if blank_run <= 1 and collapsed:
                    collapsed.append("")
                continue
            blank_run = 0
            collapsed.append(ln.lstrip() if not self.in_pre else ln)
        return "\n".join(collapsed).strip()


def _extract_json_ld(body: str) -> list[Any]:
    items: list[Any] = []
    for match in JSON_LD_RE.findall(body):
        raw = match.strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
            items.append(parsed)
        except Exception:
            continue
        if len(items) >= 5:
            break
    return items


def _chunk_text(text: str, chunk_size: int = 1500, overlap: int = 150) -> list[str]:
    if not text:
        return []
    size = max(250, min(8000, int(chunk_size)))
    ov = max(0, min(size // 2, int(overlap)))
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(n, start + size)
        if end < n:
            split_pos = text.rfind("\n\n", start + size // 2, end)
            if split_pos == -1:
                split_pos = text.rfind(" ", start + size // 2, end)
            if split_pos > start:
                end = split_pos
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - ov, start + 1)
    return chunks


def _parse_sitemap_xml(xml_text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemap_urls) from a sitemap XML body."""
    page_urls: list[str] = []
    child_sitemaps: list[str] = []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return page_urls, child_sitemaps

    tag_low = root.tag.lower()
    for elem in root.iter():
        if elem.tag.lower().endswith("loc") and elem.text:
            loc = elem.text.strip()
            if not loc.startswith(("http://", "https://")):
                continue
            if "sitemapindex" in tag_low:
                child_sitemaps.append(loc)
            else:
                page_urls.append(loc)
    return page_urls, child_sitemaps


def discover_sitemap_urls(
    sitemap_url: str,
    max_pages: int = 50,
    include_regex: str = "",
    exclude_regex: str = "",
    max_child_sitemaps: int = 3,
) -> list[str]:
    norm = _normalize_url(sitemap_url)
    if not norm:
        return []
    if not norm.lower().endswith(".xml") and "/sitemap" not in norm.lower():
        norm = norm.rstrip("/") + "/sitemap.xml"

    inc = re.compile(include_regex, re.IGNORECASE) if include_regex.strip() else None
    exc = re.compile(exclude_regex, re.IGNORECASE) if exclude_regex.strip() else None

    status, _, xml_body, _ = _fetch_text(norm, timeout=15)
    if status != 200 or not xml_body:
        return []

    pages, children = _parse_sitemap_xml(xml_body)
    for child_url in children[:max_child_sitemaps]:
        if len(pages) >= max_pages * 3:
            break
        cs, _, cxml, _ = _fetch_text(child_url, timeout=12)
        if cs == 200 and cxml:
            sub_pages, _ = _parse_sitemap_xml(cxml)
            pages.extend(sub_pages)

    out: list[str] = []
    seen: set[str] = set()
    for u in pages:
        if u in seen:
            continue
        if inc and not inc.search(u):
            continue
        if exc and exc.search(u):
            continue
        seen.add(u)
        out.append(u)
        if len(out) >= max_pages:
            break
    return out


def crawl_url(
    raw_url: str,
    include_chunks: bool = True,
    chunk_size: int = 1500,
    chunk_overlap: int = 150,
    max_markdown_chars: int = 50_000,
) -> dict[str, Any]:
    url = _normalize_url(raw_url)
    if not url:
        return {"url": raw_url, "ok": False, "error": "Invalid URL"}

    status, final_url, body, load_ms = _fetch_text(url, timeout=15)
    if status == 0 or (status >= 400 and not body):
        return {
            "url": url,
            "final_url": final_url,
            "ok": False,
            "http_status": status,
            "load_time_ms": load_ms,
            "error": f"Failed to fetch (HTTP {status})",
        }

    title_m = TITLE_RE.search(body)
    title = html.unescape(re.sub(r"\s+", " ", title_m.group(1)).strip()) if title_m else ""
    desc_m = META_DESC_RE.search(body) or META_DESC_ALT_RE.search(body)
    meta_desc = html.unescape(desc_m.group(1).strip()) if desc_m else ""
    canon_m = CANONICAL_RE.search(body)
    canonical = urllib.parse.urljoin(final_url, canon_m.group(1).strip()) if canon_m else ""
    og_m = OG_IMAGE_RE.search(body)
    og_image = urllib.parse.urljoin(final_url, og_m.group(1).strip()) if og_m else ""
    json_ld = _extract_json_ld(body)

    parser = _MarkdownExtractor(final_url)
    parser.feed(body)
    parser.close()
    markdown = parser.get_markdown()
    if max_markdown_chars > 0 and len(markdown) > max_markdown_chars:
        markdown = markdown[:max_markdown_chars].rstrip() + "\n\n...[truncated]"

    words = len(markdown.split()) if markdown else 0
    tokens = int(len(markdown) / 4) if markdown else 0

    record: dict[str, Any] = {
        "url": url,
        "final_url": final_url,
        "ok": True,
        "http_status": status,
        "load_time_ms": load_ms,
        "title": title,
        "meta_description": meta_desc[:400],
        "canonical_url": canonical,
        "og_image": og_image,
        "word_count": words,
        "estimated_tokens": tokens,
        "internal_links_count": len(parser.internal_links),
        "external_links_count": len(parser.external_links),
        "json_ld": json_ld,
        "markdown": markdown,
    }
    if include_chunks:
        chunks = _chunk_text(markdown, chunk_size=chunk_size, overlap=chunk_overlap)
        record["chunk_count"] = len(chunks)
        record["chunks"] = chunks
    return record


def crawl_batch(
    urls: list[str],
    concurrency: int = 6,
    include_chunks: bool = True,
    chunk_size: int = 1500,
    chunk_overlap: int = 150,
    max_markdown_chars: int = 50_000,
) -> list[dict[str, Any]]:
    workers = max(1, min(15, int(concurrency)))
    clean_urls = [_normalize_url(u) for u in urls if str(u).strip()]
    if not clean_urls:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [
            ex.submit(crawl_url, u, include_chunks, chunk_size, chunk_overlap, max_markdown_chars)
            for u in clean_urls
        ]
        return [f.result() for f in futures]


def _cli() -> int:
    ap = argparse.ArgumentParser(description="Live CLI test for Web-to-Markdown RAG Crawler.")
    ap.add_argument("--url", nargs="+", help="Explicit URLs to crawl.")
    ap.add_argument("--sitemap", help="Sitemap URL or root domain to discover URLs.")
    ap.add_argument("--max-pages", type=int, default=3)
    args = ap.parse_args()

    if args.sitemap:
        urls = discover_sitemap_urls(args.sitemap, max_pages=args.max_pages)
        print("DISCOVERED:", len(urls), urls)
    else:
        urls = args.url or ["https://dimondimon48-droid.github.io/", "https://apify.com"]

    results = crawl_batch(urls, concurrency=4, include_chunks=True)
    summary = [
        {
            "url": r.get("url"),
            "ok": r.get("ok"),
            "http_status": r.get("http_status"),
            "title": r.get("title"),
            "word_count": r.get("word_count"),
            "estimated_tokens": r.get("estimated_tokens"),
            "chunk_count": r.get("chunk_count"),
            "json_ld_count": len(r.get("json_ld") or []),
            "load_time_ms": r.get("load_time_ms"),
            "md_preview": (r.get("markdown") or "")[:180].replace("\n", " | "),
        }
        for r in results
    ]
    print(json.dumps({"count": len(results), "results": summary}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
