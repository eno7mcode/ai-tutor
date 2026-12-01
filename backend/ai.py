"""StudyPilot's cross-disciplinary, adaptive teaching engine."""
import json
import random
import re
import time
from groq import Groq
from config import GROQ_API_KEY, GROQ_MODEL, GROQ_FALLBACK_MODEL
from documents import chunks
from numerics import (
    EXAMPLES,
    bisection_markdown,
    bisection_table,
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


def client():
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is missing. Add it to backend/.env and restart the server.")
    return Groq(api_key=GROQ_API_KEY)


def _trim_messages(messages, max_user_chars=9000):
    trimmed = []
    for m in messages:
        role = m.get("role", "user")
        content = str(m.get("content", ""))
        if role == "user" and len(content) > max_user_chars:
            content = content[:max_user_chars] + "\n...[trimmed to stay within TPM limit]"
        trimmed.append({"role": role, "content": content})
    return trimmed


def ask_ex(messages, temperature=0.35, max_tokens=2200):
    """Like ask() but returns (text, finish_reason, model_used)."""
    safe_max = min(int(max_tokens or 2200), 2500)
    models = [m for m in [GROQ_MODEL, GROQ_FALLBACK_MODEL] if m]
    last_err = None

    for idx, model_name in enumerate(models):
        limit_chars = 9000 if idx == 0 else 4500
        try:
            response = client().chat.completions.create(
                model=model_name,
                messages=_trim_messages(messages, max_user_chars=limit_chars),
                temperature=temperature,
                max_tokens=safe_max if idx == 0 else min(safe_max, 1200),
            )
            choice = response.choices[0]
            return (choice.message.content or "").strip(), (choice.finish_reason or "stop"), model_name
        except Exception as exc:
            last_err = exc
            err_low = str(exc).lower()
            if ("413" in err_low or "429" in err_low or "rate_limit_exceeded" in err_low) and idx < len(models) - 1:
                continue
            raise
    raise last_err


def ask(messages, temperature=0.35, max_tokens=2200):
    return ask_ex(messages, temperature=temperature, max_tokens=max_tokens)[0]


def ask_complete(messages, temperature=0.35, max_tokens=900, max_continuations=2):
    """Ask, and if cut off (finish_reason == 'length'), continue cleanly."""
    text, reason, _ = ask_ex(messages, temperature=temperature, max_tokens=max_tokens)
    tries = 0
    while reason == "length" and tries < max_continuations:
        tries += 1
        more, reason, _ = ask_ex(
            list(messages)
            + [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "Continue exactly where you stopped. Do not repeat anything. Finish the section.",
                },
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        glue = "" if (text[-1:].isspace() or more[:1].isspace()) else " "
        text = text.rstrip() + glue + more
    if reason == "length":
        cut = text.rfind("\n")
        if cut > 0:
            text = text[:cut]
    return text


def fix_dangling_math(text: str) -> str:
    """Remove unbalanced $ / $$ so the frontend never shows half a formula."""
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
    "with explicit intermediate results and why each step is taken. Never guess or fabricate unverified numbers."
)


def _section(system, user, max_tokens=900, f=None):
    """Generate ONE lesson section. Returns '' on failure so no empty heading is shown."""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for attempt in range(2):
        try:
            text = fix_dangling_math(ask_complete(msgs, max_tokens=max_tokens))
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
            if attempt == 0 and ("429" in str(exc) or "rate" in str(exc).lower()):
                time.sleep(2.5)
                continue
            return ""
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
    answer_key_items = []

    def add(title, body):
        if body and body.strip():
            parts.append(f"## {title}\n\n{body.strip()}")

    add(
        "Lesson map & objectives",
        _section(
            system,
            f"""{ctx}
Write: (1) 4-6 bullet objectives starting with "You will be able to ...", then (2) ONE relatable everyday analogy
(3-4 sentences) with a quick concrete mini-example showing how the analogy works, ending with ONE Socratic
guiding question ("*Guiding question:* ..."). Do NOT print the answer right beneath the question.
{material}""",
            700,
        ),
    )
    answer_key_items.append(
        f"- **Analogy check-in:** Focus on how the everyday analogy mirrors the core trade-off or mechanism in {topic} without carrying over irrelevant details."
    )

    add(
        "Core concepts & definitions",
        _section(
            system,
            f"""{ctx}
Write: a clean Markdown pipe table "| Term or Symbol | Meaning / Role | Quick Example |" defining key terms, symbols,
or concepts for {topic}, then explain the governing principle or mechanism in 2-3 sentences, then end with ONE
"*Check-in question:*" without placing the answer right below it.
{material}""",
            850,
        ),
    )
    answer_key_items.append(
        f"- **Core principle check-in:** Check prerequisites, definitions, and boundary conditions before applying {topic}."
    )

    add(
        "Step-by-step method",
        _section(
            system,
            f"""{ctx}
Write how to analyze or solve problems on {topic} as a clear numbered list (4-7 steps). For each step, state what to
do and why it matters. After the list add one line "Guiding thought:" explaining why this sequence works.
Do NOT put full multi-step worked solutions here—those belong in Worked examples.
{material}""",
            750,
        ),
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
            )
            outro = _section(
                system,
                f"""{ctx}
VERIFIED results: {v['iterations']} iterations, root ≈ {v['root']:.6f}, f(root) ≈ {v['residual']:.6f},
final interval half-width = {v['final_half_width']:.6f}, stopped because {v['stop_reason']}.
Write 3-4 sentences interpreting the table using ONLY these numbers, then ask one check-in question.""",
                500,
                f,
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
            )
            outro = _section(
                system,
                f"""{ctx}
VERIFIED results: n={v['n_panels']} panels, approximation ≈ {v['approx']:.6f}, exact ≈ {v['exact']:.6f}, abs error = {v['abs_err']:.2e}.
Write 3-4 sentences interpreting the table and comparing approximation vs exact value, then ask one check-in question.""",
                500,
                f,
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
            )
            outro = _section(
                system,
                f"""{ctx}
VERIFIED results: {v['iterations']} iterations, root ≈ {v['root']:.8f}, f(root) ≈ {v['residual']:.2e}.
Write 3-4 sentences interpreting the table using ONLY these numbers, then ask one check-in question.""",
                500,
                f,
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
Provide **TWO** complete, concrete worked examples for {topic} tailored to {subject or 'the discipline'} and {education_level}:
- **Example 1 (Foundational Walkthrough):** A clear, standard case. Number each step (1, 2, 3, ...), show the exact working/values, and explain *why* each step is done.
- **Example 2 (Applied or Edge-Case Walkthrough):** A slightly richer or boundary/pitfall case on {topic}. Number each step clearly and explain how it differs from Example 1.
End with a concise one-sentence takeaway.
{material}""",
                1250,
            ),
        )

    add(
        "Common mistakes & quick recap",
        _section(
            system,
            f"""{ctx}
Write: 4-5 bullets "Common mistake: ... -> Fix: ..." with a brief concrete example for {topic}, then a 3-5 bullet quick recap.
{material}""",
            750,
        ),
    )

    concept_q = _section(
        system,
        f"""{ctx}
Write 3 practice questions on {topic} of increasing difficulty (basic concept, step-by-step application, and tricky/edge case),
each followed by a one-line hint starting with "*Hint:*". Do not give final answers.""",
        600,
    )
    if v and v["kind"] in {"bisection", "simpson", "newton"}:
        try:
            concept_q = (
                concept_q
                + "\n\n**Computation practice (answers verified by code)**\n\n"
                + _practice_from_code(v["kind"], v["example"]["expr"])
            )
        except Exception:
            pass
    add("Practice questions", concept_q)

    if answer_key_items:
        add("Check-in answer key (try questions first)", "\n".join(answer_key_items))

    if not parts:
        raise RuntimeError("The AI could not build the lesson right now (rate limit?). Please try again in a moment.")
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