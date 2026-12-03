"""Long-form, source-backed lesson builder for StudyPilot.

`build_lesson_stream()` is a generator that yields small JSON-able events, so the
frontend can show a popup with facts and each finished section while the rest is written:

    {"type": "stage",    "stage": "research" | "facts" | "writing" | "done", "label": "..."}
    {"type": "topic",    "topic": "Taylor Series"}                 # spelling-corrected topic
    {"type": "research", "sources": [...], "videos": [...], "status": "ok"}
    {"type": "facts",    "facts": [{"title", "fact", "source"}]}
    {"type": "cached"}                                              # lesson came from the library
    {"type": "progress", "step": 3, "total": 9, "label": "Worked examples (easy to medium)"}
    {"type": "section",  "title": "...", "markdown": "## ...\n..."}
    {"type": "warning",  "detail": "..."}                           # one section failed, lesson continues
    {"type": "done",     "topic": "...", "sections": 9, "cached": false}
    {"type": "error",    "detail": "..."}                           # nothing could be written

Speed:
  * Lessons are saved in a shared library (SQLite). The next student who asks for the same
    topic, level and length gets it instantly, at zero AI cost.
  * After the first section, the remaining sections are written in parallel (LESSON_PARALLEL).
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor

from ai import (
    allow_thinking,
    ACCURACY_GUARDRAIL,
    JSON_MATH_RULES,
    MATH_STYLE_RULES,
    _json,
    _section,
    ask,
    ask_ex,
    compile_expr,
    llm_tier,
    new_lesson_budget,
    prefer_provider,
    run_with_budget,
)
from config import (
    GROQ_FAST_MODEL,
    CLAUDE_LESSON_PARTS,
    GROQ_FALLBACK_MODEL,
    GROQ_MODEL,
    LESSON_CACHE_DAYS,
    LESSON_CLAUDE_CAP_USD,
    LESSON_PARALLEL,
)
from db import get_cached_lesson, save_cached_lesson
from checker import check_examples, replace_examples
from numerics import build_verified_example

try:
    from research import gather_topic_research, public_sources, public_videos, research_context
except Exception as exc:  # pragma: no cover
    logging.getLogger("studypilot.lesson").error("research module failed to import: %s", exc)
    gather_topic_research = None
    research_context = lambda sources, limit=6000, videos=None: ""  # noqa: E731
    public_sources = lambda s: s  # noqa: E731
    public_videos = lambda v: v  # noqa: E731

log = logging.getLogger("studypilot.lesson")

# ---------------------------------------------------------------------------
# How StudyPilot must teach (applies to every section of every lesson)
# ---------------------------------------------------------------------------
TEACHING_RULES = """HOW TO TEACH (the most important rules):
1. Concrete before abstract. Before any general formula or rule, show a small, real example with actual numbers,
   words or code that a student can follow by hand. Then show how the general rule comes from that example.
2. Never leave a symbol unexplained. The first time any symbol, term or piece of notation appears, say in plain
   words what it means right there. After every displayed formula add a line starting "**In words:**" that reads
   the formula out as a sentence.
3. Short sentences, one idea per paragraph. Define every technical word the first time you use it.
4. Worked examples NEVER skip steps. Show every intermediate value and every small calculation on its own line,
   e.g. "$3 \\times 4 = 12$, then $12 + 5 = 17$". After each step write "*Why:*" with the reason.
5. Talk to the student like a patient teacher sitting beside them ("Notice that...", "Let us check...").
6. Prefer examples from everyday life and from Nigerian/African contexts where natural (markets, naira, transport,
   farming, football, phone data), but keep them accurate.
7. Match the learner level: for JSS/SSS use simpler words and smaller numbers; for university go deeper but still
   explain every step.
8. Keep every worked example SHORT ENOUGH TO FINISH: at most 8 steps. Never write more than 5 rounds/rows of a
   repeated process by hand: after a few rounds write "Repeating the same steps…" and jump to the final values.
   Never repeat the same line. Round numbers to at most 6 decimal places. Finish every example you start.
9. Add short callout lines where they help (each on its own line, at most 2-3 per section):
   "> 💡 **Key idea:** …", "> ⚠️ **Watch out:** …", "> 🎯 **Exam tip:** …", "> 🌍 **Real life:** …".
10. Every example must REALLY USE the method. Choose numbers where the method's starting conditions hold and the
   answer is NOT already one of the starting values (e.g. for root-finding, no endpoint may already be a root, and the
   two ends must have opposite signs). Never write "this does not satisfy the condition but we continue anyway".
11. Do arithmetic slowly and check it: after each calculated value, re-substitute it once. If a number in the
   teacher's blueprint is given, copy it exactly instead of recalculating it differently. Use $$ … $$ or $ … $ for
   maths, never \\[ … \\] or \\( … \\)."""

SECTION_SYSTEM = (
    "You are StudyPilot, a warm, precise tutor who writes clear lesson notes a student can print and study from. "
    "Write ONLY the sections requested, each starting with the exact '## ' heading given. No preamble, no sign-off.\n\n"
    + TEACHING_RULES
    + "\n\nSOURCE RULES: You get numbered research notes ([1], [2] = web pages, [V1], [V2] = videos). Use them to "
    "stay accurate. When a sentence relies on a specific note, cite it like [2] or [V1]. Paraphrase in your own "
    "words; never copy sentences. If the notes do not cover something, teach it from standard knowledge without a "
    "citation. Never invent a citation number that is not listed.\n\n"
    + MATH_STYLE_RULES
    + "\n- For code, use fenced blocks: ```python ... ``` (one block per program).\n\n"
    + ACCURACY_GUARDRAIL
)

EXAMPLE_FORMAT = """Format EVERY worked example exactly like this:
### Example N — short title (Easy / Medium / Exam-style)
**Problem:** the full question.
**What we know:** … **What we want:** …
**Step 1 — what we are doing:** one sentence, then the working on its own lines with every intermediate value.
*Why:* the reason for this step.
(continue Step 2, Step 3, … — never jump over arithmetic or reasoning)
**Answer:** the final result.
**Check:** a quick way to confirm the answer is right.
**What this example teaches:** one sentence."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def normalize_topic(topic: str, subject: str = "") -> str:
    """Fix spelling ('Tayolr series' -> 'Taylor Series'). Keeps the student's words on ANY doubt:
    a cut-off reply, an empty reply, or a "correction" that is not close to what they typed."""
    raw = (topic or "").strip()
    if not raw:
        return raw
    try:
        with llm_tier("fast"):
            fixed, reason, _ = ask_ex(
                [
                    {
                        "role": "system",
                        "content": "You correct the spelling of study topics typed by students. Reply with the corrected "
                        "topic name ONLY, in Title Case, no quotes, no explanation. Keep the meaning: complete obvious "
                        "abbreviations of academic topics (e.g. 'bisection' -> 'Bisection Method') but never change the "
                        "topic into a different one. If it is already correct, repeat it exactly.",
                    },
                    {"role": "user", "content": f"Subject: {subject or 'any'}\nTopic: {raw}"},
                ],
                temperature=0,
                max_tokens=400,  # reasoning models spend tokens "thinking" before answering
            )
        if reason == "length":
            log.warning("Topic fix was cut off (%r); keeping %r", fixed, raw)
            return raw
        fixed = (fixed or "").strip().strip("\"'“”.").split("\n")[0].strip()
        fixed = re.sub(r"^(topic|corrected topic)\s*:\s*", "", fixed, flags=re.I)
        if not (2 <= len(fixed) <= max(80, len(raw) + 25)):
            return raw
        # The correction must still look like what the student typed (same words, maybe fixed/extended).
        a, b = raw.lower(), fixed.lower()
        similar = difflib.SequenceMatcher(None, a, b).ratio() >= 0.6 or a in b or all(
            any(difflib.SequenceMatcher(None, w, v).ratio() >= 0.75 for v in b.split()) for w in a.split()
        )
        if similar and len(fixed) >= len(raw) * 0.6:
            return fixed
        log.warning("Rejected topic 'correction' %r for %r", fixed, raw)
    except Exception as exc:
        log.warning("Topic normalisation skipped: %s", exc)
    return raw


def subject_family(subject: str, topic: str) -> str:
    """Pick a lesson style: 'quant' (maths/science), 'language', 'code' (programming & data science), 'general'."""
    s = f"{subject} {topic}".lower()
    if re.search(r"\b(english|grammar|essay|comprehension|literature|poem|poetry|novel|prose|drama|tense|vocabulary|"
                 r"figures? of speech|concord|summary writing|letter writing|oral english|phonetics|idioms?|french|yoruba|igbo|hausa)\b", s):
        return "language"
    if re.search(r"\b(python|programming|code|coding|javascript|java|sql|pandas|numpy|machine learning|data science|"
                 r"algorithm|data structure|computer science|html|css|recursion|neural network|deep learning)\b", s):
        return "code"
    if re.search(r"\b(math|mathematics|physics|chemistry|statistics|probability|calculus|algebra|series|equation|"
                 r"economics|accounting|engineering|integration|differentiation|matrix|vector|trigonometry|geometry|"
                 r"numerical|regression|stoichiometry|mole|kinematics|circuit|newton|raphson|bisection|secant|regula|falsi|"
                 r"false position|fixed[- ]point|interpolation|extrapolation|lagrange|runge|kutta|euler'?s? method|"
                 r"jacobi|gauss|seidel|lu decomposition|finite difference|quadrature|error analysis|convergence|"
                 r"simpson|trapezoid(al)?|iteration|iterative|roots?|derivatives?|integrals?|limits?|theorem|formulae?|"
                 r"logarithms?|indices|surds?|quadratic|polynomials?|fractions?|percentages?|ratio|proportion|"
                 r"simple interest|compound interest|taylor|maclaurin|fourier|laplace|eigen\w*|differential|"
                 r"binomial|permutations?|combinations?|sets?|variance|standard deviation|mean|median|"
                 r"force|motion|momentum|velocity|acceleration|energy|work done|power|pressure|density|ohm|"
                 r"current|voltage|resistance|waves?|optics|gas laws?|titration|ph|equilibrium|thermodynamics|"
                 r"elasticity|moments?|projectile|gravitation|half[- ]life|radioactivity|supply and demand|elasticity of demand)\b", s):
        return "quant"
    return "general"


SUBJECTS = [
    "Mathematics", "Further Mathematics", "Statistics", "Physics", "Chemistry", "Biology", "Agricultural Science",
    "Geography", "Economics", "Accounting", "Commerce", "Business & Management", "Government", "History",
    "Literature in English", "English Language", "Christian Religious Studies", "Islamic Religious Studies",
    "Civic Education", "Computer Science", "Data Science", "Engineering", "Medicine & Health", "Law", "Psychology",
    "French", "Yoruba", "Igbo", "Hausa", "Fine Art", "Music", "General",
]
_STYLE_TO_FAMILY = {"calculation": "quant", "theory": "general", "language": "language", "code": "code"}


def route_topic(topic: str, subject_hint: str = "", education_level: str = "") -> dict:
    """Work out which subject ANY typed topic belongs to and how it should be taught.

    Returns {"subject": "Biology", "family": "general"}. family is the lesson style:
      quant    -> formulas, numbers and worked calculations (maths, physics, chemistry calculations, accounting…)
      general  -> explanation, processes, diagrams and essay answers (biology, history, government…)
      language -> rules with example sentences (English, French, Yoruba…)
      code     -> runnable code walkthroughs (programming, data science)
    One tiny call to the free fast model, cached for 90 days. If the AI is unavailable the keyword rules decide."""
    key = "route|" + re.sub(r"\s+", " ", (topic or "").strip().lower())
    try:
        hit = get_cached_lesson(key, 90)
        if hit and hit.get("subject"):
            return hit
    except Exception:
        pass
    fallback_family = subject_family(subject_hint, topic)
    result = {"subject": subject_hint if subject_hint and subject_hint != "General" else "General", "family": fallback_family}
    try:
        with llm_tier("fast"):
            raw, reason, _ = ask_ex(
                [
                    {
                        "role": "system",
                        "content": "You sort study topics for Nigerian students (JSS, SSS, WAEC, JAMB, university). "
                        "Reply with JSON only.",
                    },
                    {
                        "role": "user",
                        "content": f"""Topic typed by a student: "{topic}"
Subject the student had open (may be wrong or just 'General'): {subject_hint or 'General'}
Level: {education_level or 'not given'}

Which subject does this topic belong to, and how should it be taught?
- subject: exactly one of {', '.join(SUBJECTS)}
- style: "calculation" if understanding it needs formulas, numbers or worked calculations (e.g. Newton-Raphson,
  moles, Ohm's law, depreciation, elasticity of demand calculations); "theory" if it is mainly explanation,
  processes, diagrams or essays (e.g. photosynthesis, the French Revolution, federalism); "language" for grammar,
  writing, literature devices or a language; "code" for programming, software, data science with code.
Reply exactly: {{"subject": "...", "style": "..."}}""",
                    },
                ],
                temperature=0,
                max_tokens=400,
            )
        data = _json(raw) if reason != "length" else {}
        subj = next((x for x in SUBJECTS if x.lower() == str(data.get("subject", "")).strip().lower()), None)
        fam = _STYLE_TO_FAMILY.get(str(data.get("style", "")).strip().lower())
        if subj and fam:
            # Safety net: if the keyword rules clearly see maths/code/language but the model said "theory",
            # trust the keywords; a maths topic taught as an essay is the worst mistake we can make.
            if fam == "general" and fallback_family != "general":
                fam = fallback_family
            result = {"subject": subj, "family": fam}
            try:
                save_cached_lesson(key, topic, result)
            except Exception:
                pass
        else:
            log.warning("Topic router gave an unusable answer %r; using keywords", raw[:120])
    except Exception as exc:
        log.warning("Topic router unavailable (%s); using keywords", exc)
    return result


def make_topic_facts(topic: str, subject: str, sources: list, videos: list, count: int = 6) -> list:
    """Interesting, source-backed 'Did you know?' facts. Falls back to source sentences without the AI."""
    digest = research_context(sources, 4500, videos[:2])
    if digest.strip():
        try:
            with llm_tier("fast"):
                raw = ask(
                    [
                        {
                            "role": "system",
                            "content": "You write short, surprising, ACCURATE 'Did you know?' facts for students. "
                            "Use ONLY the research notes for names, dates and numbers. Follow the output format exactly.",
                        },
                        {
                            "role": "user",
                            "content": f"""Topic: {topic} ({subject}).
Write {count} facts a student would find interesting: history/origin (who, when, why it was needed), a surprising
property, real-world uses, a famous application, and one "mind-blowing" consequence. Each fact: 1-2 plain-language
sentences with NO math symbols or LaTeX, paraphrased, with a 2-5 word title and the number of the note it came from.
Write exactly one fact per line in this format (no other text):
Title | Fact sentence(s) | note number

RESEARCH NOTES:
{digest}""",
                        },
                    ],
                    temperature=0.4,
                    max_tokens=1500,
                )
            facts = []
            for line in (raw or "").splitlines():
                parts = [p.strip(" *-•\t") for p in line.split("|")]
                if len(parts) < 2 or len(parts[1]) < 25:
                    continue
                m = re.search(r"\d+", parts[2]) if len(parts) > 2 else None
                src = int(m.group()) if m else None
                facts.append(
                    {
                        "title": parts[0][:60] or "Did you know?",
                        "fact": parts[1],
                        "source": src if src and 1 <= src <= len(sources) else None,
                    }
                )
            if facts:
                return facts[:count]
        except Exception as exc:
            log.warning("AI facts failed, using source sentences: %s", exc)

    # Fallback without AI: only clean, fact-like sentences that mention the topic.
    words = [w for w in re.findall(r"[a-z]{4,}", topic.lower()) if w not in {"with", "from", "into", "method", "theory"}]
    picked, seen = [], set()
    for i, src in enumerate(sources, 1):
        text = re.sub(r"\b[A-Z][a-z]{2} \d{1,2}, \d{4}\s*·\s*", "", src.get("content", ""))  # drop "Nov 14, 2025 ·"
        for sent in re.split(r"(?<=[.!?])\s+", text):
            sent = " ".join(sent.split())
            low = sent.lower()
            if not (60 < len(sent) < 240) or "$" in sent or "\n" in sent or sent[0].islower():
                continue
            if re.match(r"(in addition|first|second|third|finally|also|however|next|then|now|here|this|these|that|it |for example|we |you |our )", low):
                continue
            if words and not any(w in low for w in words):
                continue
            if not re.search(r"\b(1[0-9]{3}|20[0-9]{2}|named after|discovered|invented|introduced|developed|used in|used to)\b", low):
                continue
            if low[:60] in seen:
                continue
            seen.add(low[:60])
            picked.append({"title": "Did you know?", "fact": sent, "source": i})
            break
        if len(picked) >= count:
            break
    return picked


def _safe_url(url: str) -> str:
    """Encode characters that would break a Markdown link, e.g. LibreTexts '.../Calculus_(OpenStax)/...'."""
    return (url or "").replace("(", "%28").replace(")", "%29").replace(" ", "%20")


def _safe_title(title: str) -> str:
    return (title or "").replace("[", "(").replace("]", ")")


def _references_markdown(sources: list, videos: list) -> str:
    """Built by code (never by the AI) so every link is real."""
    lines = ["## References & further study", ""]
    if sources:
        lines += ["**Reading (web sources used in this lesson)**", ""]
        for i, s in enumerate(sources, 1):
            lines.append(f"- [{i}] [{_safe_title(s.get('title') or s.get('url'))}]({_safe_url(s.get('url'))}) — {s.get('source', '')}")
        lines.append("")
    if videos:
        lines += ["**Videos to watch**", ""]
        for j, v in enumerate(videos, 1):
            dur = f" ({v['duration']})" if v.get("duration") else ""
            lines.append(f"- [V{j}] [{_safe_title(v.get('title') or 'YouTube video')}]({_safe_url(v.get('url'))}) — {v.get('channel', 'YouTube')}{dur}")
        lines.append("")
    if not sources and not videos:
        lines.append("No online sources could be reached while this lesson was built, so it was written from standard knowledge.")
    return "\n".join(lines)


def _facts_markdown(facts: list) -> str:
    if not facts:
        return ""
    rows = ["## Did you know? Key facts", ""]
    for f in facts:
        cite = f" [{f['source']}]" if f.get("source") else ""
        rows.append(f"- **{f['title']}:** {f['fact']}{cite}")
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# Lesson plans, one per kind of subject
# Each item: (progress label, prompt body, max_tokens, research: "full" | "short", tier: "main" | "fast")
# ---------------------------------------------------------------------------
def _intro_section(topic: str, subj: str) -> tuple:
    return (
        "Big picture",
        f"""## What is {topic}? The big picture
NO formulas or heavy notation in this section. 3-4 short paragraphs in everyday words: what {topic} is, the problem
it solves, a short story of who developed it and why (only names/dates from the notes, cited), and where students
meet it in {subj} and in real life.

## What you will learn
5-6 bullets starting "You will be able to …".

## An everyday way to picture it
One vivid analogy (4-5 sentences) and a tiny concrete example, then "*Think about it:* …" (one question, no answer).""",
        1300,
        "full",
        "main",
    )


def _plan(topic: str, subject: str, education_level: str, full: bool, family: str) -> list:
    subj = subject or "the subject"
    exam = "WAEC/NECO/JAMB-style" if re.search(r"jss|sss|waec|jamb|secondary", education_level, re.I) else "university test/exam-style"
    plan = [_intro_section(topic, subj)]

    if family == "quant":
        plan += [
            (
                "Intuition & formula decoder",
                f"""## Start with a real example (before any formula)
Take ONE small, concrete case of {topic} with simple numbers and work through it by hand in 4-6 tiny steps, showing
every calculation. Let the student SEE the pattern happening.

## Building the formula step by step
Now turn that example into the general rule. Introduce one symbol at a time ("we call this number $a$ …"), and show how
each piece of the formula matches a piece of the example above. Display the final formula, then "**In words:** …".

## Formula decoder
A Markdown table "| Symbol | Say it as | What it means | In our example |" covering EVERY symbol in the main
formula(s), so nothing on the page is mysterious. Then 2-3 sentences on when the formula can and cannot be used
(conditions), and "*Check-in:* …".

IMPORTANT: write ONLY these three sections and keep each focused. Do NOT write numbered worked examples here
(no "Example 1", "Example 2"): the worked examples come in a later section of the lesson.""",
                3800,
                "full",
                "main",
            ),
            (
                "Worked examples (easy → medium)",
                f"""## Worked examples, part 1: easy to medium
Three complete worked examples on {topic} ({education_level}), getting gradually harder: Example 1 (Easy), Example 2
(Easy-Medium), Example 3 (Medium). Use different functions/numbers/contexts in each.
{EXAMPLE_FORMAT}""",
                4500,
                "short",
                "main",
            ),
        ]
        if full:
            plan.append(
                (
                    "Worked examples (exam & real-world)",
                    f"""## Worked examples, part 2: exam-style and real life
Three more worked examples on {topic}, different from part 1: Example 4 — a typical {exam} question,
Example 5 — a real-world application (with units), Example 6 — a tricky case where students usually go wrong:
first show the tempting wrong working briefly and explain the error, then solve it correctly.
{EXAMPLE_FORMAT}""",
                    4500,
                    "short",
                    "main",
                )
            )
        plan.append(
            (
                "Method, mistakes & summary",
                f"""## The method as a checklist
A numbered list (5-7 steps) a student can follow for ANY {topic} problem; each step says what to do and why.

## Common mistakes and how to avoid them
5-6 items, each: "- **Mistake:** …" then "**Fix:** …" then "*Example:* …" (a concrete mini-example with numbers).

## Real-world uses
4 short bullets with concrete examples (cite notes where they support a claim).

## One-page summary
8-10 short revision bullets including the key formula(s), each with a plain-words meaning.""",
                2000,
                "short",
                "main",
            )
        )
    elif family == "language":
        plan += [
            (
                "The rules with examples",
                f"""## The rule(s) in plain words
Explain the rules of {topic} simply, one rule per ### subheading. Under each rule give 4-6 example sentences, with the
key word(s) in **bold** and a short note on why the sentence follows the rule.

## Right vs wrong
A Markdown table "| Wrong ❌ | Right ✅ | Why |" with 8-10 rows of very common errors students (especially Nigerian
students writing WAEC/JAMB English) make on {topic}.

## Key terms
A table "| Term | Meaning | Example |" for every grammatical/literary term used in this lesson.""",
                2600,
                "full",
                "main",
            ),
            (
                "Worked exam questions",
                f"""## Worked examples: answering exam questions step by step
Five {exam} questions on {topic} (objective, fill-in-the-gap, correct-the-error, rewrite/transform, and one short
writing/comprehension task). For each, show HOW to think: read the clue words, apply the rule, eliminate wrong
options one by one with a reason, give the answer, and a model answer for the writing task.
{EXAMPLE_FORMAT}""",
                3200,
                "short",
                "main",
            ),
            (
                "Exam tips, mistakes & summary",
                f"""## How {topic} is tested in exams
The usual question types, what examiners reward, and a 5-step approach.

## Common mistakes and how to avoid them
5-6 items: "- **Mistake:** …" / "**Fix:** …" / "*Example:* …".

## One-page summary
8-10 revision bullets with one example each.""",
                1800,
                "short",
                "main",
            ),
        ]
    elif family == "code":
        plan += [
            (
                "Ideas, terms & a hand-traced example",
                f"""## The key ideas in plain words
Explain how {topic} works conceptually, without code first. Use a step-by-step picture or story.

## Key terms
A table "| Term | Meaning | Tiny example |".

## Trace it by hand
Take one small input and trace {topic} by hand step by step in a table (variables and their values at each step),
so the student sees exactly what the computer does.""",
                2400,
                "full",
                "main",
            ),
            (
                "Code walkthroughs",
                f"""## Code walkthroughs
Three Python examples on {topic} (simple → realistic, e.g. a small data-science task with a list or pandas
DataFrame where it fits). For each: a short goal, the code in a ```python block with comments, then
"**Line by line:**" explaining every important line, then "**Output:**" in a ``` block with the exact output and
why it is produced. Keep each program under 25 lines and make sure it really runs.""",
                3200,
                "short",
                "main",
            ),
        ]
        if full:
            plan.append(
                (
                    "Worked problems",
                    f"""## Worked problems
Three problems on {topic}: one {exam} theory question, one "what does this code print / find the bug" question,
and one design/complexity question. Solve each step by step.
{EXAMPLE_FORMAT}""",
                    2800,
                    "short",
                    "main",
                )
            )
        plan.append(
            (
                "Mistakes & summary",
                f"""## Common mistakes and how to avoid them
5-6 items: "- **Mistake:** …" / "**Fix:** …" / "*Example:* …" (with a tiny code snippet where useful).

## One-page summary
8-10 revision bullets.""",
                1600,
                "short",
                "main",
            )
        )
    else:  # general: biology, history, government, economics theory, etc.
        plan += [
            (
                "Core ideas, step by step",
                f"""## Core ideas explained simply
Explain the main ideas of {topic} in plain words, one ### subheading per idea, each with a concrete example.

## Key terms
A table "| Term | Meaning | Example |".

## How it works, step by step
The process / sequence / cause-and-effect chain of {topic} as a numbered list, each step with "*Why:*" or
"*So what:*". Give names and dates ONLY if they appear in the research notes, each with its [n] citation;
otherwise leave dates out completely.""",
                2600,
                "full",
                "main",
            ),
            (
                "Worked exam questions",
                f"""## Worked examples: model answers
Four {exam} questions on {topic} (2 short-answer, 1 explain/describe, 1 essay-type). For each, show how to plan the
answer, then a model answer, then "**Marking points:**" listing what earns marks.
{EXAMPLE_FORMAT}""",
                3000,
                "short",
                "main",
            ),
            (
                "Mistakes, uses & summary",
                f"""## Common mistakes and how to avoid them
5 items: "- **Mistake:** …" / "**Fix:** …".

## Why it matters in real life
4 short bullets with concrete examples (cite notes where they support a claim).

## One-page summary
8-10 revision bullets.""",
                1700,
                "short",
                "main",
            ),
        ]

    n_q = 6 if full else 4
    plan.append(
        (
            "Practice & full solutions",
            f"""## Practice questions
{n_q} questions on {topic}, numbered, from easy to hard (include at least one {exam} question). Under each, a one-line
"*Hint:* …". No answers here.

## Full solutions
For EVERY question above (all {n_q} of them, none skipped), a complete step-by-step solution under a "### Solution N"
heading (numbered steps, every intermediate value or reason shown, "*Why:*" where useful) ending with "**Answer:** …".""",
            6500,
            "short",
            "main",
        )
    )
    if full:
        plan.append(
            (
                "What the sources & videos say",
                f"""## What the sources and videos say
For EACH numbered note ([1], [2], … and [V1], [V2], …) write 2-3 plain sentences: what it explains about {topic},
what it is best for (definitions, history, worked examples, visual intuition), and who should read/watch it.
Format: "- **[n] Title** — summary". Cover EVERY note listed, including every video. End with a 2-sentence
"How these fit together" paragraph.""",
                2600,
                "full",
                "fast",
            )
        )
    return plan


def _verified_practice(topic: str) -> str:
    """Extra practice for bisection / Newton / Simpson topics whose answers are computed by code."""
    from numerics import root_method_kind

    kind = root_method_kind(topic)
    if not kind:
        return ""
    try:
        from ai import _practice_from_code

        v = build_verified_example(topic)
        items = _practice_from_code(kind, v["example"]["expr"] if v else "")
        return "### Extra practice (answers checked by code)\n\n" + items if items else ""
    except Exception as exc:
        log.info("No verified practice for %r: %s", topic, exc)
        return ""


def _verified_block(topic: str, ctx: str, errors: list) -> str:
    """For bisection / Newton / Simpson topics: a worked example whose numbers come from code."""
    try:
        v = build_verified_example(topic)
    except Exception:
        v = None
    if not v:
        return ""
    f = compile_expr(v["example"]["expr"]) if v.get("example", {}).get("expr") else None
    if v["kind"] == "simpson":
        facts = f"Result computed by code: n={v['n_panels']}, approximation ≈ {v['approx']:.6f}, exact ≈ {v['exact']:.6f}, error {v['abs_err']:.2e}."
    else:
        facts = f"Result computed by code: {v['iterations']} iterations, root ≈ {v['root']:.8f}, f(root) ≈ {v['residual']:.2e}."
    note = _section(
        SECTION_SYSTEM.replace("each starting with the exact '## ' heading given", "with no heading"),
        f"""{ctx}
Example function: $f(x)={v['example']['latex']}$. {facts}
Explain the verified table below row by row in plain words using ONLY these numbers (what changes each row and why),
then one check-in question.""",
        700,
        f,
        errors=errors,
    )
    title = "Simpson quadrature table" if v["kind"] == "simpson" else "Iteration table"
    return f"### Verified computation: {title} (computed by code, not the AI)\n\n{v['table_md']}\n\n{note}".strip()


BLUEPRINT_SYSTEM = (
    "You are a senior teacher planning a lesson that junior tutors will write up. Be precise and correct: every "
    "formula, number and answer you give will be copied into the lesson. Plain text/Markdown, no preamble."
)


# ---------------------------------------------------------------------------
# Quality guards for free-model output
# ---------------------------------------------------------------------------
def _norm_line(line: str) -> str:
    return re.sub(r"[\d.\-+−,\s]+", "#", line.strip().lower())


def _clean_repetition(text: str, max_repeats: int = 3, max_table_rows: int = 12) -> str:
    """Cut runaway repetition (the same line again and again) and over-long hand-made tables."""
    out, run_norm, run_len, skipped = [], None, 0, False
    for line in text.split("\n"):
        norm = _norm_line(line)
        if line.strip().startswith("|"):  # table rows are handled by the table rule below
            run_norm, run_len, skipped = None, 0, False
            out.append(line)
            continue
        if norm and norm == run_norm and len(norm) > 3:
            run_len += 1
            if run_len > max_repeats:
                if not skipped:
                    out.append("*(… the same step repeats until the stopping rule is met …)*")
                    skipped = True
                continue
        else:
            run_norm, run_len, skipped = norm, 1, False
        out.append(line)

    # Tables: keep the header, the first 8 rows and the last 3 rows.
    final, i = [], 0
    while i < len(out):
        if out[i].strip().startswith("|"):
            j = i
            while j < len(out) and out[j].strip().startswith("|"):
                j += 1
            block = out[i:j]
            if len(block) > max_table_rows + 2:
                cols = block[0].count("|") - 1
                block = block[:10] + ["|" + " … |" * max(1, cols)] + block[-3:]
            final.extend(block)
            i = j
        else:
            final.append(out[i])
            i += 1
    return "\n".join(final)


_HISTORY_RX = re.compile(
    r"\b(1[0-9]{3}s?|20[0-9]{2}|\d{1,2}(st|nd|rd|th)[\s\u2011-]*century|first (described|introduced|used|proposed|published)|"
    r"invented|discovered|developed by|popularised|popularized|named after|credited)\b",
    re.I,
)


def _strip_uncited_history(text: str) -> str:
    """Drop history sentences (dates, 'first described by…', 'invented…') that cite no source.
    Free models like to invent history; a lesson is better with no history than with false history."""
    out_lines = []
    for line in text.split("\n"):
        if line.lstrip().startswith(("#", "|", "$", ">")) or not _HISTORY_RX.search(line):
            out_lines.append(line)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", line)
        kept = [s for s in sentences if not _HISTORY_RX.search(s) or re.search(r"\[\d+\]", s)]
        if len(kept) != len(sentences):
            log.info("Removed uncited history: %s", [s for s in sentences if s not in kept])
        out_lines.append(" ".join(kept))
    return "\n".join(out_lines)


def _drop_stub_sections(text: str) -> tuple:
    """Remove '## ' headings that have (almost) nothing under them, e.g. only a table header row because the
    model was cut off. Returns (cleaned text, [heading names]) so the caller can ask for them again."""
    parts = re.split(r"(?m)^(?=## (?!#))", text)
    kept, stubs = [], []
    for p in parts:
        m = re.match(r"## (.+)", p)
        if not m:
            kept.append(p)
            continue
        body = p[m.end():]
        rows = [ln for ln in body.splitlines() if ln.strip().startswith("|")]
        table_stub = rows and len(rows) < 3 and len(re.sub(r"\|[^\n]*", "", body).strip()) < 80
        if len(body.strip()) < 60 or table_stub:
            stubs.append(m.group(1).strip())
            continue
        kept.append(p)
    return "".join(kept).strip(), stubs


def _only_sections(extra: str, names: list) -> str:
    """From a model reply, keep only the '## ' sections whose heading is in `names`."""
    wanted = {n.strip().lower()[:25] for n in names}
    parts = re.split(r"(?m)^(?=## (?!#))", extra or "")
    keep = [p for p in parts if re.match(r"## (.+)", p) and re.match(r"## (.+)", p).group(1).strip().lower()[:25] in wanted]
    return "".join(keep).strip() if keep else ("" if any(p.startswith("## ") for p in parts) else extra)


def _drop_unfinished(text: str) -> tuple:
    """Find worked examples / solutions that were cut off before their '**Answer:**' line.

    Returns (text with those half-written blocks removed, ["Example 6", ...]). The caller asks for them again,
    so a student never meets an example that stops in the middle of a calculation."""
    heads = list(re.finditer(r"(?im)^#{2,4}\s*(Example|Solution)\s+(\d+)\b.*$", text))
    unfinished, cut_spans = [], []
    for k, h in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
        block = text[h.start():end]
        # a following "## " section heading ends the block too
        nxt = re.search(r"(?m)^##\s(?!#)", block[3:])
        if nxt:
            end = h.start() + 3 + nxt.start()
            block = text[h.start():end]
        if not re.search(r"\*\*\s*(Final\s+)?Answer\s*:?\s*\*\*|^\s*Answer\s*:", block, re.I | re.M):
            unfinished.append(f"{h.group(1).title()} {h.group(2)}")
            cut_spans.append((h.start(), end))
    for a, b in reversed(cut_spans):
        text = text[:a].rstrip() + "\n\n" + text[b:].lstrip()
    return text.strip(), unfinished


def _missing_numbered(body: str, text: str) -> list:
    """Which 'Example N' / 'Solution N' items were promised but not written."""
    missing = []
    wanted_ex = sorted({int(n) for n in re.findall(r"Example (\d+)", body)})
    if wanted_ex:
        have = {int(n) for n in re.findall(r"(?im)^#{2,4}\s*Example\s+(\d+)", text)}
        missing += [f"Example {n}" for n in wanted_ex if n not in have]
    if "## Full solutions" in body:
        q_block = re.split(r"(?im)^##\s*Full solutions", text)[0]
        q_nums = {int(n) for n in re.findall(r"(?m)^\s*(?:\*\*)?(?:Question\s*)?(\d{1,2})[.):]", q_block.split("## Practice questions")[-1])}
        have = {int(n) for n in re.findall(r"(?im)^#{2,4}\s*Solution\s+(\d+)", text)}
        missing += [f"Solution {n}" for n in sorted(q_nums) if n not in have]
    return missing


def _make_blueprint(clean_topic, subject, education_level, family, full, notes_full, errors):
    """The teacher's plan: Claude does the hard thinking once; cheaper models write it up."""
    n_ex, n_q = (6, 6) if full else (3, 4)
    kind = {
        "quant": "worked examples with real numbers, every key intermediate value and the final answer",
        "language": "worked exam questions with the correct answer and the reason",
        "code": "small Python programs (code + exact output) and worked problems with answers",
        "general": "exam questions with model-answer marking points",
    }[family]
    prompt = f"""Topic: "{clean_topic}" ({subject}, {education_level}).
Write the TEACHER'S BLUEPRINT for this lesson, with these headings:
CORE IDEA: 2-3 plain-language sentences a 15-year-old could follow.
KEY FORMULAS / RULES: each one exactly, with every symbol explained in words and when it applies.
BEST ANALOGY: one vivid everyday analogy (Nigerian context welcome).
WORKED EXAMPLES: {n_ex} {kind}, from easy to exam-style to a common trap. For each: the problem, the key steps with
the correct intermediate values, and the final answer. Double-check every calculation.
PRACTICE QUESTIONS: {n_q} questions from easy to hard, each with its correct final answer.
COMMON MISTAKES: 5 typical student errors and the fix.
EXAM FOCUS: how this topic is usually examined at {education_level}.

RESEARCH NOTES:
{notes_full[:5000] or 'None; use standard knowledge.'}"""
    use_claude = "blueprint" in CLAUDE_LESSON_PARTS or "all" in CLAUDE_LESSON_PARTS
    with prefer_provider("anthropic" if use_claude else "groq", None if use_claude else GROQ_MODEL), allow_thinking():
        return _section(BLUEPRINT_SYSTEM, prompt, 2600, errors=errors)


def _who_writes(label: str, index: int):
    """Route each section: Claude for the core understanding section, Groq (two models, spread) for the rest."""
    parts = CLAUDE_LESSON_PARTS
    if "all" in parts:
        return "anthropic", None
    if index == 1 and "intuition" in parts:  # the second section is always the core 'understand it' section
        return "anthropic", None
    heavy = any(k in label.lower() for k in ("worked", "practice", "code walk", "exam"))
    return "groq", (GROQ_MODEL if heavy else GROQ_FALLBACK_MODEL)


def _repair_arithmetic(text, label, body, ctx, plan_block, provider, groq_model, tier, errors):
    """Recalculate every 'f(number) = value' in the worked examples with code. If some are wrong, ask once for
    corrected versions of just those examples and swap them in (only if the new version is actually better)."""
    try:
        bad = check_examples(text)
    except Exception as exc:
        log.info("Arithmetic check skipped: %s", exc)
        return text
    if not bad:
        return text
    names = list(bad)[:3]
    facts = "\n".join(
        f"- {n}: " + "; ".join(f"f({b['x']}) is {b['true']:.6g}, not {b['claimed']}" for b in bad[n]) for n in names
    )
    log.info("Section %r has wrong arithmetic in %s; asking for a corrected version", label, names)
    prompt = (
        f"{ctx}\n\nThese worked items contain arithmetic mistakes (checked by a calculator):\n{facts}\n\n"
        f"Rewrite ONLY {', '.join(names)}, each complete, under its own '### ' heading with the same number, using the "
        f"correct values above and checking every other calculation too. Same format as described here:\n{body[-1500:]}"
        f"\n\nThe original versions, for reference:\n" + "\n\n".join(_block_of(text, n) for n in names) + plan_block
    )
    with prefer_provider(provider, groq_model), llm_tier(tier):
        fixed = _section(
            SECTION_SYSTEM.replace("each starting with the exact '## ' heading given", "using the '### ' headings given"),
            prompt,
            3000,
            errors=errors,
        )
    if not fixed.strip():
        return text
    candidate = replace_examples(text, fixed)
    try:
        before = sum(len(v) for v in bad.values())
        after = sum(len(v) for v in check_examples(candidate).values())
    except Exception:
        return text
    if after < before:
        log.info("Arithmetic repaired in %r (%d wrong values -> %d)", label, before, after)
        return candidate
    return text


def _block_of(text: str, name: str) -> str:
    m = re.search(rf"(?im)^#{{2,4}}\s*{re.escape(name)}\b.*$", text)
    if not m:
        return ""
    nxt = re.search(r"(?im)^#{2,4}\s*(Example|Solution)\s+\d+\b|^##\s(?!#)", text[m.end():])
    return text[m.start(): m.end() + (nxt.start() if nxt else len(text))].strip()[:2500]


def _write_section(item, ctx, notes_full, notes_short, errors, clean_topic, blueprint="", index=0, rescue=False):
    """Write one planned section (runs in a worker thread when parallel).

    rescue=True is the second chance for a section that failed the first time (usually a free-tier rate limit):
    it uses the small fast Groq model, which has its own separate limits, and shorter research notes."""
    label, body, max_tokens, research, tier = item
    if rescue:
        research, tier = "short", "fast"
    notes_block = notes_full if research == "full" else notes_short
    plan_block = (
        "\n\nTEACHER'S BLUEPRINT (private planning notes: follow them closely and use these examples, numbers and "
        "answers, but NEVER mention the blueprint, 'teacher's notes' or where the numbers came from in your text. "
        "If you find a number in it that is wrong, silently use the correct value. "
        "Your job is to explain them step by step in a friendly, very clear way):\n"
        + blueprint[: 6000 if any(k in label.lower() for k in ("worked", "practice", "exam", "intuition")) else 2500]
        if blueprint and index > 0
        else ""
    )
    prompt = f"{ctx}\n\nWrite these sections:\n\n{body}{plan_block}\n\nRESEARCH NOTES:\n{notes_block or 'No research notes available; use standard knowledge and no citations.'}"
    provider, groq_model = ("groq", GROQ_FAST_MODEL) if rescue else _who_writes(label, index)
    with prefer_provider(provider, groq_model), llm_tier(tier):
        text = _section(SECTION_SYSTEM, prompt, max_tokens, errors=errors)
    if not text.strip() and rescue and not label.startswith("What the sources"):
        # Groq failed twice (usually its free daily limit). Core sections are worth a few tenths of a cent of Claude.
        log.info("Section %r: Groq unavailable twice, trying Claude", label)
        provider, groq_model = "anthropic", None
        with prefer_provider("anthropic", None), llm_tier(tier):
            text = _section(SECTION_SYSTEM, prompt, max_tokens, errors=errors)
    if not text.strip():
        if rescue and label.startswith("Practice"):
            return _verified_practice(clean_topic)  # better than nothing on a second failure
        return ""  # report the failure so the lesson builder can retry this section
    with prefer_provider(provider, groq_model), llm_tier(tier):
        # If the model skipped a requested "## " section (e.g. ran out of tokens), ask once more for just those.
        if text.strip():
            wanted = re.findall(r"^## (.+)$", body, re.M)
            text, stubs = _drop_stub_sections(text)  # e.g. a heading followed only by a table header row
            have = {ln.lstrip("#").strip().lower()[:25] for ln in text.splitlines() if ln.lstrip().startswith("#")}
            missing = [h for h in wanted if h.strip().lower()[:25] not in have]
            if stubs:
                log.info("Section %r had empty parts %s; asking for them again", label, stubs)
            if missing:
                chunks = re.split(r"(?m)^(?=## )", body)
                retry_body = "\n\n".join(c.strip() for c in chunks if any(c.startswith("## " + h) for h in missing))
                extra = _section(
                    SECTION_SYSTEM,
                    f"{ctx}\n\nWrite these sections:\n\n{retry_body}\n\nRESEARCH NOTES:\n{notes_short or 'None.'}",
                    max_tokens,
                    errors=errors,
                )
                # keep only the parts that were actually missing (models like to rewrite the whole thing)
                extra = _only_sections(extra, missing)
                if extra.strip():
                    text = text.rstrip() + "\n\n" + extra.strip()
    text = _clean_repetition(text)
    # Invented history (wrong dates, wrong book titles) is the most common free-model error, so every
    # explanation section keeps only history that cites a source. Example/practice sections are skipped
    # because their word problems may contain years ("In 2023 a trader…").
    if not any(k in label.lower() for k in ("worked", "practice", "code walk", "problems")):
        text = _strip_uncited_history(text)
    if label.startswith("What the sources"):
        text = "\n".join(
            ln for ln in text.split("\n") if not re.search(r"not provided|no content to summar|not available in the notes", ln, re.I)
        )
    # Only sections that are SUPPOSED to contain numbered examples/solutions are checked
    # (other sections may mention "Example 1" just to say "do not write examples here").
    checks_items = any(k in label.lower() for k in ("worked", "practice", "exam question", "code walk", "problems"))
    unfinished = []
    if checks_items and text.strip():
        text, unfinished = _drop_unfinished(text)
        if unfinished:
            log.info("Section %r had unfinished %s; asking for them again", label, unfinished)
    missing_items = _missing_numbered(body, text) if (checks_items and text.strip()) else []
    missing_items = list(dict.fromkeys(missing_items + unfinished))
    if missing_items:
        log.info("Section %r is missing %s; asking for them", label, missing_items)
        questions = ""
        if any(m.startswith("Solution") for m in missing_items):
            questions = "\n\nTHE PRACTICE QUESTIONS (solve exactly these):\n" + re.split(r"(?im)^##\s*Full solutions", text)[0][-3000:]
        extra_prompt = (
            f"{ctx}\n\nWrite ONLY these missing items, each under its own '### ' heading, complete and short "
            f"(at most 8 steps each, never repeat a line): {', '.join(missing_items)}.\n"
            f"Use the same format as described here:\n{body[-1800:]}{questions}{plan_block}"
        )
        with prefer_provider(provider, groq_model), llm_tier(tier):
            extra = _clean_repetition(_section(SECTION_SYSTEM.replace("each starting with the exact '## ' heading given", "using the '### ' headings given"), extra_prompt, 3000, errors=errors))
        if extra.strip():
            text = text.rstrip() + "\n\n" + extra.strip()
        # Anything STILL unfinished after the second try is removed: a missing example is better than a broken one.
        text, still = _drop_unfinished(text)
        if still:
            log.warning("Section %r: removed still-unfinished %s", label, still)
    if checks_items and text.strip():
        text = _repair_arithmetic(text, label, body, ctx, plan_block, provider, groq_model, tier, errors)
    if label.startswith("Practice"):
        verified_practice = _verified_practice(clean_topic)
        if verified_practice:
            text = text.rstrip() + "\n\n" + verified_practice
    if label.startswith("Worked examples (easy") or label in ("Code walkthroughs",):
        verified = _verified_block(clean_topic, ctx, errors)
        if verified:
            text = (text + "\n\n" + verified).strip()
    return text.strip()


def _friendly_failure(label: str) -> str:
    """What the student sees when a part of the lesson fails. The real error goes to the server log."""
    if label:
        return (f"We couldn't write the '{label}' part right now. Everything else is fine. "
                "Tap 'Write a new version' in a few minutes to get the full lesson.")
    return "We couldn't write this lesson right now. Please try again in a minute or two."


def _cache_key(topic: str, subject: str, education_level: str, length: str) -> str:
    norm = lambda s: re.sub(r"\s+", " ", (s or "").strip().lower())  # noqa: E731
    return "|".join([norm(topic), norm(subject), norm(education_level), norm(length or "full")])


def _replay_cached(payload: dict):
    yield {"type": "stage", "stage": "research", "label": "This one is already in our library"}
    yield {"type": "topic", "topic": payload["topic"]}
    yield {"type": "research", "sources": payload.get("sources", []), "videos": payload.get("videos", []), "status": "cached"}
    yield {"type": "facts", "facts": payload.get("facts", [])}
    yield {"type": "cached"}
    sections = payload.get("sections", [])
    for i, sec in enumerate(sections, 1):
        yield {"type": "progress", "step": i, "total": len(sections), "label": sec["title"]}
        yield {"type": "section", "title": sec["title"], "markdown": sec["markdown"]}
    yield {"type": "stage", "stage": "done", "label": "Lesson ready"}
    yield {"type": "done", "topic": payload["topic"], "sections": len(sections), "cached": True}


# ---------------------------------------------------------------------------
# Main generator
# ---------------------------------------------------------------------------
def build_lesson_stream(
    topic: str,
    subject: str = "General",
    education_level: str = "University / College",
    level: str = "Very detailed, step-by-step",
    teaching_style: str = "Socratic",
    learner_context: str = "",
    length: str = "full",
    notes: str = "",
    force: bool = False,
):
    full = (length or "full").lower() != "standard"
    cacheable = not notes and "past misconceptions" not in (learner_context or "")

    # 0. The lesson library: an exact repeat of a topic is instant.
    if cacheable and not force:
        hit = get_cached_lesson(_cache_key(topic, subject, education_level, length), LESSON_CACHE_DAYS)
        if hit:
            yield from _replay_cached(hit)
            return

    # 1. Spelling fix, so the search finds the right thing.
    yield {"type": "stage", "stage": "research", "label": "Reading your topic…"}
    with ThreadPoolExecutor(max_workers=2) as quick:
        f_route = quick.submit(route_topic, topic, subject, education_level)
        clean_topic = normalize_topic(topic, subject)
        route = f_route.result()
    subject = route["subject"] if route["subject"] != "General" else (subject or "General")
    family = route["family"]
    yield {"type": "topic", "topic": clean_topic, "subject": subject}
    if cacheable and not force and clean_topic.lower() != (topic or "").strip().lower():
        hit = get_cached_lesson(_cache_key(clean_topic, subject, education_level, length), LESSON_CACHE_DAYS)
        if hit:
            yield from _replay_cached(hit)
            return

    # 2. Research: Wikipedia + web pages + YouTube (with transcripts when available).
    yield {"type": "stage", "stage": "research", "label": "Looking it up on Wikipedia, the web and YouTube…"}
    research = {"sources": [], "videos": [], "research_status": "unavailable"}
    if callable(gather_topic_research):
        try:
            research = gather_topic_research(clean_topic, subject)
        except Exception as exc:
            log.warning("Research failed: %s", exc)
    sources, videos = research.get("sources", []), research.get("videos", [])
    pub_sources, pub_videos = public_sources(sources), public_videos(videos)
    yield {"type": "research", "sources": pub_sources, "videos": pub_videos, "status": research.get("research_status", "unavailable")}

    # 3. Facts first, so the student has something interesting to read while the lesson is written.
    yield {"type": "stage", "stage": "facts", "label": "Finding a few interesting facts…"}
    facts = make_topic_facts(clean_topic, subject, sources, videos)
    yield {"type": "facts", "facts": facts}

    # 4. Write the lesson.
    notes_full = research_context(sources, 6000, videos)
    if notes:
        notes_full = f"[S] STUDENT'S OWN NOTES:\n{notes[:2500]}\n\n{notes_full}"
    notes_short = research_context(sources, 1800, [])
    ctx = (
        f'Topic: "{clean_topic}". Subject: {subject or "general study"}. Learner level: {education_level}. '
        f"Depth: {level}. Style: {teaching_style}. {learner_context}"
    )
    plan = _plan(clean_topic, subject, education_level, full, family)
    note_list = [f"[{i}] {src.get('title', '')}" for i, src in enumerate(sources, 1)] + [
        f"[V{j}] {v.get('title', '')}" for j, v in enumerate(videos, 1)
    ]
    patched = []
    for item in plan:
        if item[0].startswith("What the sources"):
            if not note_list:
                continue  # nothing was found online: no summary section rather than an invented one
            item = (item[0], item[1] + "\nThe notes are EXACTLY these (do not mention any other number):\n" + "\n".join(note_list), *item[2:])
        patched.append(item)
    plan = patched
    total = len(plan) + 2  # + facts section + references
    errors, written, saved_sections = [], 0, []
    yield {"type": "stage", "stage": "writing", "label": "Writing your lesson…"}

    def emit(label, text):
        nonlocal written
        if text:
            written += 1
            saved_sections.append({"title": label, "markdown": text})
            return {"type": "section", "title": label, "markdown": text}
        if label.startswith("What the sources"):
            # optional extra: leave it out quietly (the reference list below still has every link)
            log.warning("Optional sources summary skipped: %s", errors[-1] if errors else "unknown")
            return {"type": "progress", "step": total, "total": total, "label": "References"}
        log.warning("Section %r was not written: %s", label, errors[-1] if errors else "unknown error")
        return {"type": "warning", "section": label, "detail": _friendly_failure(label), "debug": errors[-1] if errors else ""}


    # One budget object for the whole lesson, handed to every writing job explicitly.
    budget = new_lesson_budget(LESSON_CLAUDE_CAP_USD)
    workers = max(2, LESSON_PARALLEL)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Blueprint (the teacher's plan) and the introduction are written at the same time,
        # so the student can start reading while the plan is being made.
        f_blueprint = pool.submit(run_with_budget, budget, _make_blueprint, clean_topic, subject, education_level, family, full, notes_full, errors)
        f_intro = pool.submit(run_with_budget, budget, _write_section, plan[0], ctx, notes_full, notes_short, errors, clean_topic, "", 0)

        yield {"type": "progress", "step": 1, "total": total, "label": plan[0][0]}
        first = f_intro.result()
        if not first:
            yield {"type": "error", "detail": _friendly_failure(""), "debug": errors[-1] if errors else ""}
            return
        yield emit(plan[0][0], first)
        if facts:
            yield emit("Key facts", _facts_markdown(facts))

        yield {"type": "progress", "step": 2, "total": total, "label": "Planning the worked examples"}
        try:
            blueprint = f_blueprint.result() or ""
        except Exception as exc:
            errors.append(str(exc))
            blueprint = ""

        rest = plan[1:]
        futures = [
            pool.submit(run_with_budget, budget, _write_section, item, ctx, notes_full, notes_short, errors, clean_topic, blueprint, k)
            for k, item in enumerate(rest, 1)
        ]
        for step, (item, fut) in enumerate(zip(rest, futures), 2):
            yield {"type": "progress", "step": step, "total": total, "label": item[0]}
            try:
                text = fut.result()
            except Exception as exc:
                errors.append(str(exc))
                text = ""
            if not text:
                # Second chance: wait for the other sections to free the rate limit, then retry with the fast model.
                yield {"type": "progress", "step": step, "total": total, "label": f"Retrying {item[0]}"}
                for other in futures:
                    try:
                        other.result()
                    except Exception:
                        pass
                try:
                    text = run_with_budget(budget, _write_section, item, ctx, notes_full, notes_short, errors, clean_topic, blueprint, step - 1, True)
                except Exception as exc:
                    errors.append(str(exc))
                    text = ""
                if text:
                    log.info("Section %r written on the second try", item[0])
            yield emit(item[0], text)
    log.info("Lesson %r: Claude cost $%.4f (cap $%.3f)", clean_topic, budget["spent"], budget["cap"])
    yield {"type": "cost", "claude_usd": round(budget["spent"], 5)}

    real_sections = [s for s in saved_sections if s["title"] != "Key facts"]
    core_missing = [
        p[0] for p in plan
        if not p[0].startswith("What the sources") and p[0] not in {s["title"] for s in real_sections}
    ]
    if len(core_missing) >= 2:
        # A lesson missing its examples is not a lesson. Say so honestly instead of pretending it is ready.
        log.error("Lesson %r stopped: %d core parts missing (%s). Last error: %s", clean_topic, len(core_missing), core_missing, errors[-1] if errors else "")
        yield {
            "type": "error",
            "detail": "StudyPilot is very busy right now, so we couldn't finish this lesson properly. "
            "Please try again in a little while. Lessons other students have already opened still load instantly.",
            "debug": errors[-1] if errors else "",
        }
        return
    if not real_sections:
        yield {"type": "error", "detail": _friendly_failure(""), "debug": errors[-1] if errors else ""}
        return

    yield {"type": "progress", "step": total, "total": total, "label": "References"}
    yield emit("References", _references_markdown(sources, videos))
    # Save to the library only complete lessons (every planned section written).
    required = [p for p in plan if not p[0].startswith("What the sources")]
    written_required = [s for s in real_sections if not s["title"].startswith("What the sources")]
    if cacheable and len(written_required) >= len(required):
        payload = {"topic": clean_topic, "sources": pub_sources, "videos": pub_videos, "facts": facts, "sections": saved_sections}
        try:
            for key_topic in {clean_topic, topic}:
                save_cached_lesson(_cache_key(key_topic, subject, education_level, length), clean_topic, payload)
        except Exception as exc:
            log.warning("Could not save lesson to library: %s", exc)

    yield {"type": "stage", "stage": "done", "label": "Lesson ready"}
    yield {"type": "done", "topic": clean_topic, "sections": written, "cached": False}


def build_lesson(topic: str, **kwargs) -> dict:
    """Non-streaming wrapper: runs the generator and returns the finished lesson."""
    parts, out = [], {"topic": topic, "sources": [], "videos": [], "facts": [], "cached": False}
    for ev in build_lesson_stream(topic, **kwargs):
        if ev["type"] == "section":
            parts.append(ev["markdown"])
        elif ev["type"] == "topic":
            out["topic"] = ev["topic"]
        elif ev["type"] == "research":
            out["sources"], out["videos"] = ev["sources"], ev["videos"]
        elif ev["type"] == "facts":
            out["facts"] = ev["facts"]
        elif ev["type"] == "done":
            out["cached"] = ev.get("cached", False)
        elif ev["type"] == "error":
            raise RuntimeError(ev["detail"])
    out["explanation"] = "\n\n".join(parts)
    return out


def ndjson(events):
    for ev in events:
        yield json.dumps(ev, ensure_ascii=False) + "\n"