"""Arithmetic checker for worked examples.

Free models sometimes write a worked example with wrong arithmetic (e.g. "f(7.428571) ≈ 275" when the real value is
-42.78). This module reads the function each example defines ("f(x) = 5x^2 - 20x - 170"), recalculates every
"f(number) = value" line with real code, and reports the ones that are wrong, so the lesson builder can ask for a
corrected version of just those examples.

It is deliberately cautious: if it cannot understand a function or a line, it says nothing (no false alarms).
"""
import re

from numerics import compile_expr

_FUNCS = ("sin", "cos", "tan", "exp", "log", "ln", "sqrt")


def _brace_block(s: str, i: int):
    """s[i] == '{' -> (content, index after the matching '}')."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
    raise ValueError("unbalanced braces")


def latex_to_expr(src: str, var: str = "x") -> str:
    """Turn simple LaTeX / plain maths into a python expression in x. Raises ValueError if unsure."""
    s = src.strip().strip("$").strip()
    s = s.replace("−", "-").replace("–", "-").replace("×", "*").replace("·", "*").replace("\\cdot", "*")
    s = s.replace("\\times", "*").replace("\\left", "").replace("\\right", "").replace("\\,", "").replace("\\!", "")
    s = s.replace("\\ln", " ln").replace("\\log", " log").replace("\\exp", " exp")
    for fn in ("sin", "cos", "tan", "sqrt"):
        s = s.replace("\\" + fn, " " + fn)
    # \frac{a}{b}
    while "\\frac" in s or "\\dfrac" in s:
        k = s.find("\\dfrac") if "\\dfrac" in s else s.find("\\frac")
        start = s.index("{", k)
        num, nxt = _brace_block(s, start)
        if nxt >= len(s) or s[nxt] != "{":
            raise ValueError("bad frac")
        den, end = _brace_block(s, nxt)
        s = s[:k] + f"(({num})/({den}))" + s[end:]
    s = re.sub(r"e\^\{([^{}]+)\}", r"exp(\1)", s)
    s = re.sub(r"sqrt\s*\{([^{}]+)\}", r"sqrt(\1)", s)
    s = re.sub(r"\^\{([^{}]+)\}", r"**(\1)", s)
    s = s.replace("^", "**").replace("{", "(").replace("}", ")")
    if "\\" in s:
        raise ValueError("unknown LaTeX command")
    if var != "x":
        s = re.sub(rf"(?<![a-zA-Z]){re.escape(var)}(?![a-zA-Z])", "x", s)
    # function names followed by a bare argument: "ln x" / "cos 2x" -> ln(x)
    s = re.sub(r"\b(sin|cos|tan|exp|log|ln|sqrt)\s+([0-9.]*x)\b", r"\1(\2)", s)
    # implicit multiplication: 5x, 2(, )(, )x, x(
    s = re.sub(r"(\d)\s*(x|\(|[a-z]{2,})", r"\1*\2", s)
    s = re.sub(r"\)\s*(\(|x|\d|[a-z]{2,})", r")*\1", s)
    s = re.sub(r"(?<![a-z])x\s*(\(|\d)", r"x*\1", s)
    s = re.sub(r"\s+", "", s)
    names = set(re.findall(r"[a-z]+", s)) - {"x", "e", "pi"} - set(_FUNCS)
    if names:
        raise ValueError(f"unknown names {names}")
    return s


_DEF = re.compile(r"\bf\s*\(\s*([a-zA-Z])\s*\)\s*=\s*([^$\n,;]+)")
_CLAIM = re.compile(r"\bf\s*\(\s*(-?\d+(?:\.\d+)?)\s*\)")
_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")


def _definition(block: str):
    for m in _DEF.finditer(block):
        var, rhs = m.group(1), m.group(2)
        rhs = re.split(r"\s(?:on|over|in|for|with|where|and)\s|\\quad|\\text", rhs)[0]
        rhs = rhs.strip().rstrip(".").strip()
        if "=" in rhs:  # "f(v) = Q(v) - 200 = 5v^2 - 20v - 170": the last form is the explicit one
            rhs = rhs.split("=")[-1].strip()
        if not re.search(var, rhs):
            continue
        try:
            expr = latex_to_expr(rhs, var)
            f = compile_expr(expr)
            f(1.234)
            return f, rhs
        except Exception:
            continue
    return None, None


def wrong_values(block: str, max_report: int = 4) -> list:
    """Claims like 'f(7.4) ≈ 275' in one example that do not match the example's own f."""
    f, _ = _definition(block)
    if f is None:
        return []
    bad = []
    for line in block.split("\n"):
        if "f(" not in line.replace(" ", ""):
            continue
        claims = list(_CLAIM.finditer(line))
        for k, m in enumerate(claims):
            seg_end = claims[k + 1].start() if k + 1 < len(claims) else len(line)
            seg = line[m.end() : seg_end]
            if not re.match(r"\s*(=|≈|\\approx)", seg):
                continue
            # the value is the last number after the last = / ≈ in this segment
            pieces = re.split(r"=|≈|\\approx", seg)
            tail = pieces[-1]
            # ignore things like "(negative)" or a trailing sentence
            nums = _NUM.findall(tail.replace(",", "").replace(" ", "")[:30])
            if not nums:
                continue
            try:
                x, claimed = float(m.group(1)), float(nums[0])
                true = f(x)
            except Exception:
                continue
            if abs(true - claimed) > max(0.02, 0.03 * abs(true)):
                bad.append({"x": m.group(1), "claimed": nums[0], "true": round(true, 6)})
            if len(bad) >= max_report:
                return bad
    return bad


_EX_HEAD = re.compile(r"(?im)^#{2,4}\s*(Example|Solution)\s+(\d+)\b.*$")


def _key(h) -> str:
    return f"{h.group(1).title()} {h.group(2)}"


def check_examples(text: str) -> dict:
    """{"Example 5": [wrong values], ...} for every worked example / solution in a section."""
    out = {}
    heads = list(_EX_HEAD.finditer(text or ""))
    for k, h in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
        bad = wrong_values(text[h.start() : end])
        if bad:
            out[_key(h)] = bad
    return out


def replace_examples(text: str, rewritten: str) -> str:
    """Swap '### Example N' blocks in text for the ones in `rewritten` (same numbers)."""
    new_blocks = {}
    heads = list(_EX_HEAD.finditer(rewritten or ""))
    for k, h in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(rewritten)
        new_blocks[_key(h)] = rewritten[h.start() : end].strip()
    if not new_blocks:
        return text
    heads = list(_EX_HEAD.finditer(text))
    pieces, last = [], 0
    for k, h in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
        n = _key(h)
        if n in new_blocks:
            # keep any "## " heading that starts after the example inside this span
            tail = re.search(r"(?m)^##\s(?!#)", text[h.end() : end])
            stop = h.end() + tail.start() if tail else end
            pieces.append(text[last : h.start()])
            pieces.append(new_blocks[n] + "\n\n")
            last = stop
    pieces.append(text[last:])
    return "".join(pieces).strip()