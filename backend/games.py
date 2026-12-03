"""Educational game content for ANY topic.

One AI call (free Groq by default) writes the content for five reusable games; the game screens
themselves live in the frontend (Games.jsx). Results are validated, so a broken AI answer can never
break a game, and saved in the lesson library so the next student gets the same games instantly.

    order   -> "Put it in order": steps of a process/method in the correct order
    pairs   -> "Memory match": term <-> meaning pairs
    truefalse -> "Speed round": quick true/false statements with a reason
    ladder  -> "Who Wants to Be a Scholar": 10 multiple-choice questions, easy -> hard
    build   -> "Build the key idea": a formula or definition split into tokens to assemble
"""
from __future__ import annotations

import logging
import random
import re

from ai import _json, ask, llm_tier
from config import LESSON_CACHE_DAYS
from db import get_cached_lesson, save_cached_lesson

log = logging.getLogger("studypilot.games")

GAMES_SYSTEM = (
    "You create short, accurate, fun learning games for students. Return valid JSON only, no commentary. "
    "Use plain text and Unicode symbols (², ³, √, π, Σ, →, ≤, ≥, ×, ÷, ∫, Δ) instead of LaTeX. Keep every item short."
)


def _prompt(topic: str, subject: str, level: str) -> str:
    return f"""Topic: "{topic}" ({subject}, {level}).
Create content for five games. Every fact must be correct for this topic and level.
Return JSON exactly in this shape:
{{
 "order": {{"title": "short title of the process or method", "steps": ["step 1", "step 2", "... 5 to 7 steps in the correct order, each under 12 words"]}},
 "pairs": [{{"a": "term or symbol (max 5 words)", "b": "its meaning (max 10 words)"}}],
 "truefalse": [{{"s": "statement (max 18 words)", "t": true, "why": "one short reason"}}],
 "ladder": [{{"q": "question", "options": ["A", "B", "C", "D"], "correct": 0, "explain": "one sentence"}}],
 "build": {{"prompt": "what to build, e.g. 'Build the Taylor series formula' or 'Build the definition of photosynthesis'",
            "tokens": ["the", "correct", "pieces", "in", "order"], "extras": ["2-4 wrong but tempting pieces"]}}
}}
Rules: 6 pairs; 10 truefalse (mix of true and false); 10 ladder questions from easy to hard with the correct
answer spread across positions; build tokens 5-12 pieces (formula symbols or short phrases)."""


def _clean(data: dict) -> dict:
    out = {}
    o = data.get("order") or {}
    steps = [str(x).strip() for x in (o.get("steps") or []) if str(x).strip()]
    if 3 <= len(steps) <= 9:
        out["order"] = {"title": str(o.get("title") or "Put the steps in order").strip()[:80], "steps": steps}

    pairs = [
        {"a": str(p.get("a", "")).strip()[:60], "b": str(p.get("b", "")).strip()[:120]}
        for p in (data.get("pairs") or [])
        if isinstance(p, dict) and str(p.get("a", "")).strip() and str(p.get("b", "")).strip()
    ]
    seen = set()
    pairs = [p for p in pairs if not (p["a"].lower() in seen or seen.add(p["a"].lower()))]
    if len(pairs) >= 4:
        out["pairs"] = pairs[:8]

    tf = []
    for t in data.get("truefalse") or []:
        if isinstance(t, dict) and str(t.get("s", "")).strip():
            val = t.get("t")
            if isinstance(val, str):
                val = val.strip().lower() in ("true", "yes", "1")
            tf.append({"s": str(t["s"]).strip(), "t": bool(val), "why": str(t.get("why", "")).strip()})
    if len(tf) >= 5:
        out["truefalse"] = tf[:12]

    ladder = []
    for q in data.get("ladder") or []:
        if not isinstance(q, dict):
            continue
        opts = [re.sub(r"^[A-Da-d][).:]\s+", "", str(x)).strip() for x in (q.get("options") or []) if str(x).strip()]
        try:
            correct = int(q.get("correct", 0))
        except Exception:
            correct = 0
        if str(q.get("q", "")).strip() and len(opts) >= 3 and 0 <= correct < len(opts):
            ladder.append({"q": str(q["q"]).strip(), "options": opts[:4], "correct": correct, "explain": str(q.get("explain", "")).strip()})
    if len(ladder) >= 5:
        out["ladder"] = ladder[:10]

    b = data.get("build") or {}
    tokens = [str(x).strip() for x in (b.get("tokens") or []) if str(x).strip()]
    extras = [str(x).strip() for x in (b.get("extras") or []) if str(x).strip() and str(x).strip() not in tokens]
    if 3 <= len(tokens) <= 14:
        out["build"] = {"prompt": str(b.get("prompt") or "Build the key idea").strip(), "tokens": tokens, "extras": extras[:4]}
    return out


def make_games(topic: str, subject: str = "General", education_level: str = "University / College", force: bool = False) -> dict:
    key = f"games|{topic.strip().lower()}|{(subject or '').strip().lower()}|{education_level.strip().lower()}"
    if not force:
        hit = get_cached_lesson(key, LESSON_CACHE_DAYS)
        if hit:
            return {**hit, "cached": True}

    games, last_err = {}, None
    for attempt in range(2):  # one retry if the JSON came back broken
        try:
            with llm_tier("fast"):
                raw = ask(
                    [{"role": "system", "content": GAMES_SYSTEM}, {"role": "user", "content": _prompt(topic, subject, education_level)}],
                    temperature=0.5,
                    max_tokens=3200,
                )
            games = _clean(_json(raw))
            if len(games) >= 3:
                break
        except Exception as exc:
            last_err = exc
            log.warning("Games attempt %d failed for %r: %s", attempt + 1, topic, exc)

    if not games:
        raise RuntimeError(f"Could not create games right now. {last_err or ''}".strip())
    payload = {"topic": topic, "games": games, "seed": random.randint(1, 10_000)}
    if len(games) >= 4:
        try:
            save_cached_lesson(key, topic, payload)
        except Exception:
            pass
    return {**payload, "cached": False}
