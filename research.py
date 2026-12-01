"""Topic research helper for StudyPilot (web sources and video links)."""
import html
import re
from typing import Dict, List
from urllib.parse import quote_plus, unquote
import urllib.request


def _fetch_text(url: str, timeout: float = 6.0) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(encoding, errors="replace")


def _clean_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_ddg_url(href: str) -> str:
    if not href:
        return ""
    m = re.search(r"[?&]uddg=([^&]+)", href)
    if m:
        return unquote(m.group(1))
    return href


def _search_ddg(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    page = _fetch_text(url, timeout=6.0)
    results: List[Dict[str, str]] = []

    title_matches = list(
        re.finditer(
            r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            page,
            flags=re.IGNORECASE | re.DOTALL,
        )
    )
    snippet_matches = list(
        re.finditer(
            r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|<div[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>',
            page,
            flags=re.IGNORECASE | re.DOTALL,
        )
    )

    for idx, tm in enumerate(title_matches[:max_results]):
        raw_href = tm.group(1)
        clean_url = _extract_ddg_url(raw_href)
        title = _clean_html(tm.group(2))
        snippet = ""
        if idx < len(snippet_matches):
            snip_raw = snippet_matches[idx].group(1) or snippet_matches[idx].group(2) or ""
            snippet = _clean_html(snip_raw)
        if clean_url.startswith("http") and title:
            results.append(
                {
                    "title": title,
                    "url": clean_url,
                    "snippet": snippet,
                    "source": "Web",
                }
            )
    return results


def gather_topic_research(topic: str, subject: str = "") -> Dict:
    """Gather supplementary web sources and YouTube video links for a study topic."""
    clean_topic = (topic or "").strip()
    clean_subject = (subject or "").strip()
    if not clean_topic:
        return {"sources": [], "videos": [], "research_status": "unavailable"}

    query_prefix = f"{clean_topic} {clean_subject}".strip()
    sources: List[Dict[str, str]] = []
    videos: List[Dict[str, str]] = []

    try:
        web_hits = _search_ddg(f"{query_prefix} explanation examples", max_results=4)
        for hit in web_hits:
            if "youtube.com/watch" in hit["url"] or "youtu.be/" in hit["url"]:
                videos.append(
                    {
                        "title": hit["title"],
                        "url": hit["url"],
                        "description": hit["snippet"],
                        "channel": "YouTube",
                        "source": "YouTube",
                    }
                )
            else:
                sources.append(hit)
    except Exception:
        sources = []

    try:
        yt_hits = _search_ddg(f"site:youtube.com/watch {query_prefix} tutorial explanation", max_results=4)
        for hit in yt_hits:
            yt_match = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{6,})", hit["url"])
            vid_id = yt_match.group(1) if yt_match else ""
            if not any(v.get("url") == hit["url"] for v in videos):
                videos.append(
                    {
                        "title": hit["title"],
                        "url": hit["url"],
                        "video_id": vid_id,
                        "description": hit["snippet"],
                        "channel": "YouTube",
                        "source": "YouTube",
                    }
                )
    except Exception:
        pass

    status = "ok" if (sources or videos) else "unavailable"
    return {
        "sources": sources[:4],
        "videos": videos[:3],
        "research_status": status,
    }


def research_context(sources: List[Dict], limit: int = 6000) -> str:
    """Format retrieved source items into a bounded text block for prompts."""
    if not sources:
        return ""
    blocks = []
    total = 0
    for item in sources:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or item.get("content") or "").strip()
        url = str(item.get("url") or item.get("link") or "").strip()
        piece = f"Source: {title}\nURL: {url}\nSummary: {snippet}".strip()
        if not piece:
            continue
        if total + len(piece) > limit:
            break
        blocks.append(piece)
        total += len(piece) + 2
    return "\n\n".join(blocks)
