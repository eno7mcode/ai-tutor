"""StudyPilot research engine.

Gathers material for a lesson from three places, in parallel:
  1. Wikipedia (reliable background, history, definitions)
  2. The web (DuckDuckGo search via `ddgs`, then the text of each page is extracted)
  3. YouTube (video search via `ddgs`, with a direct YouTube fallback; transcripts when available)

Everything is best-effort: if one source fails the others still return, and nothing here
ever raises to the caller. Results are cached in memory for an hour so the facts call and
the lesson call for the same topic do not search twice.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

log = logging.getLogger("studypilot.research")

# Use the operating system's certificate store (Windows/macOS/Linux) for HTTPS. On machines where antivirus,
# a company proxy or the cloud provider inspects secure traffic, Python's own list does not trust that
# certificate and pages fail with CERTIFICATE_VERIFY_FAILED; the system store does trust it.
try:
    import truststore  # pip install truststore

    truststore.inject_into_ssl()
except Exception:  # optional: without it, the default Python certificates are used
    pass

try:
    from ddgs import DDGS  # pip install ddgs
except Exception:  # pragma: no cover - older package name
    try:
        from duckduckgo_search import DDGS
    except Exception:
        DDGS = None

try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None

try:
    from youtube_transcript_api import YouTubeTranscriptApi  # optional
except Exception:
    YouTubeTranscriptApi = None

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36 StudyPilot/2.0 (educational research)"
)
HTTP_TIMEOUT = 8

# Sites that rarely help a student or block scraping.
SKIP_DOMAINS = (
    "pinterest.", "facebook.", "instagram.", "tiktok.", "twitter.", "x.com", "reddit.",
    "quora.", "amazon.", "ebay.", "linkedin.", "youtube.", "youtu.be", "scribd.", "coursehero.",
    "chegg.", "brainly.", "studocu.",
)
# Sites that are usually good for learning; they get ranked first.
PREFERRED_DOMAINS = (
    "wikipedia.org", "khanacademy.org", "libretexts.org", "britannica.com", "mathworld.wolfram.com",
    "openstax.org", "mit.edu", ".edu", ".ac.", "geeksforgeeks.org", "byjus.com", "mathsisfun.com",
    "physicsclassroom.com", "brilliant.org", "nature.com", "ncbi.nlm.nih.gov", "w3schools.com",
    "tutorialspoint.com", "investopedia.com", "bbc.co.uk",
)

_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 60 * 60


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


# Wikimedia asks automated clients to identify themselves; a browser-like agent can be refused.
WIKI_USER_AGENT = "StudyPilotTutor/2.0 (educational study app; https://github.com/studypilot) python-urllib"


def _http_get(url: str, timeout: int = HTTP_TIMEOUT, max_bytes: int = 1_500_000) -> str:
    agent = WIKI_USER_AGENT if "wikipedia.org" in url else USER_AGENT
    req = urllib.request.Request(url, headers={"User-Agent": agent, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype and "json" not in ctype and "text" not in ctype:
            return ""
        raw = resp.read(max_bytes)
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def _clean_text(text: str) -> str:
    text = re.sub(r"\[\d+\]", "", text or "")  # strip Wikipedia-style footnote markers
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _rank(url: str) -> int:
    d = _domain(url)
    for i, pref in enumerate(PREFERRED_DOMAINS):
        if pref in d:
            return i
    return len(PREFERRED_DOMAINS) + 1


# ---------------------------------------------------------------------------
# Wikipedia
# ---------------------------------------------------------------------------
def wikipedia_article(topic: str, max_chars: int = 6000, subject: str = "") -> dict | None:
    """Best-matching Wikipedia article as plain text (intro + early sections).

    The subject is added to the search ("Bisection mathematics") so a short or ambiguous topic does not
    land on an unrelated article (e.g. 'Bise', a Swiss wind)."""
    try:
        def search_for(query):
            data = json.loads(
                _http_get(
                    "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json"
                    f"&srlimit=1&srsearch={urllib.parse.quote(query)}"
                )
            )
            return data.get("query", {}).get("search", [])

        subj = (subject or "").strip()
        hits = search_for(f"{topic} {subj}") if subj and subj.lower() != "general" else []
        if not hits:
            hits = search_for(topic)
        if not hits:
            return None
        title = hits[0]["title"]
        t = urllib.parse.quote(title)
        data = json.loads(
            _http_get(
                "https://en.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1"
                f"&format=json&redirects=1&titles={t}"
            )
        )
        pages = data.get("query", {}).get("pages", {})
        page = next(iter(pages.values()), {})
        text = page.get("extract") or ""
        # Drop reference-type sections at the end.
        text = re.split(r"\n==\s*(See also|References|Notes|Further reading|External links)\s*==", text)[0]
        text = re.sub(r"\n=+\s*([^=]+?)\s*=+", r"\n\1:", text)
        text = _clean_text(text)
        if len(text) < 200:
            return None
        url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        intro = text.split("\n")[0]
        return {
            "title": f"{title} — Wikipedia",
            "url": url,
            "source": "Wikipedia",
            "snippet": intro[:300] + ("…" if len(intro) > 300 else ""),
            "content": text[:max_chars],
            "kind": "encyclopedia",
        }
    except Exception as exc:
        log.warning("Wikipedia lookup failed for %r: %s", topic, exc)
        return None


# ---------------------------------------------------------------------------
# Web pages
# ---------------------------------------------------------------------------
def web_search(query: str, max_results: int = 8) -> list[dict]:
    if DDGS is None:
        log.warning("ddgs is not installed; web search disabled (pip install ddgs)")
        return []
    try:
        with DDGS() as ddgs:
            rows = list(ddgs.text(query, max_results=max_results) or [])
    except Exception as exc:
        log.warning("Web search failed for %r: %s", query, exc)
        return []
    out = []
    for r in rows:
        url = r.get("href") or r.get("url") or ""
        if not url.startswith("http") or any(s in _domain(url) for s in SKIP_DOMAINS):
            continue
        if url.lower().endswith(".pdf"):
            continue
        out.append({"title": (r.get("title") or "").strip(), "url": url, "snippet": (r.get("body") or "").strip()})
    out.sort(key=lambda r: _rank(r["url"]))
    return out


def extract_page_text(url: str, max_chars: int = 3500) -> str:
    """Readable main text of a web page (paragraphs, list items, headings)."""
    if BeautifulSoup is None:
        return ""
    try:
        html = _http_get(url)
        if not html:
            return ""
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "iframe", "svg"]):
            tag.decompose()
        root = soup.find("article") or soup.find("main") or soup.body or soup
        pieces = []
        for el in root.find_all(["h2", "h3", "p", "li"]):
            txt = el.get_text(" ", strip=True)
            if len(txt) < 40 and el.name in ("p", "li"):
                continue
            if el.name in ("h2", "h3"):
                txt = f"\n{txt}:"
            pieces.append(txt)
            if sum(len(p) for p in pieces) > max_chars * 1.3:
                break
        return _clean_text("\n".join(pieces))[:max_chars]
    except Exception as exc:
        log.info("Could not read %s: %s", url, exc)
        return ""


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------
_YT_ID = re.compile(r"(?:v=|youtu\.be/|/embed/|/shorts/)([A-Za-z0-9_-]{11})")


def _video_id(url: str) -> str:
    m = _YT_ID.search(url or "")
    return m.group(1) if m else ""


def _videos_via_ddgs(query: str, max_results: int) -> list[dict]:
    if DDGS is None:
        return []
    try:
        with DDGS() as ddgs:
            rows = list(ddgs.videos(query, max_results=max_results * 2) or [])
    except Exception as exc:
        log.warning("Video search failed for %r: %s", query, exc)
        return []
    out = []
    for r in rows:
        url = r.get("content") or r.get("url") or ""
        vid = _video_id(url)
        if not vid:
            continue
        images = r.get("images") or {}
        out.append(
            {
                "title": (r.get("title") or "").strip(),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "video_id": vid,
                "channel": (r.get("uploader") or r.get("publisher") or "YouTube").strip(),
                "description": (r.get("description") or "").strip()[:400],
                "duration": r.get("duration") or "",
                "thumbnail": images.get("medium") or images.get("large") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            }
        )
    return out


def _videos_via_youtube_page(query: str, max_results: int) -> list[dict]:
    """Fallback: read YouTube's own search page (no API key needed)."""
    try:
        html = _http_get("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))
        m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
        if not m:
            return []
        data = json.loads(m.group(1))
        out = []

        def walk(node):
            if len(out) >= max_results:
                return
            if isinstance(node, dict):
                vr = node.get("videoRenderer")
                if isinstance(vr, dict) and vr.get("videoId"):
                    title = "".join(r.get("text", "") for r in vr.get("title", {}).get("runs", []))
                    channel = "".join(r.get("text", "") for r in vr.get("ownerText", {}).get("runs", []))
                    desc = "".join(
                        r.get("text", "")
                        for s in vr.get("detailedMetadataSnippets", [])
                        for r in s.get("snippetText", {}).get("runs", [])
                    )
                    vid = vr["videoId"]
                    out.append(
                        {
                            "title": title,
                            "url": f"https://www.youtube.com/watch?v={vid}",
                            "video_id": vid,
                            "channel": channel or "YouTube",
                            "description": desc[:400],
                            "duration": vr.get("lengthText", {}).get("simpleText", ""),
                            "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        }
                    )
                    return
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(data)
        return out
    except Exception as exc:
        log.warning("YouTube page fallback failed for %r: %s", query, exc)
        return []


def video_transcript(video_id: str, max_chars: int = 2500) -> str:
    """Transcript text if the optional youtube-transcript-api package is installed and YouTube allows it."""
    if YouTubeTranscriptApi is None or not video_id:
        return ""
    try:
        try:  # youtube-transcript-api >= 1.0
            fetched = YouTubeTranscriptApi().fetch(video_id, languages=["en", "en-US", "en-GB"])
            text = " ".join(getattr(s, "text", "") for s in fetched)
        except AttributeError:  # older versions
            rows = YouTubeTranscriptApi.get_transcript(video_id, languages=["en"])
            text = " ".join(r.get("text", "") for r in rows)
        text = re.sub(r"\[(music|applause|laughter)\]", " ", text, flags=re.I)
        return _clean_text(text)[:max_chars]
    except Exception as exc:
        # YouTube blocks most cloud servers, so this is normal; keep the log to one short line.
        log.info("No transcript for %s (%s)", video_id, str(exc).strip().splitlines()[0][:90] if str(exc).strip() else type(exc).__name__)
        return ""


def find_videos(topic: str, subject: str = "", max_results: int = 4) -> list[dict]:
    query = f"{topic} {subject if subject and subject != 'General' else ''} explained tutorial".strip()
    videos = _videos_via_ddgs(query, max_results) or _videos_via_youtube_page(query, max_results)
    seen, unique = set(), []
    for v in videos:
        if v["video_id"] not in seen:
            seen.add(v["video_id"])
            unique.append(v)
    unique = unique[:max_results]
    # Transcripts let the lesson summarise what each video actually teaches.
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(video_transcript, v["video_id"]): v for v in unique}
        for fut in as_completed(futures):
            try:
                futures[fut]["transcript"] = fut.result() or ""
            except Exception:
                futures[fut]["transcript"] = ""
    return unique


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def gather_topic_research(topic: str, subject: str = "", max_web: int = 5, max_videos: int = 4) -> dict:
    """Returns {"sources": [...], "videos": [...], "research_status": "ok|partial|unavailable"}.

    Each source: title, url, source (site name), snippet, content (extracted text), kind.
    Each video: title, url, video_id, channel, description, duration, thumbnail, transcript.
    """
    key = (topic.strip().lower(), (subject or "").strip().lower())
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]

    subj = subject if subject and subject != "General" else ""
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_wiki = pool.submit(wikipedia_article, topic, 6000, subject)
        f_web = pool.submit(web_search, f"{topic} {subj} explained".strip(), 10)
        f_vid = pool.submit(find_videos, topic, subject, max_videos)
        wiki = f_wiki.result()
        web_hits = f_web.result()
        videos = f_vid.result()

    # Read the pages themselves, not just the search snippets.
    web_hits = [h for h in web_hits if "wikipedia.org" not in _domain(h["url"])][: max_web + 3]
    web_sources = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(extract_page_text, h["url"]): h for h in web_hits}
        for fut in as_completed(futures):
            h = futures[fut]
            try:
                content = fut.result()
            except Exception:
                content = ""
            if len(content) < 300:
                content = h["snippet"]  # page blocked us; keep the search snippet
            if len(content) < 80:
                continue
            web_sources.append(
                {
                    "title": h["title"] or _domain(h["url"]),
                    "url": h["url"],
                    "source": _domain(h["url"]),
                    "snippet": h["snippet"][:300],
                    "content": content,
                    "kind": "web",
                }
            )
    web_sources.sort(key=lambda s: (_rank(s["url"]), -len(s["content"])))
    sources = ([wiki] if wiki else []) + web_sources[:max_web]

    status = "ok" if (sources and videos) else ("partial" if (sources or videos) else "unavailable")
    result = {"sources": sources, "videos": videos, "research_status": status}
    log.info("Research for %r: %d sources, %d videos (%s)", topic, len(sources), len(videos), status)
    if status != "unavailable":
        with _CACHE_LOCK:
            _CACHE[key] = (now, result)
    return result


def research_context(sources: list, limit: int = 6000, videos: list | None = None) -> str:
    """Numbered digest of the research for the LLM: [1], [2] ... for pages and [V1] ... for videos."""
    parts, used = [], 0
    n_src = max(1, len(sources or []))
    per_source = max(500, int(limit * 0.75 / n_src))
    for i, s in enumerate(sources or [], 1):
        body = (s.get("content") or s.get("snippet") or "")[: per_source * (2 if s.get("kind") == "encyclopedia" else 1)]
        block = f"[{i}] {s.get('title', '')} ({s.get('source', '')})\n{body}"
        if used + len(block) > limit:
            block = block[: max(0, limit - used)]
        if block:
            parts.append(block)
            used += len(block)
        if used >= limit:
            break
    for j, v in enumerate(videos or [], 1):
        body = v.get("transcript") or v.get("description") or ""
        block = f"[V{j}] VIDEO: {v.get('title', '')} — {v.get('channel', '')}\n{body[:700]}"
        parts.append(block)
    return "\n\n".join(parts)


def public_sources(sources: list) -> list:
    """Sources without the bulky extracted text, for sending to the browser."""
    return [{k: v for k, v in s.items() if k != "content"} for s in sources or []]


def public_videos(videos: list) -> list:
    return [{k: v for k, v in vd.items() if k != "transcript"} | {"has_transcript": bool(vd.get("transcript"))} for vd in videos or []]