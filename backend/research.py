from typing import Any, Dict, List
import urllib.parse

try:
    from ai import ask_llm
except Exception:
    ask_llm = None

try:
    from ddgs import DDGS  # type: ignore
except Exception:
    DDGS = None

try:
    import wikipediaapi  # type: ignore
except Exception:
    wikipediaapi = None


def _wiki_lookup(topic: str) -> List[Dict[str, str]]:
    if not wikipediaapi or not topic:
        return []
    try:
        wiki = wikipediaapi.Wikipedia(
            language="en",
            user_agent="StudyPilotAI/2.0 (educational tutor)",
        )
        page = wiki.page(topic)
        if page and page.exists():
            summary = (page.summary or "").strip()
            sentences = ". ".join(summary.split(". ")[:4]).strip()
            if sentences and not sentences.endswith("."):
                sentences += "."
            return [
                {
                    "title": page.title,
                    "snippet": sentences[:420],
                    "url": page.fullurl,
                    "source": "Wikipedia",
                }
            ]
    except Exception:
        return []
    return []


def _ddgs_search(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    if not DDGS or not query:
        return []
    out: List[Dict[str, str]] = []
    try:
        with DDGS() as ddgs:
            for item in ddgs.text(query, max_results=max_results):
                if not isinstance(item, dict):
                    continue
                title = (item.get("title") or "").strip()
                body = (item.get("body") or "").strip()
                href = (item.get("href") or "").strip()
                if title and href:
                    out.append(
                        {
                            "title": title,
                            "snippet": body[:360],
                            "url": href,
                            "source": "DuckDuckGo Web",
                        }
                    )
    except Exception:
        return []
    return out


def gather_topic_research(topic: str, subject: str = "General") -> Dict[str, Any]:
    clean_topic = (topic or "").strip()
    sources: List[Dict[str, str]] = []
    sources.extend(_wiki_lookup(clean_topic))
    sources.extend(_ddgs_search(f"{clean_topic} {subject} explanation examples", max_results=5))

    seen_urls = set()
    unique_sources: List[Dict[str, str]] = []
    for s in sources:
        url = s.get("url", "")
        if url and url not in seen_urls:
            seen_urls.add(url)
            unique_sources.append(s)

    insight_summary = ""
    if unique_sources and callable(ask_llm):
        joined = "\n".join(
            f"- [{s.get('source', 'Source')}] {s.get('title', '')}: {s.get('snippet', '')}"
            for s in unique_sources[:6]
        )
        try:
            insight_summary = ask_llm(
                system_prompt=(
                    "Summarize key concepts, historical origin, and common pitfalls strictly grounded "
                    "in the provided search snippets. Do not invent citations."
                ),
                user_prompt=f"Topic: {clean_topic}\nSubject: {subject}\nSources:\n{joined}",
                max_tokens=280,
                temperature=0.25,
            ).strip()
        except Exception:
            insight_summary = unique_sources[0].get("snippet", "")
    elif unique_sources:
        insight_summary = unique_sources[0].get("snippet", "")

    encoded_q = urllib.parse.quote(f"{clean_topic} {subject} lecture")
    search_links = [
        {
            "title": f"Video Search Results: {clean_topic}",
            "channel": "YouTube Search (Query Link)",
            "description": f"Search YouTube for lectures on {clean_topic}.",
            "url": f"https://www.youtube.com/results?search_query={encoded_q}",
            "is_search_link": True,
        }
    ]

    return {
        "sources": unique_sources[:6],
        "videos": search_links,
        "web_insight": insight_summary,
    }


def generate_dynamic_backstory_fact(
    topic: str, subject: str = "General", level: str = "University / College"
) -> str:
    clean_topic = (topic or "").strip()
    if not clean_topic:
        return ""
    research = gather_topic_research(clean_topic, subject)
    context = research.get("web_insight") or "\n".join(
        s.get("snippet", "") for s in research.get("sources", [])[:3]
    )
    if callable(ask_llm):
        try:
            fact = ask_llm(
                system_prompt=(
                    "You are a concise science & history storyteller hooking a student BEFORE a lesson begins. "
                    "Write 2 to 3 crisp sentences covering: (1) who created or formalized the idea and roughly when, "
                    "(2) what problem sparked it, and (3) one intriguing twist. Do NOT give formulas or steps."
                ),
                user_prompt=f"Topic: {clean_topic}\nSubject: {subject}\nLevel: {level}\nContext:\n{context}",
                max_tokens=200,
                temperature=0.4,
            ).strip()
            if fact:
                return fact
        except Exception:
            pass

    if context:
        return context[:320]
    return f"{clean_topic} grew out of real-world problems in {subject} where step-by-step reasoning helps find reliable solutions."