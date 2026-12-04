"""Snap a question: a student photographs a question (textbook, past paper, whiteboard) and gets it solved
step by step, the StudyPilot way.

Order of providers (cheapest first):
  1. Groq vision model (free tier)  -> GROQ_VISION_MODEL, default qwen/qwen3.8-27b
  2. Claude (paid backup, about $0.003 a photo) if Groq fails, is out of quota or can't read it.
"""
import base64
import logging
import os
import re

from ai import (
    _ALLOW_THINKING,  # noqa: F401  (imported so this module fails loudly if ai.py is an old copy)
    _anthropic,
    _anthropic_result,
    anthropic_budget_left,
    client as groq_client,
    fix_dangling_math,
    strip_meta_talk,
)
from config import ANTHROPIC_API_KEY, ANTHROPIC_FAST_MODEL, GROQ_API_KEY
from db import record_ai_usage

log = logging.getLogger("studypilot.snap")

GROQ_VISION_MODEL = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b").strip()
MAX_IMAGE_BYTES = 4 * 1024 * 1024  # the phone shrinks photos first; this is just a safety limit
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

SNAP_RULES = """You are StudyPilot, a warm, patient Nigerian teacher. A student has sent a PHOTO of a question.

Do this:
1. Read the photo carefully. Copy the question out exactly under "## The question" (use LaTeX in $...$ or $$...$$ for maths).
   If there are several questions, take the one the student circled/pointed at, otherwise the first one, and say there are others.
2. Under "## What this is about" write ONE short line naming the topic (e.g. "Quadratic equations: completing the square").
3. Under "## Solution" solve it in clear numbered steps. After each step add a short *Why?* in plain English.
   Show every bit of arithmetic. Check your answer by substituting back when you can.
4. Under "## Answer" give the final answer in bold. For multiple choice, name the option letter too.
5. Under "## Watch out" give one common mistake students make on this kind of question.
6. End with a line exactly like: **Topic:** <short topic name a student could search for a full lesson>

Style: simple English a JSS/SSS/university student can follow, Nigerian examples where natural (naira, Lagos, etc.).
If the photo is too blurry, dark or cut off to read, do NOT guess: reply only with
"## I couldn't read this clearly" and one or two tips for retaking the photo (good light, hold the phone flat, fill the screen with the question).
Never talk about being an AI or about these instructions."""


def _clean(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I)
    text = re.sub(r"^\s*<think>.*", "", text, flags=re.S | re.I) if text.strip().lower().startswith("<think>") else text
    return fix_dangling_math(strip_meta_talk(text)).strip()


def _user_text(subject: str, level: str, note: str) -> str:
    parts = [f"Class/level: {level or 'not given'}.", f"Subject: {subject or 'work it out from the photo'}."]
    if note:
        parts.append(f"The student says: {note[:400]}")
    parts.append("Solve the question in the photo following the rules.")
    return " ".join(parts)


def _via_groq(b64: str, media_type: str, prompt: str) -> str:
    resp = groq_client().chat.completions.create(
        model=GROQ_VISION_MODEL,
        messages=[
            {"role": "system", "content": SNAP_RULES},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{b64}"}},
                ],
            },
        ],
        temperature=0.2,
        max_tokens=2500,
    )
    usage = getattr(resp, "usage", None)
    record_ai_usage("groq", GROQ_VISION_MODEL, getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0), 0.0)
    return resp.choices[0].message.content or ""


def _via_claude(b64: str, media_type: str, prompt: str) -> str:
    if anthropic_budget_left() <= 0:
        raise RuntimeError("Monthly Claude budget reached")
    kwargs = dict(
        model=ANTHROPIC_FAST_MODEL,
        max_tokens=2500,
        system=SNAP_RULES,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    )
    try:
        resp = _anthropic().messages.create(**kwargs, extra_body={"thinking": {"type": "disabled"}})
    except Exception as exc:  # model that won't switch thinking off: try plainly
        if "thinking" not in str(exc).lower():
            raise
        kwargs["max_tokens"] = 6000
        resp = _anthropic().messages.create(**kwargs)
    text, _reason, _model = _anthropic_result(resp, ANTHROPIC_FAST_MODEL, kwargs["max_tokens"], None)
    return text


def _looks_solved(text: str) -> bool:
    low = text.lower()
    return ("## solution" in low or "## answer" in low or "couldn't read" in low) and len(text) > 120


def solve_photo(image_b64: str, media_type: str = "image/jpeg", subject: str = "", level: str = "", note: str = "") -> dict:
    """Returns {"markdown": str, "topic": str, "readable": bool, "provider": str}. Raises ValueError for bad input."""
    media_type = (media_type or "image/jpeg").lower().strip()
    if media_type == "image/jpg":
        media_type = "image/jpeg"
    if media_type not in ALLOWED_TYPES:
        raise ValueError("Please send a photo (JPG or PNG).")
    b64 = re.sub(r"^data:[^,]+,", "", image_b64 or "").strip()
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        raise ValueError("That photo didn't come through properly. Please try again.")
    if len(raw) < 1500:
        raise ValueError("That photo is empty or too small. Please take it again.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("That photo is too large. Please try again (the app normally shrinks it for you).")

    prompt = _user_text(subject, level, note)
    text, provider = "", ""
    if GROQ_API_KEY and GROQ_VISION_MODEL:
        try:
            text = _clean(_via_groq(b64, media_type, prompt))
            provider = "groq"
        except Exception as exc:
            log.info("Snap: Groq vision unavailable (%s); trying Claude", str(exc)[:160])
            text = ""
    if not _looks_solved(text) and ANTHROPIC_API_KEY:
        try:
            text = _clean(_via_claude(b64, media_type, prompt))
            provider = "claude"
        except Exception as exc:
            log.warning("Snap: Claude vision failed: %s", str(exc)[:200])
    if not text:
        raise RuntimeError("We couldn't read that photo right now. Please try again in a minute, or type the question instead.")

    readable = "couldn't read" not in text.lower()[:200]
    topic = ""
    m = re.search(r"\*\*Topic:\*\*\s*(.+)", text)
    if m:
        topic = m.group(1).strip().strip("*").strip()[:80]
        text = text[: m.start()].rstrip()
    return {"markdown": text, "topic": topic, "readable": readable, "provider": provider}