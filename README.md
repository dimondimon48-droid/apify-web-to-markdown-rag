# Fast Website-to-Markdown & Sitemap RAG Crawler (MCP / n8n)

Zero-browser, ultra-fast Python crawler that converts websites and XML sitemaps into **clean LLM-ready Markdown**, **RAG text chunks**, **JSON-LD structured data**, and **token estimates** — built for **AI agents (MCP), n8n, LangChain, LlamaIndex, Clay, and knowledge-base pipelines**.

## Why Use This Instead of Heavy Headless Browsers?
- **10x–30x lower latency & RAM:** runs cleanly in `128–256 MB` with pure HTTP + HTML parsing.
- **Boilerplate stripped automatically:** removes `<script>`, `<style>`, `<nav>`, `<header>`, `<footer>`, `<aside>`, and `<svg>` noise.
- **RAG-ready output:** includes `markdown`, `chunks` (configurable size & overlap), `word_count`, `estimated_tokens`, `canonical_url`, `og_image`, `json_ld`, and internal/external link counts.
- **Sitemap discovery mode:** parses `<sitemapindex>` and `<urlset>` XML with optional `includeRegex` / `excludeRegex` filtering.

## Input Modes
1. **`urls`** — pass an explicit list of URLs (`startUrls`, up to 200 per run).
2. **`sitemap`** — pass a root domain or `sitemap.xml` URL (`sitemapUrl`) to discover and convert pages automatically.

## Example Input
```json
{
  "mode": "urls",
  "startUrls": ["https://apify.com", "https://docs.python.org/3/"],
  "includeChunks": true,
  "chunkSizeChars": 1500,
  "chunkOverlapChars": 150
}
```

## Example Output Fields
- `url`, `final_url`, `http_status`, `load_time_ms`
- `title`, `meta_description`, `canonical_url`, `og_image`
- `word_count`, `estimated_tokens`, `internal_links_count`, `external_links_count`
- `json_ld` (up to 5 parsed JSON-LD blocks)
- `markdown` (clean Markdown content)
- `chunks` (optional overlapping chunks for vector DB ingestion)

## Pricing (Pay Per Event)
- `actor-start`: `$0.001` per run (`$1.00 / 1,000` runs)
- `page-crawled`: `$0.0015` per successfully crawled Markdown page (`$1.50 / 1,000` pages)
