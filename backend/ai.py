"""StudyPilot's cross-disciplinary, adaptive teaching engine."""
import json
import os
import logging
import random
import re
import time
import contextlib
import contextvars
from groq import Groq

try:
    from anthropic import Anthropic  # pip install anthropic
except Exception:  # pragma: no cover
    Anthropic = None

from config import (
    AI_PROVIDERS,
    ANTHROPIC_API_KEY,
    ANTHROPIC_FAST_MODEL,
    ANTHROPIC_MODEL,
    ANTHROPIC_MONTHLY_BUDGET_USD,
    ANTHROPIC_PRICE_IN,
    ANTHROPIC_PRICE_OUT,
    GROQ_API_KEY,
    GROQ_FALLBACK_MODEL,
    GROQ_FAST_MODEL,
    GROQ_MODEL,
)
from db import month_spend_usd, record_ai_usage

try:  # newer config.py has this setting; older copies don't, so fall back to the .env value / default
    from config import LESSON_OVERFLOW_CAP_USD
except ImportError:
    LESSON_OVERFLOW_CAP_USD = float(os.getenv("LESSON_OVERFLOW_CAP_USD", "0.06"))
from documents import chunks
from numerics import (
    EXAMPLES,
    bisection_markdown,
    bisection_table,
    falsi_table,
    secant_table,
    build_verified_example,
    compile_expr,
    computed_quiz_question,
    custom_example,
    find_wrong_claims,
    newton_markdown,
    newton_table,
    numeric_derivative,
    pick_example_avoiding,
    simpson_approx,
    simpson_markdown,
    simpson_table,
    verified_worked_examples,
)

MATH_STYLE_RULES = """
FORMATTING & NOTATION RULES:
- Use valid KaTeX math delimiters ($...$ inline, $$...$$ display) ONLY where formulas, equations, or mathematical/scientific notation appear.
- Never use \\( ... \\) or \\[ ... \\]. Do not wrap ordinary English prose in $...$.
- Never use unclosed markdown markers like *word* or **word** split across lines, and never write stray asterisks inside sentences.
- Distinguish superscripts (x^2, x^{k+1}) from subscripts (x_0, c_k, a_n).
- Put each step or iteration on its own separate line.
- Format comparison or structured tables as clean Markdown pipe tables with | headers and | rows.
""".strip()

JSON_MATH_RULES = """
- Use $...$ inline and $$...$$ display only where mathematical/scientific formulas or notation are needed.
- Inside JSON strings, escape backslashes properly (e.g. \\\\frac, \\\\sqrt, \\\\times, \\\\le, \\\\ge) so the JSON stays valid.
""".strip()


log = logging.getLogger("studypilot.ai")
logging.basicConfig(level=logging.INFO)


_groq_client = None
_anthropic_client = None
_ANTHROPIC_TEMPERATURE_OK = True
# Claude Haiku 5.5 'thinks' privately by default and that thinking counts toward max_tokens, so a lesson
# section could use the whole allowance thinking and write nothing. We switch thinking off (sent through
# extra_body so it works with old and new SDK versions). If a model refuses that, we stop sending it.
_ANTHROPIC_NO_THINKING_OK = True
_ALLOW_THINKING = contextvars.ContextVar("studypilot_allow_thinking", default=False)


@contextlib.contextmanager
def allow_thinking():
    """Let Claude think before answering for calls inside this block (used for the lesson plan, where accuracy
    matters most). Thinking needs room, so these calls get a large max_tokens."""
    token = _ALLOW_THINKING.set(True)
    try:
        yield
    finally:
        _ALLOW_THINKING.reset(token)
# Models the provider said do not exist for this account; skipped for the rest of the run.
_DEAD_MODELS: set = set()

# Which kind of job is running: "main" (writing lesson text) or "fast" (small jobs such as
# spelling fixes, facts, quiz packs). Set with `with llm_tier("fast"):` around a call.
_TIER = contextvars.ContextVar("studypilot_llm_tier", default="main")


@contextlib.contextmanager
def llm_tier(tier: str):
    token = _TIER.set(tier)
    try:
        yield
    finally:
        _TIER.reset(token)


def client():
    """Groq client (kept for older code paths)."""
    global _groq_client
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is missing. Add it to backend/.env and restart the server.")
    if _groq_client is None:
        # max_retries=0: our own code decides when to wait or switch to Claude (the SDK would sleep up to 60 s).
        _groq_client = Groq(api_key=GROQ_API_KEY, max_retries=0)
    return _groq_client


def _anthropic():
    global _anthropic_client
    if Anthropic is None:
        raise RuntimeError("The 'anthropic' package is not installed (pip install anthropic).")
    if not ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY is missing.")
    if _anthropic_client is None:
        # max_retries=3: on a busy moment the SDK waits the time Anthropic asks for (retry-after) and tries again.
        _anthropic_client = Anthropic(api_key=ANTHROPIC_API_KEY, max_retries=3)
    return _anthropic_client


def _trim_messages(messages, max_user_chars=9000):
    trimmed = []
    for m in messages:
        role = m.get("role", "user")
        content = str(m.get("content", ""))
        if role == "user" and len(content) > max_user_chars:
            content = content[:max_user_chars] + "\n...[trimmed to stay within TPM limit]"
        trimmed.append({"role": role, "content": content})
    return trimmed


def _is_rate_limit(exc) -> bool:
    low = str(exc).lower()
    return "429" in low or "rate_limit" in low or "rate limit" in low or "413" in low or "overloaded" in low


def _retry_after_seconds(exc, default=3.0) -> float:
    """Read Groq's suggested wait ('Please try again in 7.5s') so we wait just long enough."""
    m = re.search(r"try again in\s+(?:(\d+)m)?\s*([\d.]+)\s*s", str(exc), re.I)
    if m:
        return min(60.0, float(m.group(1) or 0) * 60 + float(m.group(2)) + 0.5)
    return default


# Groq models whose DAILY limit is used up: {model: unix time when we may try again}.
# Remembering this means we stop wasting time on them and go straight to the next provider.
_GROQ_EXHAUSTED = {}


def _wait_hint_seconds(exc) -> float:
    """'Please try again in 1h2m3.5s' / '7m12s' / '9.5s' -> seconds (0 if not given)."""
    m = re.search(r"try again in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:([\d.]+)s)?", str(exc), re.I)
    if not m or not any(m.groups()):
        return 0.0
    h, mi, se = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mi * 60 + se


def _mark_groq_exhausted(model: str, exc) -> None:
    wait = _wait_hint_seconds(exc)
    if wait <= 0:  # not told: assume until the next UTC midnight
        now = time.time()
        wait = 86400 - (now % 86400)
    _GROQ_EXHAUSTED[model] = time.time() + max(60.0, wait)
    log.warning("Groq %s daily limit reached; skipping it for %.0f minutes", model, max(60.0, wait) / 60)


def groq_models_available() -> list:
    now = time.time()
    models = [m for m in dict.fromkeys([GROQ_MODEL, GROQ_FALLBACK_MODEL, GROQ_FAST_MODEL]) if m]
    return [m for m in models if f"groq:{m}" not in _DEAD_MODELS and _GROQ_EXHAUSTED.get(m, 0) <= now] if GROQ_API_KEY else []


def anthropic_budget_left() -> float:
    try:
        return ANTHROPIC_MONTHLY_BUDGET_USD - month_spend_usd("anthropic")
    except Exception:
        return ANTHROPIC_MONTHLY_BUDGET_USD


def _call_anthropic(messages, temperature, max_tokens, tier):
    if anthropic_budget_left() <= 0:
        raise RuntimeError(
            f"Monthly Claude budget of ${ANTHROPIC_MONTHLY_BUDGET_USD:.2f} reached (set ANTHROPIC_MONTHLY_BUDGET_USD)."
        )
    lesson = _LESSON_BUDGET.get()
    # Normally Claude only writes a small part of each lesson. If Groq has no capacity left today,
    # Claude may write the whole lesson, up to the (higher) overflow ceiling.
    if lesson is None:
        cap = None  # not inside a lesson (facts, study pack, chat): only the monthly budget applies
    elif groq_models_available():
        cap = lesson["cap"]
    else:
        cap = max(lesson["cap"], LESSON_OVERFLOW_CAP_USD)
    if lesson is not None and lesson["spent"] >= cap:
        raise RuntimeError(f"This lesson's Claude limit (${cap:.3f}) is used up.")
    model = ANTHROPIC_FAST_MODEL if tier == "fast" else ANTHROPIC_MODEL
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    convo = [{"role": m["role"], "content": m["content"]} for m in _trim_messages(messages, 14000) if m["role"] != "system"]
    if not convo or convo[0]["role"] != "user":
        convo.insert(0, {"role": "user", "content": "Please begin."})
    # Claude writes longer, fuller sections than the Groq budgets were sized for; give it room to finish
    # (cut-off sections cost more to repair than the extra tokens cost).
    kwargs = dict(model=model, max_tokens=min(8000, int(int(max_tokens) * 1.5)), messages=convo)
    if system:
        kwargs["system"] = system
    global _ANTHROPIC_TEMPERATURE_OK, _ANTHROPIC_NO_THINKING_OK
    if _ALLOW_THINKING.get():
        kwargs["max_tokens"] = 12000  # room to think AND write; only paid for what is used
    elif _ANTHROPIC_NO_THINKING_OK:
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    try:
        resp = _anthropic_create(kwargs, temperature)
    except Exception as exc:
        low = str(exc).lower()
        if _ANTHROPIC_NO_THINKING_OK and (("thinking" in low and ("400" in low or "invalid" in low)) or "extra_body" in low):
            _ANTHROPIC_NO_THINKING_OK = False
            log.info("This Claude model does not allow thinking to be switched off; leaving it on (%s)", exc)
            kwargs.pop("extra_body", None)
            resp = _anthropic_create(kwargs, temperature)
        else:
            raise
    return _anthropic_result(resp, model, max_tokens, lesson)


def _anthropic_create(kwargs, temperature):
    global _ANTHROPIC_TEMPERATURE_OK
    if _ANTHROPIC_TEMPERATURE_OK:
        try:
            resp = _anthropic().messages.create(**kwargs, temperature=float(temperature))
        except TypeError as exc:
            # Some SDK versions / newer models do not take `temperature`; remember and call without it.
            if "temperature" not in str(exc):
                raise
            _ANTHROPIC_TEMPERATURE_OK = False
            log.info("Anthropic SDK does not accept 'temperature'; calling without it from now on.")
            resp = _anthropic().messages.create(**kwargs)
    else:
        resp = _anthropic().messages.create(**kwargs)
    return resp


def _anthropic_result(resp, model, max_tokens, lesson):
    text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    if not text.strip():
        log.warning(
            "Claude returned no text (blocks: %s, stop_reason: %s, max_tokens: %s)",
            [getattr(b, "type", "?") for b in (resp.content or [])], getattr(resp, "stop_reason", "?"), max_tokens,
        )
    usage = getattr(resp, "usage", None)
    tin, tout = (getattr(usage, "input_tokens", 0) or 0), (getattr(usage, "output_tokens", 0) or 0)
    cost = (tin * ANTHROPIC_PRICE_IN + tout * ANTHROPIC_PRICE_OUT) / 1_000_000
    record_ai_usage("anthropic", model, tin, tout, cost)
    if lesson is not None:
        lesson["spent"] += cost
    reason = "length" if getattr(resp, "stop_reason", "") == "max_tokens" else "stop"
    return text.strip(), reason, model


def _call_groq(model_name, messages, temperature, max_tokens, limit_chars):
    extra = {}
    if "gpt-oss" in model_name:
        # gpt-oss is a reasoning model: its hidden "thinking" counts against max_tokens.
        extra = {"extra_body": {"reasoning_effort": "low"}}
    response = client().chat.completions.create(
        model=model_name,
        messages=_trim_messages(messages, max_user_chars=limit_chars),
        temperature=temperature,
        max_tokens=max_tokens,
        **extra,
    )
    choice = response.choices[0]
    usage = getattr(response, "usage", None)
    record_ai_usage("groq", model_name, getattr(usage, "prompt_tokens", 0), getattr(usage, "completion_tokens", 0), 0.0)
    return (choice.message.content or "").strip(), (choice.finish_reason or "stop"), model_name


# Per-call routing hints, set by the lesson builder (contextvars are safe across threads when copied).
_PREFER = contextvars.ContextVar("studypilot_prefer_provider", default=None)  # "anthropic" | "groq" | None
_GROQ_PIN = contextvars.ContextVar("studypilot_groq_model", default=None)  # try this Groq model first
_LESSON_BUDGET = contextvars.ContextVar("studypilot_lesson_budget", default=None)  # {"cap": $, "spent": $}


@contextlib.contextmanager
def prefer_provider(provider: str | None = None, groq_model: str | None = None):
    t1, t2 = _PREFER.set(provider), _GROQ_PIN.set(groq_model)
    try:
        yield
    finally:
        _PREFER.reset(t1)
        _GROQ_PIN.reset(t2)


def new_lesson_budget(cap_usd: float) -> dict:
    """Claude spending limit for ONE lesson: {"cap": $, "spent": $}. Pass it to run_with_budget()."""
    return {"cap": float(cap_usd), "spent": 0.0}


def run_with_budget(budget: dict, fn, *args, **kwargs):
    """Run fn with this lesson's Claude budget active.

    The budget is switched on and off inside this single call (never across a generator `yield`),
    because a streaming web response can resume the lesson generator in a different thread/context.
    """
    token = _LESSON_BUDGET.set(budget)
    try:
        return fn(*args, **kwargs)
    finally:
        _LESSON_BUDGET.reset(token)


def ask_ex(messages, temperature=0.35, max_tokens=2200):
    """Ask the AI. Returns (text, finish_reason, model_used).

    Order: the preferred provider for this call (set by prefer_provider), otherwise AI_PROVIDERS
    (default: Groq first because it is free, Claude as a paid fallback). Groq per-minute limits are
    WAITED OUT (they clear within seconds) instead of jumping to paid Claude. Claude is never used
    past the monthly budget or past the current lesson's cap.
    """
    tier = _TIER.get()
    prefer = _PREFER.get()
    pin = _GROQ_PIN.get()
    safe_max = min(int(max_tokens or 2200), 8000)  # Claude can write long sections; Groq is capped separately

    order = list(AI_PROVIDERS)
    if prefer in order:
        order.remove(prefer)
        order.insert(0, prefer)

    attempts = []  # (label, callable, is_groq)
    for provider in order:
        if provider == "anthropic" and ANTHROPIC_API_KEY:
            attempts.append(("anthropic", lambda: _call_anthropic(messages, temperature, safe_max, tier), False))
        elif provider == "groq" and GROQ_API_KEY:
            models = [GROQ_FAST_MODEL, GROQ_MODEL] if tier == "fast" else [GROQ_MODEL, GROQ_FALLBACK_MODEL]
            if pin:
                models = [pin] + models
            usable = set(groq_models_available())
            for i, m in enumerate(dict.fromkeys(x for x in models if x and x in usable)):
                cap = min(safe_max, 2500)
                chars = 9000 if i == 0 else 6000
                attempts.append(
                    (f"groq:{m}", lambda m=m, cap=cap, chars=chars: _call_groq(m, messages, temperature, cap, chars), True)
                )
    if not attempts:
        raise RuntimeError("No AI provider is configured. Set GROQ_API_KEY and/or ANTHROPIC_API_KEY in backend/.env.")

    last_err = None
    attempts = [a for a in attempts if a[0] not in _DEAD_MODELS] or attempts
    for label, call, is_groq in attempts:
        for attempt in range(3):
            try:
                return call()
            except Exception as exc:
                last_err = exc
                low = str(exc).lower()
                log.warning("AI call failed (%s, attempt %d): %s", label, attempt + 1, exc)
                if "model_not_found" in low or "does not exist" in low or "not_found_error" in low:
                    _DEAD_MODELS.add(label)
                    log.error("%s is not available to this API key. Change the model name in backend/.env.", label)
                    break
                daily = "per day" in low or "(tpd)" in low or "(rpd)" in low or "tokens per day" in low
                if is_groq and _is_rate_limit(exc) and daily:
                    _mark_groq_exhausted(label.split(":", 1)[1], exc)
                    break
                wait = _retry_after_seconds(exc)
                # Per-minute limits clear quickly: wait and retry instead of jumping to another provider.
                if _is_rate_limit(exc) and wait <= 45 and attempt < 2:
                    time.sleep(wait if is_groq else max(wait, 8.0))
                    continue
                break
    raise RuntimeError(f"AI provider error: {last_err}")


def ask(messages, temperature=0.35, max_tokens=2200):
    return ask_ex(messages, temperature=temperature, max_tokens=max_tokens)[0]


def _join_continuation(text: str, more: str) -> str:
    """Glue a continuation onto cut-off text WITHOUT repeating words.

    Models often restart the unfinished sentence (or line) when asked to continue, which used to print things
    like "crosses the axis at ...crosses the axis at". We detect the overlap and keep only one copy."""
    more_s = more.lstrip()
    more_s = re.sub(r"^(\.\.\.|…)\s*", "", more_s)
    if not text.strip():
        return more_s
    # 1) exact overlap: the end of `text` is repeated at the start of `more`
    for k in range(min(len(text), len(more_s), 800), 11, -1):
        if text.endswith(more_s[:k]):
            return text + more_s[k:]
    # 1b) the text stopped in the middle of a word ("Imag") and the model wrote the whole word again ("Imagine")
    m_tail = re.search(r"([A-Za-z]{2,})$", text)
    if m_tail and more_s[:1].isalpha():
        w = m_tail.group(1)
        first = re.match(r"[A-Za-z]+", more_s)
        if first and first.group(0).lower().startswith(w.lower()) and len(first.group(0)) > len(w):
            return text[: -len(w)] + more_s
    # 2) the model restarted the last unfinished line or sentence
    line_start = text.rfind("\n") + 1
    sent_start = max(text.rfind(". ", line_start), text.rfind("? ", line_start), text.rfind("! ", line_start))
    for start in ([sent_start + 2] if sent_start >= line_start else []) + [line_start]:
        partial = text[start:].strip()
        probe = re.sub(r"^[-*\d.)\s]+", "", partial)[:30]
        if len(probe) >= 12 and probe in more_s[: len(partial) + 40]:
            pos = more_s.find(probe)
            prefix = text[:start]
            lead = re.match(r"^[-*\d.)\s]+", partial)
            # keep the bullet/number marker of the original line, take the restarted text from `more`
            return prefix + (lead.group(0) if lead and not more_s[:pos].strip() else "") + more_s[pos:] if pos > 0 else prefix + more_s
    if re.match(r"(#{1,6}\s|[-*]\s|\d+[.)]\s|\||>|\$\$)", more_s):
        return text.rstrip() + "\n\n" + more_s  # a new block (heading, list, table, formula) starts on its own line
    glue = "" if (text[-1:].isspace() or more_s[:1] in (".", ",", ";", ":", ")")) else (" " if not text.endswith("\n") else "")
    return text.rstrip(" ") + glue + more_s


def ask_complete(messages, temperature=0.35, max_tokens=900, max_continuations=2):
    """Ask, and if cut off (finish_reason == 'length'), continue cleanly."""
    text, reason, _ = ask_ex(messages, temperature=temperature, max_tokens=max_tokens)
    if not text.strip() and reason == "length":
        # Nothing written before the limit (the model spent it all thinking): try once with double the room.
        text, reason, _ = ask_ex(messages, temperature=temperature, max_tokens=min(8000, int(max_tokens) * 2))
    if not text.strip():
        return ""
    tries = 0
    while reason == "length" and tries < max_continuations:
        tries += 1
        tail = text[-300:]
        more, reason, _ = ask_ex(
            list(messages)
            + [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "You were cut off. Your text ends with:\n<<<" + tail + ">>>\n"
                    "Continue from EXACTLY that point, even mid-sentence. Do NOT repeat any of those words, do NOT "
                    "restart the section, do NOT re-introduce the topic or write a new analogy. Finish the sections.",
                },
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        text = _join_continuation(text, strip_meta_talk(more))
    if reason == "length":
        cut = text.rfind("\n")
        if cut > 0:
            text = text[:cut]
    return text


_META = re.compile(
    r"(?im)^[^\n]*\b(I can'?t see|I cannot see|I don'?t have (access to )?(the|any) (earlier|previous)|can'?t (pick up|continue) "
    r"(mid|from)|empty placeholder|Here (is|are) the (full|complete) (section|sections|text)|written from the start|"
    r"starting from the heading|as an AI|I apologi[sz]e|blueprint|teacher'?s (notes|plan)|research notes say|"
    r"I recommend recheck)[^\n]*\n?"
)


def strip_meta_talk(text: str) -> str:
    """Remove lines where the model talks about itself ("I can't see the earlier part…") instead of teaching."""
    return _META.sub("", text or "").strip("\n")


def fix_dangling_math(text: str) -> str:
    """Remove unbalanced $ / $$ so the frontend never shows half a formula."""
    # Models sometimes write \[ ... \] and \( ... \) instead of dollars. Convert them first, so a formula that
    # was cut off mid-way (an opening \[ with no partner) is caught and removed like a dangling $$.
    text = re.sub(r"\\\[(.*?)\\\]", lambda m: "\n$$\n" + m.group(1).strip() + "\n$$\n", text or "", flags=re.S)
    text = re.sub(r"\\\((.*?)\\\)", lambda m: "$" + m.group(1).strip() + "$", text, flags=re.S)
    text = text.replace("\\[", "\n$$\n").replace("\\]", "\n$$\n")
    out, in_block, open_idx = [], False, None
    for line in (text or "").split("\n"):
        if line.count("$$") % 2 == 1:
            in_block = not in_block
            open_idx = len(out) if in_block else None
            out.append(line)
            continue
        if in_block:
            out.append(line)
            continue
        probe = line.replace("\\$", "").replace("$$", "")
        if probe.count("$") % 2 == 1:
            line = line[: line.rfind("$")].rstrip()
        out.append(line)
    if in_block and open_idx is not None:
        out = out[:open_idx]
    return "\n".join(out).strip()


def ask_llm(system_prompt: str, user_prompt: str, max_tokens: int = 1600, temperature: float = 0.4) -> str:
    return ask(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )


def _repair_json_escapes(raw_json: str) -> str:
    out = []
    i = 0
    in_string = False
    while i < len(raw_json):
        ch = raw_json[i]
        if ch == '"' and (i == 0 or raw_json[i - 1] != "\\"):
            in_string = not in_string
            out.append(ch)
            i += 1
        elif in_string and ch == "\\":
            nxt = raw_json[i + 1] if i + 1 < len(raw_json) else ""
            if nxt == "u" and i + 5 < len(raw_json) and re.match(r"[0-9a-fA-F]{4}", raw_json[i + 2 : i + 6]):
                out.append(raw_json[i : i + 6])
                i += 6
            elif nxt in {'"', "\\", "/"}:
                out.append(ch + nxt)
                i += 2
            elif nxt in {"b", "f", "n", "r", "t"}:
                rest = raw_json[i + 1 :]
                if re.match(r"(frac|fbox|text|textbf|times|theta|tan|to|beta|binom|big|bar|nabla|neg|neq|nu)\b", rest):
                    out.append("\\\\" + ch)
                    i += 1
                else:
                    out.append(ch + nxt)
                    i += 2
            else:
                out.append("\\\\")
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _json(raw):
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        raise ValueError("The AI returned an invalid structured response. Please try again.")
    snippet = raw[start : end + 1]
    try:
        return json.loads(snippet)
    except json.JSONDecodeError:
        return json.loads(_repair_json_escapes(snippet))


def topic_map(text, subject="", education_level="Not specified"):
    pieces = chunks(text, 9000, 500)
    context = "\n\n".join(pieces[:3])[:6000]
    raw = ask(
        [
            {"role": "system", "content": "You are a cross-disciplinary curriculum analyst. Return valid JSON only."},
            {
                "role": "user",
                "content": f"""Identify 5-12 teachable topics from this student's actual material. Adapt topic names and complexity to education level: {education_level}. Subject/discipline: {subject or 'infer from material'}. Return {{"topics":[{{"title":"...","description":"..."}}]}}.

MATERIAL:
{context}""",
            },
        ],
        max_tokens=1400,
    )
    try:
        return _json(raw).get("topics", [])
    except Exception:
        return [
            {"title": line.strip("- •0123456789. "), "description": ""}
            for line in raw.splitlines()
            if line.strip()
        ][:12]


def _rank_chunks(topic, notes, limit=5):
    parts = chunks(notes or "", 1500, 150)
    if not parts:
        return "No student material was supplied. Be transparent and teach from general knowledge."
    terms = [
        w.lower()
        for w in re.findall(r"[A-Za-z0-9]{3,}", topic)
        if w.lower() not in {"the", "and", "for", "with", "from", "into"}
    ]
    scored = []
    for i, part in enumerate(parts):
        low = part.lower()
        score = sum(low.count(t) for t in terms)
        scored.append((score, -i, part))
    selected = [p for s, _, p in sorted(scored, reverse=True)[:limit] if s > 0]
    if not selected:
        selected = parts[: min(limit, 3)]
    return "\n\n--- Retrieved course excerpt ---\n\n".join(selected)[:7000]


ACCURACY_GUARDRAIL = (
    "ACCURACY & EXAMPLE RULES: State facts, definitions, mechanisms, and calculations accurately "
    "for the requested subject. Always give concrete examples and break down solutions step by step "
    "with explicit intermediate results and why each step is taken. Never guess or fabricate unverified numbers. "
    "Before writing any derivative value, series coefficient, sign or numeric result, recompute it; an example "
    "that contradicts a formula stated elsewhere in the lesson is a serious error. If unsure of a value, leave it out."
)


def _section(system, user, max_tokens=900, f=None, errors=None):
    """Generate ONE lesson section. Returns '' on failure so no empty heading is shown.
    The failure reason is appended to `errors` so the caller can report it."""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for attempt in range(2):
        try:
            text = fix_dangling_math(strip_meta_talk(ask_complete(msgs, max_tokens=max_tokens)))
            if f is not None:
                bad = find_wrong_claims(text, f)
                if bad and attempt == 0:
                    msgs[1]["content"] = (
                        user
                        + "\n\nYour previous draft contained WRONG values: "
                        + "; ".join(bad)
                        + ". Remove all such numbers."
                    )
                    continue
                if bad:
                    lines = [ln for ln in text.split("\n") if not find_wrong_claims(ln, f)]
                    text = "\n".join(lines)
            return text
        except Exception as exc:
            log.error("Lesson section failed: %s", exc)
            if errors is not None:
                errors.append(str(exc))
            return ""  # ask_ex already retried and fell back
    return ""


def _practice_from_code(topic_kind, skip_expr):
    """Computational practice problems for numeric root/integration topics only."""
    items, n = [], 1
    for ex in EXAMPLES:
        if ex["expr"] == skip_expr or n > 2:
            continue
        f = compile_expr(ex["expr"])
        if topic_kind == "bisection":
            rows = bisection_table(f, ex["a"], ex["b"], tol=1e-3)
            ans = f"root \u2248 ${rows[-1]['c']:.4f}$ after {len(rows)} iterations (tolerance $10^{{-3}}$)"
            q = f"Use bisection on $f(x)={ex['latex']}$ over $[{ex['a']:g},{ex['b']:g}]$ with tolerance $10^{{-3}}$."
        elif topic_kind == "falsi":
            rows = falsi_table(f, ex["a"], ex["b"], tol=1e-6)
            ans = f"root \u2248 ${rows[-1]['c']:.5f}$ after {len(rows)} iterations"
            q = f"Use Regula Falsi on $f(x)={ex['latex']}$ over $[{ex['a']:g},{ex['b']:g}]$ until $|f(c)|<10^{{-6}}$."
        elif topic_kind == "secant":
            rows = secant_table(f, ex["a"], ex["b"], tol=1e-6)
            ans = f"root \u2248 ${rows[-1]['x_next']:.5f}$ after {len(rows)} iterations"
            q = f"Use the secant method on $f(x)={ex['latex']}$ with $x_0={ex['a']:g}$, $x_1={ex['b']:g}$ (tolerance $10^{{-6}}$)."
        elif topic_kind == "simpson":
            n_p = int(ex.get("n_panels", 6))
            rows = simpson_table(f, ex["a"], ex["b"], n_panels=n_p)
            val = simpson_approx(rows, ex["a"], ex["b"], n_p)
            ans = f"integral \u2248 ${val:.4f}$ with $n={n_p}$ panels"
            q = f"Approximate $\\int_{{{ex['a']:g}}}^{{{ex['b']:g}}} ({ex['latex']})\\,dx$ using Simpson's rule with $n={n_p}$ panels."
        else:
            df = compile_expr(ex["deriv"])
            rows = newton_table(f, df, ex["x0"], tol=1e-6)
            ans = f"root \u2248 ${rows[-1]['x_next']:.5f}$ after {len(rows)} iterations"
            q = f"Use Newton's method on $f(x)={ex['latex']}$ starting at $x_0={ex['x0']:g}$ (tolerance $10^{{-6}}$)."
        items.append(f"{n}. {q}\n   *Check your answer:* {ans}.")
        n += 1
    return "\n".join(items)


def teach(
    topic,
    notes,
    sources,
    level,
    subject="",
    education_level="Not specified",
    teaching_style="Adaptive (Socratic by default)",
    learner_context="",
):
    """Build a complete Socratic lesson for ANY topic with rich multi-example step breakdowns."""
    retrieved = _rank_chunks(topic, notes, limit=4)[:2500]
    source_text = (
        "\n\n".join(
            f"[{s.get('source', 'Web')}] {s.get('title', '')}\n{s.get('content') or s.get('snippet', '')}"
            for s in sources
        )
        or "No external research results were available."
    )[:1200]

    ctx = (
        f'Topic: "{topic}". Subject: {subject or "general study"}. Learner level: {education_level}. '
        f"Depth: {level}. Style: {teaching_style}. {learner_context}"
    )
    material = f"STUDENT MATERIAL:\n{retrieved}\n\nSUPPLEMENTARY RESEARCH:\n{source_text}"
    system = (
        "You are StudyPilot, a clear, patient academic tutor across all disciplines. Write ONLY the requested "
        "section body (no section heading, no preamble, no sign-off).\n\n" + MATH_STYLE_RULES + "\n\n" + ACCURACY_GUARDRAIL
    )

    try:
        v = build_verified_example(topic)
    except Exception:
        v = None
    f = compile_expr(v["example"]["expr"]) if (v and v.get("example", {}).get("expr")) else None

    parts = []
    errors = []
    answer_key_items = []

    def add(title, body):
        if body and body.strip():
            parts.append(f"## {title}\n\n{body.strip()}" if title else body.strip())

    typo_rule = (
        f'If "{topic}" looks misspelled (e.g. "Tayolr series"), silently use the correct standard name '
        "everywhere and teach that topic."
    )

    # Call 1 of 3: objectives + core concepts + method (one call instead of three).
    core = _section(
        system.replace("Write ONLY the requested section body (no section heading", "Write ONLY the requested sections (use exactly the ## headings given"),
        f"""{ctx}
{typo_rule}
Write these three sections, each starting with the exact Markdown heading shown:

## Lesson map & objectives
4-6 bullet objectives starting with "You will be able to ...", then ONE relatable everyday analogy (3-4 sentences)
with a quick concrete mini-example, ending with ONE line "*Guiding question:* ..." (no answer under it).

## Core concepts & definitions
A Markdown pipe table "| Term or Symbol | Meaning / Role | Quick Example |" for the key terms of {topic}, then the
governing principle, formula or mechanism in 2-4 sentences (with the actual formula if one exists), then ONE
"*Check-in question:*" (no answer under it).

## Step-by-step method
A numbered list (4-7 steps) for solving problems on {topic}; for each step say what to do and why. Then one line
"Guiding thought:" explaining why this order works. No full worked solutions here.
{material}""",
        2000,
        errors=errors,
    )
    if core.strip():
        parts.append(core.strip())
        answer_key_items.append(
            f"- **Analogy check-in:** Focus on how the everyday analogy mirrors the core mechanism of {topic} without carrying over irrelevant details."
        )
        answer_key_items.append(
            f"- **Core principle check-in:** Check prerequisites, definitions, and boundary conditions before applying {topic}."
        )

    if v and v["kind"] in {"bisection", "simpson", "newton"}:
        ex = v["example"]
        if v["kind"] == "bisection":
            setup_facts = (
                f"Problem 1 (Core Walkthrough): find a root of $f(x)={ex['latex']}$ on $[{ex['a']:g},{ex['b']:g}]$ to within tolerance $10^{{-4}}$.\n"
                f"VERIFIED values: f({ex['a']:g}) = {v['fa']:.6f}, f({ex['b']:g}) = {v['fb']:.6f}."
            )
            intro = _section(
                system,
                f"""{ctx}
{setup_facts}
Write the SETUP and a clear step-by-step breakdown of the first 2 iterations using ONLY the verified values above,
plus a second quick contrast example showing what happens with a different interval or sign check, and ask one
Socratic question. Do NOT write a full iteration table.""",
                650,
                f,
                errors=errors,
            )
            outro = _section(
                system,
                f"""{ctx}
VERIFIED results: {v['iterations']} iterations, root ≈ {v['root']:.6f}, f(root) ≈ {v['residual']:.6f},
final interval half-width = {v['final_half_width']:.6f}, stopped because {v['stop_reason']}.
Write 3-4 sentences interpreting the table using ONLY these numbers, then ask one check-in question.""",
                500,
                f,
                errors=errors,
            )
            table_title = "Iteration table (computed and verified by code)"
        elif v["kind"] == "simpson":
            b_disp = ex.get("b_label") or f"{ex['b']:g}"
            setup_facts = (
                f"Problem: approximate $\\int_{{{ex['a']:g}}}^{{{b_disp}}} ({ex['latex']})\\,dx$ using Simpson's rule with $n={v['n_panels']}$ panels ($h={v['step_h']:.6f}$)."
            )
            intro = _section(
                system,
                f"""{ctx}
{setup_facts}
Write the SETUP and break down how step size $h$, subinterval nodes, and weights ($1, 4, 2, \\dots, 4, 1$) are formed,
plus a second quick example with a different panel count or interval, and ask one Socratic question. Do NOT write a table.""",
                650,
                f,
                errors=errors,
            )
            outro = _section(
                system,
                f"""{ctx}
VERIFIED results: n={v['n_panels']} panels, approximation ≈ {v['approx']:.6f}, exact ≈ {v['exact']:.6f}, abs error = {v['abs_err']:.2e}.
Write 3-4 sentences interpreting the table and comparing approximation vs exact value, then ask one check-in question.""",
                500,
                f,
                errors=errors,
            )
            table_title = "Simpson quadrature table (computed and verified by code)"
        else:
            setup_facts = (
                f"Problem: find a root of $f(x)={ex['latex']}$ using Newton's method with $x_0={ex['x0']:g}.\n"
                f"VERIFIED: f'(x) = {ex['deriv_latex']}."
            )
            intro = _section(
                system,
                f"""{ctx}
{setup_facts}
Write the SETUP and break down step 0 and step 1 clearly (evaluating $f$, $f'$, and the tangent update), plus a second
example showing how a poor starting point or near-zero derivative affects the step, and ask one Socratic question. Do NOT write a table.""",
                650,
                f,
                errors=errors,
            )
            outro = _section(
                system,
                f"""{ctx}
VERIFIED results: {v['iterations']} iterations, root ≈ {v['root']:.8f}, f(root) ≈ {v['residual']:.2e}.
Write 3-4 sentences interpreting the table using ONLY these numbers, then ask one check-in question.""",
                500,
                f,
                errors=errors,
            )
            table_title = "Iteration table (computed and verified by code)"
        body = "\n\n".join(x for x in [intro, f"**{table_title}**\n\n{v['table_md']}", outro] if x)
        add("Worked examples", body)
    else:
        add(
            "Worked examples",
            _section(
                system,
                f"""{ctx}
{typo_rule}
Provide **TWO** complete, concrete worked examples for {topic} tailored to {subject or 'the discipline'} and {education_level}:
- **Example 1 (Foundational Walkthrough):** A clear, standard case with real numbers or a real case. Number each step (1, 2, 3, ...), show the exact working/values, and explain *why* each step is done.
- **Example 2 (Applied or Edge-Case Walkthrough):** A slightly richer or boundary/pitfall case on {topic}. Number each step clearly and explain how it differs from Example 1.
End with a concise one-sentence takeaway.
{retrieved[:1200]}""",
                1800,
                errors=errors,
            ),
        )

    # Call 3 of 3: mistakes + recap + practice (one call instead of two).
    wrap = _section(
        system.replace("Write ONLY the requested section body (no section heading", "Write ONLY the requested sections (use exactly the ## headings given"),
        f"""{ctx}
{typo_rule}
Write these two sections, each starting with the exact Markdown heading shown:

## Common mistakes & quick recap
4-5 bullets "Common mistake: ... -> Fix: ..." each with a brief concrete example for {topic}, then a 3-5 bullet quick recap.

## Practice questions
3 practice questions on {topic} of increasing difficulty (basic concept, step-by-step application, tricky/edge case),
each followed by a one-line hint starting with "*Hint:*". Do not give final answers.""",
        1300,
        errors=errors,
    )
    if wrap.strip():
        parts.append(wrap.strip())
    if v and v["kind"] in {"bisection", "simpson", "newton"}:
        try:
            add(
                "Computation practice (answers verified by code)",
                _practice_from_code(v["kind"], v["example"]["expr"]),
            )
        except Exception:
            pass

    # Only add the canned answer key when the AI actually produced lesson content.
    # Before, this key was ALWAYS added, so a lesson where every AI call failed came back
    # as just the answer key and the error was never shown.
    if not core.strip() and not wrap.strip() and not any(p.startswith("## Worked examples") for p in parts):
        reason = errors[-1] if errors else "unknown error"
        raise RuntimeError(f"The AI could not build this lesson. {reason}")
    # The old canned "Check-in answer key" (same two generic lines for every topic) was removed:
    # it added nothing and made failed lessons look like real ones.
    return "\n\n".join(parts)


_FUNC_HINT = re.compile(r"(f\s*\(\s*x\s*\)|x\s*(\^|\*\*|\u00b2|\u00b3)|\b(sin|cos|tan|exp|ln|sqrt)\s*\()", re.I)
_TASK_WORDS = re.compile(
    r"\b(example|problem|solve|compute|calculate|iterat\w*|root of|integrat\w*|simpson|work through|try|practice|another|different|new|step)\b",
    re.I,
)


def _method_of(topic, question):
    t = f"{topic} {question}".lower()
    if "bisection" in t:
        return "bisection"
    if "newton" in t and "law" not in t:
        return "newton"
    if "integration" in t or "simpson" in t or "integral" in t:
        return "simpson"
    return None


def _task_from_question(method, question):
    try:
        raw = ask(
            [
                {
                    "role": "system",
                    "content": "Extract a numerical-methods task from a student's message. Return JSON only: "
                    '{"expr":"python-style expression in x using ** for powers and * for products, or empty string",'
                    '"a":number or null,"b":number or null,"x0":number or null,"n_panels":int or null}. Do NOT solve anything.',
                },
                {"role": "user", "content": question[:600]},
            ],
            temperature=0,
            max_tokens=140,
        )
        d = _json(raw)
        expr = str(d.get("expr") or "").strip()
        if not expr:
            return None, ""
        f = compile_expr(expr)
        if method == "bisection":
            if d.get("a") is None or d.get("b") is None:
                return None, ""
            a, b = float(d["a"]), float(d["b"])
            if a >= b:
                return None, ""
            fa, fb = f(a), f(b)
            if fa * fb >= 0:
                return None, (
                    f"For the student's function, f({a:g}) = {fa:.6f} and f({b:g}) = {fb:.6f}. "
                    "These do NOT have strictly opposite signs, so bisection cannot start on this interval."
                )
            return custom_example(expr, a=a, b=b), ""
        if method == "simpson":
            if d.get("a") is None or d.get("b") is None:
                return None, ""
            a, b = float(d["a"]), float(d["b"])
            if a >= b:
                return None, ""
            n_p = int(d.get("n_panels") or 6)
            if n_p < 2 or n_p % 2 != 0:
                n_p = 6
            return {"expr": expr.replace("^", "**"), "latex": expr.replace("**", "^"), "a": a, "b": b, "n_panels": n_p}, ""
        if d.get("x0") is None:
            return None, ""
        x0 = float(d["x0"])
        if abs(numeric_derivative(f)(x0)) < 1e-9:
            return None, f"For the student's function, f'({x0:g}) is 0, so the Newton step is undefined from this start."
        return custom_example(expr, x0=x0), ""
    except Exception:
        return None, ""


def _numeric_support(topic, question, history, homework):
    method = _method_of(topic, question)
    if not method:
        return "", "", None
    ex, note = (None, "")
    if _FUNC_HINT.search(question):
        ex, note = _task_from_question(method, question)
    if note:
        return f"VERIFIED CHECK (computed by code): {note} Explain this Socratically and do not invent other numbers.", "", None
    if ex is None:
        if not _TASK_WORDS.search(question):
            return "", "", None
        avoid = " ".join(str(m.get("content", "")) for m in history[-8:]) + " " + question
        ex = pick_example_avoiding(avoid, salt=len(history))

    f = compile_expr(ex["expr"])
    if method == "bisection":
        a, b = ex["a"], ex["b"]
        rows = bisection_table(f, a, b, tol=1e-4)
        r0 = rows[0]
        head = (
            f"Problem: f(x) = {ex['latex']} on [{a:g}, {b:g}], tolerance 1e-4. "
            f"VERIFIED: f({a:g}) = {f(a):.6f}, f({b:g}) = {f(b):.6f}. "
            f"Iteration 0: c = {r0['c']:.6f}, f(c) = {r0['fc']:.6f}."
        )
        table = bisection_markdown(rows, max_rows=6)
        if homework:
            extra = (
                "VERIFIED COMPUTATION (computed by code; never change these numbers). HOMEWORK MODE: reveal ONLY the setup "
                f"check and iteration 0. {head} Do NOT reveal the final root, the iteration count or later iterations. "
                "Ask the student to carry out iteration 1 themselves."
            )
            return extra, "", f
        r1 = rows[1] if len(rows) > 1 else r0
        last = rows[-1]
        extra = (
            "VERIFIED COMPUTATION (computed by code; trust it and never recompute or alter any number). "
            f"{head} Iteration 1: c = {r1['c']:.6f}, f(c) = {r1['fc']:.6f}. "
            f"Final: {len(rows)} iterations, root approx {last['c']:.6f}. "
            "Break down iteration 0 and iteration 1 step by step using ONLY these numbers, mention the final approximation, "
            "and ask ONE Socratic question. Do NOT write a table - the app appends the full table."
        )
        md = f"**Verified computation for $f(x)={ex['latex']}$ on $[{a:g},{b:g}]$**\n\n{table}"
        return extra, md, f

    if method == "simpson":
        a, b = float(ex.get("a", 0.0)), float(ex.get("b", 2.0))
        n_p = int(ex.get("n_panels", 6))
        rows = simpson_table(f, a, b, n_panels=n_p)
        approx = simpson_approx(rows, a, b, n_p)
        extra = (
            f"VERIFIED SIMPSON COMPUTATION: integral of {ex['latex']} on [{a:g}, {b:g}] with n={n_p} panels "
            f"gives approx {approx:.6f}. Break down the steps clearly and ask ONE Socratic question. Do NOT write a table."
        )
        md = f"**Verified Simpson table for $f(x)={ex['latex']}$ on $[{a:g},{b:g}]$ ($n={n_p}$)**\n\n{simpson_markdown(rows)}"
        return extra, md, f

    df = compile_expr(ex["deriv"]) if ex.get("deriv") else numeric_derivative(f)
    rows = newton_table(f, df, ex["x0"])
    r0 = rows[0]
    head = (
        f"Problem: f(x) = {ex['latex']}, start x0 = {ex['x0']:g}. VERIFIED step 0: f(x0) = {r0['fx']:.6f}, "
        f"f'(x0) = {r0['dfx']:.6f}, x1 = {r0['x_next']:.6f}."
    )
    if homework:
        extra = (
            "VERIFIED COMPUTATION (computed by code; never change these numbers). HOMEWORK MODE: reveal ONLY step 0. "
            f"{head} Do NOT reveal later steps or the final root. Ask the student to compute x2 themselves."
        )
        return extra, "", f
    last = rows[-1]
    extra = (
        "VERIFIED COMPUTATION (computed by code; trust it and never recompute or alter any number). "
        f"{head} Final: {len(rows)} iterations, root approx {last['x_next']:.8f}. "
        "Break down step 0 clearly using ONLY these numbers, mention the final approximation, ask ONE Socratic question. "
        "Do NOT write a table - the app appends it."
    )
    md = f"**Verified computation for $f(x)={ex['latex']}$, $x_0={ex['x0']:g}$**\n\n{newton_markdown(rows, max_rows=6)}"
    return extra, md, f


def followup(
    topic,
    notes,
    history,
    question,
    subject="",
    education_level="Not specified",
    teaching_style="Adaptive (Socratic by default)",
    learner_context="",
    homework_mode=None,
):
    material = _rank_chunks(topic, notes, limit=4)
    if homework_mode is None:
        homework_mode = "ANTI-CHEATING" in (learner_context or "")
    try:
        extra, append_md, f = _numeric_support(topic, question, history, bool(homework_mode))
    except Exception:
        extra, append_md, f = "", "", None

    system = f"""You are StudyPilot, a patient cross-disciplinary tutor. Subject: {subject or 'infer from context'}. Learner level: {education_level}. Topic: {topic}. Style: {teaching_style}. {learner_context}
{MATH_STYLE_RULES}
{ACCURACY_GUARDRAIL}
{extra}
STUDENT MATERIAL:
{material[:4000]}"""
    messages = [{"role": "system", "content": system}]
    messages.extend(history[-8:])
    messages.append({"role": "user", "content": question})

    reply = fix_dangling_math(ask_complete(messages, max_tokens=1600, max_continuations=1))
    if f is not None:
        reply = "\n".join(ln for ln in reply.split("\n") if not find_wrong_claims(ln, f))
    if append_md:
        reply = reply.rstrip() + "\n\n" + append_md
    return reply


def make_quiz(topic, notes, count=10, difficulty="Mixed", subject="", education_level="Not specified"):
    raw = ask(
        [
            {
                "role": "system",
                "content": f"Create multiple-choice questions across disciplines. Return valid JSON only.\n\n{JSON_MATH_RULES}\n\n{ACCURACY_GUARDRAIL}",
            },
            {
                "role": "user",
                "content": f"""Create {count} multiple-choice questions on "{topic}" ({subject}, {education_level}, {difficulty}).
Return {{"questions":[{{"question":"...","options":["A...","B...","C...","D..."],"answer":0,"explanation":"..."}}]}}.
MATERIAL:
{_rank_chunks(topic, notes, 4)[:4000]}""",
            },
        ],
        max_tokens=2200,
    )
    return _json(raw)["questions"][:count]


def make_flashcards(topic, notes, count=12, subject="", education_level="Not specified"):
    raw = ask(
        [
            {
                "role": "system",
                "content": f"Create active-recall flashcards across disciplines. Return valid JSON only.\n\n{JSON_MATH_RULES}\n\n{ACCURACY_GUARDRAIL}",
            },
            {
                "role": "user",
                "content": f"""Create {count} flashcards for "{topic}" ({subject}, {education_level}).
Return {{"cards":[{{"front":"...","back":"..."}}]}}.
MATERIAL:
{_rank_chunks(topic, notes, 4)[:4000]}""",
            },
        ],
        max_tokens=1800,
    )
    return _json(raw)["cards"][:count]


def exam_plan(topic, notes, subject="", education_level="Not specified"):
    return ask(
        [
            {
                "role": "system",
                "content": f"You are an examination preparation coach across all subjects.\n\n{MATH_STYLE_RULES}\n\n{ACCURACY_GUARDRAIL}",
            },
            {
                "role": "user",
                "content": f"""Build a concise exam revision guide with worked examples and step breakdowns for "{topic}" ({subject}, {education_level}).
MATERIAL:
{_rank_chunks(topic, notes, 4)[:4000]}""",
            },
        ],
        max_tokens=2000,
    )


def _json_call(system, user, max_tokens=1600, tries=2):
    for _ in range(tries):
        try:
            return _json(
                ask(
                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    temperature=0.3,
                    max_tokens=max_tokens,
                )
            )
        except Exception:
            time.sleep(1.0)
    return None


def _clean_mcq(item):
    if not isinstance(item, dict):
        return None
    q = str(item.get("q") or item.get("question") or item.get("prompt") or "").strip()
    raw_opts = item.get("options")
    if not q or not isinstance(raw_opts, list):
        return None
    opts = [re.sub(r"^\(?[A-Da-d][\).:]\s+", "", str(o).strip()) for o in raw_opts]
    try:
        correct = int(item.get("correct", item.get("answer", -1)))
    except Exception:
        return None
    if len(opts) < 2 or not (0 <= correct < len(opts)) or any(not o for o in opts):
        return None
    if len({o.lower() for o in opts}) != len(opts):
        return None
    keep = [correct] + [i for i in range(len(opts)) if i != correct][:3]
    random.shuffle(keep)
    return {
        "q": q,
        "options": [opts[i] for i in keep],
        "correct": keep.index(correct),
        "explain": str(item.get("explain") or item.get("explanation") or "").strip(),
        "misconceptionTag": str(item.get("misconception_tag") or "Conceptual slip").strip(),
        "misconceptionDetail": str(
            item.get("misconception_detail") or "Re-check the condition before applying the concept."
        ).strip(),
    }


_STAGES = [
    "Stage 1 (Nudge): ",
    "Stage 2 (Stronger Hint): ",
    "Stage 3 (Similar Worked Example): ",
    "Stage 4 (Full Solution): ",
]


def make_topic_pack(topic, subject="General", education_level="University / College", notes=""):
    material = _rank_chunks(topic, notes, limit=3)[:2000]
    base = f'Topic: "{topic}". Subject: {subject}. Learner level: {education_level}.'
    system = (
        "You write precise, fair teaching assessments for any academic topic. Return valid JSON only.\n\n"
        f"{JSON_MATH_RULES}\n\n{ACCURACY_GUARDRAIL}"
    )
    pack = {"topic": topic}
    blueprint = {}

    a = _json_call(
        system,
        f"""{base}
Create:
1. "diagnostic": 3 conceptual multiple-choice questions (3 options each) checking PREREQUISITE understanding for "{topic}".
2. "practice": ONE multiple-choice question (3 options) on a key principle, trade-off, or step in "{topic}", plus "hints": 4 strings - Stage 1 a gentle nudge; Stage 2 a stronger hint; Stage 3 a brief worked mini-example; Stage 4 the complete step-by-step solution leading to the right answer.
3. "transfer": ONE multiple-choice question (3 options) applying "{topic}" in a NEW scenario.
Every question needs "q", "options", "correct" (0-based index), "misconception_tag" (3-6 words), "misconception_detail" (one sentence), and "explain" (brief step-by-step explanation). Do not prefix options with letters.
Return {{"diagnostic":[...],"practice":{{...,"hints":[...]}},"transfer":{{...}}}}
{material}""",
        2200,
    )
    if isinstance(a, dict):
        diag = [x for x in (_clean_mcq(i) for i in a.get("diagnostic", []) if isinstance(i, dict)) if x]
        if len(diag) >= 2:
            blueprint["diagnostic"] = diag
        pr_raw = a.get("practice") if isinstance(a.get("practice"), dict) else {}
        pr = _clean_mcq(pr_raw)
        hints = [str(h).strip() for h in (pr_raw.get("hints") or []) if str(h).strip()]
        if pr and len(hints) >= 4:
            hints = [h if h.lower().startswith("stage") else _STAGES[i] + h for i, h in enumerate(hints[:4])]
            pr["hints"] = hints
            blueprint["practice"] = pr
            blueprint["hintLadder"] = hints
        tr = _clean_mcq(a.get("transfer"))
        if tr:
            blueprint["transferQuestion"] = {
                "prompt": tr["q"],
                "options": tr["options"],
                "correct": tr["correct"],
                "misconceptionTag": tr["misconceptionTag"],
                "misconceptionDetail": tr["misconceptionDetail"],
                "explain": tr["explain"] or "Checking assumptions and each step keeps your reasoning sound.",
            }
    if blueprint:
        pack["blueprint"] = blueprint

    b = _json_call(
        system,
        f"""{base}
Create 5 multiple-choice quiz questions (4 options each) of mixed difficulty on "{topic}": definitions, mechanisms, step-by-step solving, and common pitfalls.
Each: "q", "options", "correct" (0-based), "explain" (step-by-step reason why the answer is right). Do not prefix options with letters.
Return {{"quiz":[...]}}
{material}""",
        1800,
    )
    quiz = []
    if isinstance(b, dict):
        quiz = [x for x in (_clean_mcq(i) for i in b.get("quiz", []) if isinstance(i, dict)) if x]
    try:
        cq = _clean_mcq(computed_quiz_question(topic) or {})
        if cq:
            quiz.insert(random.randint(0, len(quiz)), cq)
    except Exception:
        pass
    if quiz:
        pack["quiz"] = [{"q": x["q"], "options": x["options"], "correct": x["correct"], "explain": x["explain"]} for x in quiz]

    worked_code = None
    try:
        worked_code = verified_worked_examples(topic)
    except Exception:
        worked_code = None
    want_worked = (
        ""
        if worked_code
        else (
            ' and "worked_examples": 3 distinct items {"title","steps":[4-5 detailed step-by-step lines showing what is done, '
            f'how it is solved, and why for "{topic}" in {subject}],"takeaway"}}'
        )
    )
    c = _json_call(
        system,
        f"""{base}
Create "flashcards": 8 active-recall items (including concrete mini-examples) {{"front","back"}} for "{topic}", "cram": 5 exam-cram items {{"title":"short rule or key point","takeaway":"one clear sentence with a brief example"}}{want_worked}.
Return {{"flashcards":[...],"cram":[...]{',"worked_examples":[...]' if want_worked else ''}}}
{material}""",
        2300,
    )
    if isinstance(c, dict):
        cards = [
            {"front": str(x.get("front", "")).strip(), "back": str(x.get("back", "")).strip()}
            for x in c.get("flashcards", [])
            if isinstance(x, dict) and str(x.get("front", "")).strip() and str(x.get("back", "")).strip()
        ]
        if len(cards) >= 3:
            pack["flashcards"] = cards
        cram = [
            {"title": str(x.get("title", "")).strip(), "takeaway": str(x.get("takeaway", "")).strip()}
            for x in c.get("cram", [])
            if isinstance(x, dict) and str(x.get("title", "")).strip() and str(x.get("takeaway", "")).strip()
        ]
        if len(cram) >= 3:
            pack["cram"] = cram
        if not worked_code:
            we = []
            for x in c.get("worked_examples", []) or []:
                steps = [str(st).strip() for st in (x.get("steps") or []) if str(st).strip()] if isinstance(x, dict) else []
                if isinstance(x, dict) and str(x.get("title", "")).strip() and len(steps) >= 2:
                    we.append(
                        {
                            "title": str(x["title"]).strip(),
                            "steps": steps,
                            "takeaway": str(x.get("takeaway", "")).strip() or "Check each step against the core principles.",
                        }
                    )
            if we:
                pack["workedExamples"] = we
    if worked_code:
        pack["workedExamples"] = worked_code

    pack["verified"] = bool(worked_code)
    return pack


def build_learning_path(goal, subject, education_level, curriculum, diagnostic_context=""):
    raw = ask(
        [
            {"role": "system", "content": f"You are StudyPilot's learning architect. Return valid JSON only.\n\n{JSON_MATH_RULES}"},
            {
                "role": "user",
                "content": f"""Build a learning pathway for Goal: {goal}, Subject: {subject}, Level: {education_level}, Curriculum: {curriculum}. {diagnostic_context}
Return {{"title":"...","description":"...","estimated_hours":20,"starting_level":"...","milestones":[{{"title":"...","why_it_matters":"...","prerequisites":["..."],"learning_outcomes":["..."],"activities":["..."],"assessment":"...","order":1}}],"diagnostic_questions":[],"next_recommendation":"..."}}""",
            },
        ],
        temperature=0.25,
        max_tokens=2200,
    )
    data = _json(raw)
    if not isinstance(data.get("milestones"), list) or not data["milestones"]:
        raise ValueError("The learning architect returned an incomplete pathway. Please try again.")
    return data


def explain_three_levels(topic: str, subject: str = "General", education_level: str = "University / College", notes: str = "") -> dict:
    material = _rank_chunks(topic, notes, limit=3)[:2500]
    try:
        raw = ask(
            [
                {
                    "role": "system",
                    "content": f"You explain concepts across any subject at three distinct levels with concrete examples. Return valid JSON only.\n\n{JSON_MATH_RULES}\n\n{ACCURACY_GUARDRAIL}",
                },
                {
                    "role": "user",
                    "content": f"""Explain "{topic}" ({subject}, {education_level}) in three distinct modes:
1. "analogy": Everyday plain-language intuition/analogy with a concrete example.
2. "formal": Clear, accurate domain definition, core principles/assumptions, and key terms with an example.
3. "worked_example": A complete step-by-step worked example with clear breakdown of each step and why it works.

Return ONLY JSON: {{"analogy":"...","formal":"...","worked_example":"..."}}
MATERIAL:
{material}""",
                },
            ],
            temperature=0.3,
            max_tokens=1650,
        )
        data = _json(raw)
        return {
            "analogy": str(data.get("analogy", "")),
            "formal": str(data.get("formal", "")),
            "worked_example": str(data.get("worked_example", "")),
        }
    except Exception:
        return {
            "analogy": f"Think of {topic} by starting with a familiar real-world comparison and concrete example, then mapping each part to how {topic} actually works.",
            "formal": f"**Core Definition ({topic}):** Identify the key concepts, relationships, and conditions that govern {topic} in {subject}.",
            "worked_example": f"1. State the problem and given values for {topic}.\n2. Apply the core rule step by step and show intermediate results.\n3. Check the result against assumptions and edge cases.",
        }


def diagnose_misconception(topic: str, question: str, student_answer: str, expected_answer: str = "") -> dict:
    try:
        raw = ask(
            [
                {
                    "role": "system",
                    "content": f"You are an expert cognitive diagnostic tutor across all subjects. Return valid JSON only.\n\n{JSON_MATH_RULES}",
                },
                {
                    "role": "user",
                    "content": f"""A student answered a question on "{topic}" incorrectly.
Question: {question}
Student's Answer: {student_answer}
Expected / Correct Idea: {expected_answer}

Diagnose the specific underlying misconception, give a brief concrete contrast example, and provide a Socratic hint (do NOT give away the full solution).
Return ONLY JSON: {{"misconception_tag":"short 3-6 word label","explanation":"why this belief fails with a brief example","socratic_nudge":"one guiding question"}}""",
                },
            ],
            temperature=0.25,
            max_tokens=550,
        )
        data = _json(raw)
        return {
            "misconception_tag": str(data.get("misconception_tag", "Conceptual gap")),
            "explanation": str(data.get("explanation", "Check the underlying principle before concluding.")),
            "socratic_nudge": str(data.get("socratic_nudge", "What key idea or condition should we check first?")),
        }
    except Exception:
        return {
            "misconception_tag": f"{topic} conceptual gap",
            "explanation": "Review the core definitions and assumptions before choosing an answer.",
            "socratic_nudge": "Which foundational idea of this topic applies most directly here?",
        }


def evaluate_teachback_explanation(topic: str, student_text: str, notes: str = "") -> dict:
    cleaned = (student_text or "").strip()
    if len(cleaned) < 15:
        return {
            "accuracy": 25,
            "completeness": 20,
            "misconception_tag": "Too brief to verify",
            "feedback": "Write 2–3 full sentences explaining *how* the concept works, include a concrete example, and note one edge case or limitation.",
            "follow_up_question": f"In your own words, what is a concrete example of {topic} and what should we check first?",
        }

    try:
        material = _rank_chunks(topic, notes, limit=2)[:2000]
        raw = ask(
            [
                {
                    "role": "system",
                    "content": f"You evaluate student teach-back explanations strictly and empathetically across any subject. Return valid JSON only.\n\n{JSON_MATH_RULES}",
                },
                {
                    "role": "user",
                    "content": f"""Evaluate this student's teach-back explanation of "{topic}".
Student explanation: {cleaned}
Reference material: {material}

Score accuracy (0-100) and completeness (0-100), detect any misconception tag (or "None"), give constructive feedback with a concrete example if helpful, and ask ONE Socratic follow-up question.
Return ONLY JSON: {{"accuracy":80,"completeness":75,"misconception_tag":"None","feedback":"...","follow_up_question":"..."}}""",
                },
            ],
            temperature=0.25,
            max_tokens=600,
        )
        parsed = _json(raw)
        return {
            "accuracy": max(0, min(100, int(parsed.get("accuracy", 75)))),
            "completeness": max(0, min(100, int(parsed.get("completeness", 70)))),
            "misconception_tag": str(parsed.get("misconception_tag", "None")),
            "feedback": str(parsed.get("feedback", "")),
            "follow_up_question": str(parsed.get("follow_up_question", "")),
        }
    except Exception:
        raise RuntimeError("Could not grade the explanation right now.")

def provider_status() -> dict:
    """Tiny test call to every configured model, so the owner can see at a glance what works right now."""
    out = {"groq": {}, "anthropic": {}, "groq_skipped_until": {}}
    ping = [{"role": "user", "content": "Reply with the single word: ok"}]
    now = time.time()
    for m, until in _GROQ_EXHAUSTED.items():
        if until > now:
            out["groq_skipped_until"][m] = f"{(until - now) / 60:.0f} more minutes (daily limit)"
    if GROQ_API_KEY:
        for m in [x for x in dict.fromkeys([GROQ_MODEL, GROQ_FALLBACK_MODEL, GROQ_FAST_MODEL]) if x]:
            try:
                text, _, _ = _call_groq(m, ping, 0, 200, 2000)
                out["groq"][m] = "working"
            except Exception as exc:
                out["groq"][m] = f"NOT working: {str(exc)[:300]}"
    else:
        out["groq"] = "GROQ_API_KEY is not set"
    if ANTHROPIC_API_KEY:
        left = anthropic_budget_left()
        out["anthropic"]["monthly_budget_usd"] = ANTHROPIC_MONTHLY_BUDGET_USD
        out["anthropic"]["spent_this_month_usd"] = round(ANTHROPIC_MONTHLY_BUDGET_USD - left, 4)
        try:
            _call_anthropic(ping, 0, 20, "main")
            out["anthropic"][ANTHROPIC_MODEL] = "working"
        except Exception as exc:
            out["anthropic"][ANTHROPIC_MODEL] = f"NOT working: {str(exc)[:300]}"
    else:
        out["anthropic"] = "ANTHROPIC_API_KEY is not set"
    return out