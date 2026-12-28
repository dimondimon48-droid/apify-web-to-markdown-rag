"""Apify Store Actor entrypoint for Fast Website-to-Markdown & Sitemap RAG Crawler (PPE)."""
from __future__ import annotations

import asyncio

from apify import Actor

from crawler import crawl_batch, discover_sitemap_urls


async def _safe_charge(event_name: str, count: int = 1) -> None:
    if count <= 0:
        return
    try:
        await Actor.charge(event_name=event_name, count=count)
    except Exception as exc:  # pragma: no cover - local env compatibility
        Actor.log.debug(f"Skipping charge({event_name}, {count}): {exc}")


async def main() -> None:
    async with Actor:
        inp = await Actor.get_input() or {}
        mode = str(inp.get("mode", "urls")).strip().lower()
        max_pages = max(1, min(200, int(inp.get("maxPages", 25))))
        concurrency = max(1, min(15, int(inp.get("concurrency", 6))))
        include_chunks = bool(inp.get("includeChunks", True))
        chunk_size = max(250, min(8000, int(inp.get("chunkSizeChars", 1500))))
        chunk_overlap = max(0, min(chunk_size // 2, int(inp.get("chunkOverlapChars", 150))))
        max_md_chars = max(1000, min(200_000, int(inp.get("maxMarkdownChars", 50_000))))

        await _safe_charge("actor-start", 1)

        if mode == "sitemap":
            sitemap_url = str(inp.get("sitemapUrl", "")).strip()
            if not sitemap_url:
                raise ValueError("sitemapUrl is required when mode is 'sitemap'.")
            include_regex = str(inp.get("includeRegex", "")).strip()
            exclude_regex = str(inp.get("excludeRegex", "")).strip()
            Actor.log.info(f"Discovering up to {max_pages} URL(s) from sitemap: {sitemap_url}")
            urls = discover_sitemap_urls(
                sitemap_url=sitemap_url,
                max_pages=max_pages,
                include_regex=include_regex,
                exclude_regex=exclude_regex,
            )
        else:
            raw_urls = inp.get("startUrls") or ["https://apify.com"]
            urls = []
            for item in raw_urls[:max_pages]:
                if isinstance(item, dict) and item.get("url"):
                    urls.append(str(item["url"]))
                elif isinstance(item, str) and item.strip():
                    urls.append(item.strip())

        Actor.log.info(f"Crawling {len(urls)} URL(s) to clean Markdown (chunks={include_chunks}, workers={concurrency})...")
        results = crawl_batch(
            urls=urls,
            concurrency=concurrency,
            include_chunks=include_chunks,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            max_markdown_chars=max_md_chars,
        )

        ok_count = sum(1 for r in results if r.get("ok"))
        if results:
            await Actor.push_data(results)
        if ok_count > 0:
            await _safe_charge("page-crawled", ok_count)

        Actor.log.info(f"Completed: {ok_count}/{len(results)} page(s) converted to Markdown.")


if __name__ == "__main__":
    asyncio.run(main())
