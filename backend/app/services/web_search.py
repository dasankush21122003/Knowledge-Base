"""Optional public web browsing context through Tavily or Brave Search."""

from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException

from app.core.config import settings

router = APIRouter(prefix="/api/v1/web-search", tags=["web browsing"])
BRAVE_LLM_CONTEXT_URL = "https://api.search.brave.com/res/v1/llm/context"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"


@router.get("/status")
def status():
    return {"configured": bool(settings.tavily_api_key.strip() or settings.brave_search_api_key.strip())}


async def browse_web(query: str) -> list[dict]:
    query = query.strip()[:600]
    if not settings.tavily_api_key.strip() and not settings.brave_search_api_key.strip():
        raise HTTPException(503, "Web browsing is not configured. Add TAVILY_API_KEY or BRAVE_SEARCH_API_KEY to the backend .env.")
    if not query:
        return []
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5)) as client:
            if settings.tavily_api_key.strip():
                response = await client.post(
                    TAVILY_SEARCH_URL,
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {settings.tavily_api_key.strip()}",
                    },
                    json={"query": query, "search_depth": "basic", "max_results": 5, "include_answer": False, "include_raw_content": False},
                )
            else:
                response = await client.get(
                    BRAVE_LLM_CONTEXT_URL,
                    headers={
                        "Accept": "application/json",
                        "X-Subscription-Token": settings.brave_search_api_key.strip(),
                    },
                    params={
                        "q": query,
                        "search_lang": "en",
                        "safesearch": "moderate",
                        "maximum_number_of_urls": 5,
                        "maximum_number_of_tokens": 4096,
                        "maximum_number_of_tokens_per_url": 1200,
                        "context_threshold_mode": "balanced",
                        "enable_source_metadata": "true",
                    },
                )
    except httpx.HTTPError as exc:
        raise HTTPException(502, "The web browsing service could not be reached.") from exc
    if response.status_code in (401, 403):
        provider_key = "TAVILY_API_KEY" if settings.tavily_api_key.strip() else "BRAVE_SEARCH_API_KEY"
        raise HTTPException(503, f"The web browsing API key was rejected. Check {provider_key} in .env.")
    if response.status_code == 429:
        raise HTTPException(503, "The web browsing provider rate limit was reached. Try again later.")
    if response.is_error:
        raise HTTPException(502, f"The web browsing provider returned HTTP {response.status_code}.")
    try:
        payload = response.json()
        if settings.tavily_api_key.strip():
            results = payload.get("results", [])
            metadata = {}
        else:
            grounding = payload.get("grounding", {})
            results = grounding.get("generic", [])
            if not results and grounding.get("poi"):
                results = [grounding["poi"]]
            results.extend(grounding.get("map", []))
            metadata = payload.get("sources", {})
    except (ValueError, AttributeError):
        raise HTTPException(502, "The web browsing provider returned an invalid response.")

    items: list[dict] = []
    seen: set[str] = set()
    for result in results[:5]:
        url = str(result.get("url", "")).strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or url in seen:
            continue
        seen.add(url)
        source_meta = metadata.get(url, {})
        snippets = [str(item).strip() for item in result.get("snippets", []) if str(item).strip()]
        content = str(result.get("content", "")).strip()
        if content:
            snippets.append(content)
        if not snippets and source_meta.get("snippet"):
            snippets = [str(source_meta["snippet"]).strip()]
        items.append(
            {
                "title": str(result.get("title") or source_meta.get("title") or "Web page").strip()[:300],
                "url": url,
                "snippet": "\n\n".join(snippets)[:8000],
                "age": str(source_meta.get("age", [""])[0] if source_meta.get("age") else "").strip()[:100],
            }
        )
    return items
