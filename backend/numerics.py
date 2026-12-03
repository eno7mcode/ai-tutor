"""Deterministic numerics for StudyPilot.

The LLM must NEVER do arithmetic. Everything numeric in a lesson (iteration
tables, roots, definite integrals, error bounds) is computed here and inserted
into the lesson by code. The LLM only explains the verified numbers.
"""
import ast
import math
import re
from typing import Callable, Dict, List, Optional

# ---------------------------------------------------------------------------
# Safe expression evaluator (no eval of arbitrary code)
# ---------------------------------------------------------------------------
_ALLOWED_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "exp": math.exp,
    "log": math.log,
    "ln": math.log,
    "sqrt": math.sqrt,
    "abs": abs,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
}
_ALLOWED_NAMES = {"pi": math.pi, "e": math.e}
_BIN = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a ** b,
}


class UnsafeExpression(ValueError):
    pass


def compile_expr(expr: str) -> Callable[[float], float]:
    """Compile a string like 'x**3 - x - 2' into a safe python function f(x)."""
    expr = (expr or "").replace("^", "**").strip()
    if not expr or len(expr) > 200:
        raise ValueError("Empty or too long expression")
    tree = ast.parse(expr, mode="eval")

    def ev(node, x):
        if isinstance(node, ast.Expression):
            return ev(node.body, x)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name):
            if node.id == "x":
                return x
            if node.id in _ALLOWED_NAMES:
                return _ALLOWED_NAMES[node.id]
            raise UnsafeExpression(f"Unknown name: {node.id}")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand, x)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            return _BIN[type(node.op)](ev(node.left, x), ev(node.right, x))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _ALLOWED_FUNCS
            and len(node.args) == 1
        ):
            return _ALLOWED_FUNCS[node.func.id](ev(node.args[0], x))
        raise UnsafeExpression("Unsupported expression")

    try:
        ev(tree, 0.5)
    except UnsafeExpression:
        raise
    except (ZeroDivisionError, OverflowError, ValueError):
        pass

    return lambda x: float(ev(tree, float(x)))


# ---------------------------------------------------------------------------
# Verified example bank (root-finding + numerical integration)
# ---------------------------------------------------------------------------
EXAMPLES: List[Dict] = [
    {
        "expr": "x**3 - x - 2",
        "latex": "x^3 - x - 2",
        "deriv": "3*x**2 - 1",
        "deriv_latex": "3x^2 - 1",
        "a": 1.0,
        "b": 2.0,
        "x0": 1.5,
        "n_panels": 6,
    },
    {
        "expr": "x**2 - 2",
        "latex": "x^2 - 2",
        "deriv": "2*x",
        "deriv_latex": "2x",
        "a": 1.0,
        "b": 2.0,
        "x0": 1.5,
        "n_panels": 6,
    },
    {
        "expr": "cos(x) - x",
        "latex": "\\cos(x) - x",
        "deriv": "-sin(x) - 1",
        "deriv_latex": "-\\sin(x) - 1",
        "a": 0.0,
        "b": 1.0,
        "x0": 0.5,
        "n_panels": 6,
    },
    {
        "expr": "x**3 - 2*x - 5",
        "latex": "x^3 - 2x - 5",
        "deriv": "3*x**2 - 2",
        "deriv_latex": "3x^2 - 2",
        "a": 2.0,
        "b": 3.0,
        "x0": 2.0,
        "n_panels": 6,
    },
]

INTEGRAL_EXAMPLES: List[Dict] = [
    {"expr": "x**2", "latex": "x^2", "a": 0.0, "b": 3.0, "n_panels": 6, "exact": 9.0},
    {"expr": "sin(x)", "latex": "\\sin(x)", "a": 0.0, "b": 3.141592653589793, "b_label": "\\pi", "n_panels": 6, "exact": 2.0},
    {"expr": "exp(x)", "latex": "e^x", "a": 0.0, "b": 1.0, "n_panels": 6, "exact": math.e - 1.0},
]


def pick_example(topic: str) -> Dict:
    """Deterministic but varied choice so repeated lessons are not identical."""
    return EXAMPLES[sum(ord(c) for c in (topic or "")) % len(EXAMPLES)]


def pick_integral_example(topic: str) -> Dict:
    return INTEGRAL_EXAMPLES[sum(ord(c) for c in (topic or "")) % len(INTEGRAL_EXAMPLES)]


def _skip_set(n: int, max_rows: Optional[int]) -> set:
    if not max_rows or n <= max_rows:
        return set()
    return set(range(max_rows - 1, n - 1))


# ---------------------------------------------------------------------------
# Bisection
# ---------------------------------------------------------------------------
def bisection_table(f, a: float, b: float, tol: float = 1e-4, nmax: int = 60) -> List[Dict]:
    fa, fb = f(a), f(b)
    if fa == 0 or fb == 0 or fa * fb > 0:
        raise ValueError("f(a) and f(b) must have strictly opposite signs")
    rows = []
    for k in range(nmax):
        c = (a + b) / 2
        fc = f(c)
        half_w = (b - a) / 2
        rows.append({"k": k, "a": a, "b": b, "c": c, "fc": fc, "half_width": half_w})
        if fc == 0 or half_w < tol:
            break
        if fa * fc < 0:
            b, fb = c, fc
        else:
            a, fa = c, fc
    return rows


def bisection_markdown(rows: List[Dict], max_rows: Optional[int] = None) -> str:
    out = [
        "| k | $a_k$ | $b_k$ | $c_k$ | $f(c_k)$ | Sign | Keep |",
        "|---|---|---|---|---|---|---|",
    ]
    skip = _skip_set(len(rows), max_rows)
    for i, r in enumerate(rows):
        if i in skip:
            if i == min(skip):
                out.append("| … | … | … | … | … | … | … |")
            continue
        sign = "+" if r["fc"] > 0 else ("-" if r["fc"] < 0 else "0")
        if i < len(rows) - 1:
            nxt = rows[i + 1]
            keep = "left half" if nxt["b"] == r["c"] else "right half"
        else:
            keep = "stop"
        out.append(
            f"| {r['k']} | {r['a']:.6f} | {r['b']:.6f} | {r['c']:.6f} | {r['fc']:.6f} | {sign} | {keep} |"
        )
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Newton
# ---------------------------------------------------------------------------
def newton_table(f, df, x0: float, tol: float = 1e-8, nmax: int = 30) -> List[Dict]:
    rows, x = [], x0
    for k in range(nmax):
        fx, dfx = f(x), df(x)
        if dfx == 0:
            raise ValueError("f'(x) = 0, Newton step undefined")
        x_new = x - fx / dfx
        rows.append({"k": k, "x": x, "fx": fx, "dfx": dfx, "x_next": x_new, "err": abs(x_new - x)})
        if abs(x_new - x) < tol:
            break
        x = x_new
    return rows


def newton_markdown(rows: List[Dict], max_rows: Optional[int] = None) -> str:
    out = [
        "| k | $x_k$ | $f(x_k)$ | $f'(x_k)$ | $x_{k+1}$ | $\\lvert x_{k+1}-x_k\\rvert$ |",
        "|---|---|---|---|---|---|",
    ]
    skip = _skip_set(len(rows), max_rows)
    for i, r in enumerate(rows):
        if i in skip:
            if i == min(skip):
                out.append("| … | … | … | … | … | … |")
            continue
        out.append(
            f"| {r['k']} | {r['x']:.8f} | {r['fx']:.8f} | {r['dfx']:.8f} | {r['x_next']:.8f} | {r['err']:.2e} |"
        )
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Composite Simpson's Rule (Numerical Integration)
# ---------------------------------------------------------------------------
def simpson_table(f, a: float, b: float, n_panels: int = 6) -> List[Dict]:
    if n_panels < 2 or n_panels % 2 != 0:
        raise ValueError("Simpson's rule requires an even number of subintervals n >= 2")
    h = (b - a) / n_panels
    rows = []
    for i in range(n_panels + 1):
        xi = a + i * h
        fi = f(xi)
        if i == 0 or i == n_panels:
            weight = 1
        elif i % 2 == 1:
            weight = 4
        else:
            weight = 2
        rows.append({"i": i, "x": xi, "fx": fi, "weight": weight, "weighted": weight * fi})
    return rows


def simpson_approx(rows: List[Dict], a: float, b: float, n_panels: int) -> float:
    h = (b - a) / n_panels
    return (h / 3.0) * sum(r["weighted"] for r in rows)


def simpson_markdown(rows: List[Dict]) -> str:
    out = [
        "| $i$ | $x_i$ | $f(x_i)$ | Weight $w_i$ | $w_i f(x_i)$ |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        out.append(
            f"| {r['i']} | {r['x']:.6f} | {r['fx']:.6f} | {r['weight']} | {r['weighted']:.6f} |"
        )
    return "\n".join(out)


# ---------------------------------------------------------------------------
# High-level: build a "verified block" for a topic (or None)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Regula Falsi (False Position) and Secant
# ---------------------------------------------------------------------------
def falsi_table(f, a: float, b: float, tol: float = 1e-6, nmax: int = 60) -> List[Dict]:
    """False position: c = b - f(b)(b - a)/(f(b) - f(a)); keep the half where the sign changes.
    Stops when |f(c)| < tol or c stops moving."""
    fa, fb = f(a), f(b)
    if fa == 0 or fb == 0 or fa * fb > 0:
        raise ValueError("f(a) and f(b) must have strictly opposite signs")
    rows, prev = [], None
    for k in range(1, nmax + 1):
        c = b - fb * (b - a) / (fb - fa)
        fc = f(c)
        keep = "stop"
        rows.append({"k": k, "a": a, "b": b, "fa": fa, "fb": fb, "c": c, "fc": fc, "keep": keep})
        if abs(fc) < tol or (prev is not None and abs(c - prev) < tol * 1e-2):
            break
        if fa * fc < 0:
            b, fb = c, fc
            rows[-1]["keep"] = "replace b"
        else:
            a, fa = c, fc
            rows[-1]["keep"] = "replace a"
        prev = c
    return rows


def falsi_markdown(rows: List[Dict], max_rows: Optional[int] = 10) -> str:
    out = [
        "| k | $a$ | $b$ | $f(a)$ | $f(b)$ | $c = b - f(b)\\dfrac{b-a}{f(b)-f(a)}$ | $f(c)$ | Next step |",
        "|---|---|---|---|---|---|---|---|",
    ]
    skip = _skip_set(len(rows), max_rows)
    for i, r in enumerate(rows):
        if i in skip:
            if i == min(skip):
                out.append("| … | … | … | … | … | … | … | … |")
            continue
        out.append(
            f"| {r['k']} | {r['a']:.6f} | {r['b']:.6f} | {r['fa']:.6f} | {r['fb']:.6f} | {r['c']:.6f} | {r['fc']:.6f} | {r['keep']} |"
        )
    return "\n".join(out)


def secant_table(f, x0: float, x1: float, tol: float = 1e-8, nmax: int = 30) -> List[Dict]:
    rows = []
    for k in range(1, nmax + 1):
        f0, f1 = f(x0), f(x1)
        if f1 == f0:
            raise ValueError("f(x_k) = f(x_{k-1}): secant step undefined")
        x2 = x1 - f1 * (x1 - x0) / (f1 - f0)
        rows.append({"k": k, "x_prev": x0, "x": x1, "f_prev": f0, "fx": f1, "x_next": x2, "err": abs(x2 - x1)})
        if abs(x2 - x1) < tol:
            break
        x0, x1 = x1, x2
    return rows


def secant_markdown(rows: List[Dict], max_rows: Optional[int] = 10) -> str:
    out = [
        "| k | $x_{k-1}$ | $x_k$ | $f(x_{k-1})$ | $f(x_k)$ | $x_{k+1}$ | $\\lvert x_{k+1}-x_k\\rvert$ |",
        "|---|---|---|---|---|---|---|",
    ]
    skip = _skip_set(len(rows), max_rows)
    for i, r in enumerate(rows):
        if i in skip:
            if i == min(skip):
                out.append("| … | … | … | … | … | … | … |")
            continue
        out.append(
            f"| {r['k']} | {r['x_prev']:.8f} | {r['x']:.8f} | {r['f_prev']:.8f} | {r['fx']:.8f} | {r['x_next']:.8f} | {r['err']:.2e} |"
        )
    return "\n".join(out)


def root_method_kind(topic: str) -> Optional[str]:
    """Which code-checked numerical method a topic is about (None if it is not one of them)."""
    t = (topic or "").lower()
    if "regula" in t or "false position" in t or "falsi" in t:
        return "falsi"
    if "secant" in t:
        return "secant"
    if "bisection" in t:
        return "bisection"
    if "newton" in t and "law" not in t:
        return "newton"
    if "integration" in t or "simpson" in t or "integral" in t:
        return "simpson"
    return None


def build_verified_example(topic: str) -> Optional[Dict]:
    t = (topic or "").lower()
    kind = root_method_kind(topic)
    if kind == "falsi":
        ex = pick_example(topic)
        f = compile_expr(ex["expr"])
        rows = falsi_table(f, ex["a"], ex["b"])
        last = rows[-1]
        return {
            "kind": "falsi", "example": ex, "fa": f(ex["a"]), "fb": f(ex["b"]),
            "table_md": falsi_markdown(rows), "iterations": len(rows), "root": last["c"], "residual": last["fc"],
        }
    if kind == "secant":
        ex = pick_example(topic)
        f = compile_expr(ex["expr"])
        rows = secant_table(f, ex["a"], ex["b"])
        last = rows[-1]
        return {
            "kind": "secant", "example": ex, "table_md": secant_markdown(rows), "iterations": len(rows),
            "root": last["x_next"], "residual": f(last["x_next"]),
        }
    if "bisection" in t:
        ex = pick_example(topic)
        f = compile_expr(ex["expr"])
        tol = 1e-4
        rows = bisection_table(f, ex["a"], ex["b"], tol=tol)
        last = rows[-1]
        return {
            "kind": "bisection",
            "example": ex,
            "tol": tol,
            "fa": f(ex["a"]),
            "fb": f(ex["b"]),
            "table_md": bisection_markdown(rows),
            "iterations": len(rows),
            "root": last["c"],
            "residual": last["fc"],
            "final_half_width": last["half_width"],
            "stop_reason": (
                "exact root found" if last["fc"] == 0 else "interval half-width < tolerance"
            ),
        }

    if "newton" in t and "law" not in t:
        ex = pick_example(topic)
        f = compile_expr(ex["expr"])
        df = compile_expr(ex["deriv"])
        rows = newton_table(f, df, ex["x0"])
        last = rows[-1]
        return {
            "kind": "newton",
            "example": ex,
            "table_md": newton_markdown(rows),
            "iterations": len(rows),
            "root": last["x_next"],
            "residual": f(last["x_next"]),
        }

    if "integration" in t or "simpson" in t or "integral" in t:
        ex = pick_integral_example(topic)
        f = compile_expr(ex["expr"])
        n_panels = int(ex["n_panels"])
        rows = simpson_table(f, ex["a"], ex["b"], n_panels=n_panels)
        approx = simpson_approx(rows, ex["a"], ex["b"], n_panels)
        exact = float(ex["exact"])
        return {
            "kind": "simpson",
            "example": ex,
            "table_md": simpson_markdown(rows),
            "n_panels": n_panels,
            "step_h": (ex["b"] - ex["a"]) / n_panels,
            "approx": approx,
            "exact": exact,
            "abs_err": abs(approx - exact),
        }

    return None


# ---------------------------------------------------------------------------
# Self-check: any decimal the LLM writes next to f(...) can be re-verified
# ---------------------------------------------------------------------------
_CLAIM = re.compile(r"f\(\s*(-?\d+(?:\.\d+)?)\s*\)\s*=\s*(-?\d+(?:\.\d+)?)")


def find_wrong_claims(text: str, f, rel_tol: float = 0.02, abs_tol: float = 0.01) -> List[str]:
    """Return claims like 'f(2.5) = -4.875' in text that do not match f."""
    bad = []
    for m in _CLAIM.finditer(text or ""):
        x, claimed = float(m.group(1)), float(m.group(2))
        try:
            true = f(x)
        except Exception:
            continue
        if abs(true - claimed) > max(abs_tol, rel_tol * abs(true)):
            bad.append(f"{m.group(0)} (actual {true:.5f})")
    return bad


if __name__ == "__main__":
    for topic in ("Bisection Method", "Newton's Method", "Numerical Integration"):
        v = build_verified_example(topic)
        if v:
            print(topic, "->", v["example"]["expr"])
            print(v["table_md"], "\n")


# ---------------------------------------------------------------------------
# Helpers added for the topic pack and the chat tool
# ---------------------------------------------------------------------------
def numeric_derivative(f: Callable[[float], float], h: float = 1e-6) -> Callable[[float], float]:
    return lambda x: (f(x + h) - f(x - h)) / (2 * h)


def _latex_of(expr: str) -> str:
    out = expr.replace("**", "^").replace("*", " ")
    return re.sub(r"\b(sin|cos|tan|exp|ln|log|sqrt)\b", r"\\\1", out)


def pick_example_avoiding(avoid_text: str = "", salt: int = 0) -> Dict:
    norm = (avoid_text or "").replace(" ", "")
    for i in range(len(EXAMPLES)):
        ex = EXAMPLES[(salt + i) % len(EXAMPLES)]
        if ex["latex"].replace(" ", "") not in norm and ex["expr"].replace(" ", "") not in norm:
            return ex
    return EXAMPLES[salt % len(EXAMPLES)]


def custom_example(expr: str, a=None, b=None, x0=None) -> Dict:
    return {
        "expr": expr.replace("^", "**"),
        "latex": _latex_of(expr),
        "deriv": None,
        "deriv_latex": "f'(x)",
        "a": a,
        "b": b,
        "x0": x0,
    }


def _fmt(x: float) -> str:
    return f"{x:.6f}"


def bisection_steps(ex: Dict, tol: float = 1e-4, show: int = 3) -> Dict:
    f = compile_expr(ex["expr"])
    rows = bisection_table(f, ex["a"], ex["b"], tol=tol)
    a, b = ex["a"], ex["b"]
    fa, fb = f(a), f(b)
    steps = [
        f"Check the endpoints: $f({a:g})={_fmt(fa)}$ and $f({b:g})={_fmt(fb)}$. "
        f"They have opposite signs, so by the Intermediate Value Theorem a root lies in $[{a:g},{b:g}]$."
    ]
    for r in rows[:show]:
        side = "positive" if r["fc"] > 0 else "negative"
        keep_left = fa * r["fc"] < 0
        keep = f"[{r['a']:.6g},{r['c']:.6g}]" if keep_left else f"[{r['c']:.6g},{r['b']:.6g}]"
        steps.append(
            f"Iteration {r['k']}: $c={_fmt(r['c'])}$, $f(c)={_fmt(r['fc'])}$ ({side}). "
            f"The sign change is on the {'left' if keep_left else 'right'} half, so keep ${keep}$."
        )
        if keep_left:
            fb = r["fc"]
        else:
            fa = r["fc"]
    last = rows[-1]
    steps.append(
        f"Repeat until the stopping rule holds. After {len(rows)} iterations $c\\approx {_fmt(last['c'])}$ "
        f"with $f(c)\\approx {_fmt(last['fc'])}$."
    )
    return {
        "title": f"Bisection on $f(x)={ex['latex']}$ over $[{ex['a']:g},{ex['b']:g}]$",
        "steps": steps,
        "takeaway": f"Each step halves the interval; after {len(rows)} steps the error is at most {last['half_width']:.6f}.",
    }


def newton_steps(ex: Dict, tol: float = 1e-8, show: int = 3) -> Dict:
    f = compile_expr(ex["expr"])
    df = compile_expr(ex["deriv"]) if ex.get("deriv") else numeric_derivative(f)
    rows = newton_table(f, df, ex["x0"], tol=tol)
    steps = [
        f"Update rule: $x_{{k+1}}=x_k-\\dfrac{{f(x_k)}}{{f'(x_k)}}$ for $f(x)={ex['latex']}$, starting at $x_0={ex['x0']:g}$."
    ]
    for r in rows[:show]:
        steps.append(
            f"k={r['k']}: $f(x_k)={r['fx']:.6f}$, $f'(x_k)={r['dfx']:.6f}$, so $x_{{k+1}}={r['x_next']:.6f}$."
        )
    last = rows[-1]
    resid = f(last["x_next"])
    resid_txt = "0" if abs(resid) < 1e-12 else f"{resid:.2e}"
    steps.append(f"After {len(rows)} iterations $x\\approx {last['x_next']:.8f}$ and $f(x)\\approx {resid_txt}$.")
    return {
        "title": f"Newton's method on $f(x)={ex['latex']}$ from $x_0={ex['x0']:g}$",
        "steps": steps,
        "takeaway": "Near the root the number of correct digits roughly doubles each step (quadratic convergence).",
    }


def simpson_steps(ex: Dict) -> Dict:
    f = compile_expr(ex["expr"])
    n_panels = int(ex["n_panels"])
    rows = simpson_table(f, ex["a"], ex["b"], n_panels=n_panels)
    approx = simpson_approx(rows, ex["a"], ex["b"], n_panels)
    h = (ex["b"] - ex["a"]) / n_panels
    b_disp = ex.get("b_label") or f"{ex['b']:g}"
    steps = [
        f"Choose even subintervals $n={n_panels}$ on $[{ex['a']:g},{b_disp}]$ with step size $h=\\dfrac{{b-a}}{{n}}={h:.6f}$.",
        "Apply Simpson weights $1, 4, 2, 4, \\dots, 2, 4, 1$ to each node value $f(x_i)$.",
        f"Combine with $\\dfrac{{h}}{{3}}$ to obtain $\\int_{{{ex['a']:g}}}^{{{b_disp}}} ({ex['latex']})\\,dx \\approx {approx:.6f}$ (exact: {ex['exact']:.6f}).",
    ]
    return {
        "title": f"Simpson's Rule ($n={n_panels}$) on $f(x)={ex['latex']}$ over $[{ex['a']:g},{b_disp}]$",
        "steps": steps,
        "takeaway": f"Absolute error is $|I_{{\\text{{approx}}}} - I_{{\\text{{exact}}}}| = {abs(approx - ex['exact']):.2e}$.",
    }


def falsi_steps(ex: Dict, show: int = 3) -> Dict:
    f = compile_expr(ex["expr"])
    rows = falsi_table(f, ex["a"], ex["b"])
    steps = [
        f"Check the ends: $f({ex['a']:g})={_fmt(f(ex['a']))}$ and $f({ex['b']:g})={_fmt(f(ex['b']))}$ have opposite signs, so a root is trapped in $[{ex['a']:g},{ex['b']:g}]$."
    ]
    for r in rows[:show]:
        steps.append(
            f"Iteration {r['k']}: $c={_fmt(r['b'])}-({_fmt(r['fb'])})\\dfrac{{{_fmt(r['b'])}-{_fmt(r['a'])}}}{{{_fmt(r['fb'])}-({_fmt(r['fa'])})}}={_fmt(r['c'])}$, "
            f"$f(c)={_fmt(r['fc'])}$, so {r['keep'].replace('replace a', 'replace $a$ with $c$').replace('replace b', 'replace $b$ with $c$')}."
        )
    last = rows[-1]
    steps.append(f"After {len(rows)} iterations $c\\approx {_fmt(last['c'])}$ with $f(c)\\approx {last['fc']:.2e}$.")
    return {
        "title": f"Regula Falsi on $f(x)={ex['latex']}$ over $[{ex['a']:g},{ex['b']:g}]$",
        "steps": steps,
        "takeaway": "One end usually stays fixed while the other creeps towards the root; that is why it can be slower than expected.",
    }


def secant_steps(ex: Dict, show: int = 3) -> Dict:
    f = compile_expr(ex["expr"])
    rows = secant_table(f, ex["a"], ex["b"])
    steps = [f"Start with $x_0={ex['a']:g}$ and $x_1={ex['b']:g}$ (no sign condition needed)."]
    for r in rows[:show]:
        steps.append(f"k={r['k']}: $x_{{k+1}}={_fmt(r['x'])}-({_fmt(r['fx'])})\\dfrac{{{_fmt(r['x'])}-{_fmt(r['x_prev'])}}}{{{_fmt(r['fx'])}-({_fmt(r['f_prev'])})}}={_fmt(r['x_next'])}$.")
    last = rows[-1]
    steps.append(f"After {len(rows)} iterations $x\\approx {last['x_next']:.8f}$.")
    return {
        "title": f"Secant method on $f(x)={ex['latex']}$ from $x_0={ex['a']:g}$, $x_1={ex['b']:g}$",
        "steps": steps,
        "takeaway": "Like Newton's method but with a slope from the last two points, so no derivative is needed.",
    }


def verified_worked_examples(topic: str) -> Optional[List[Dict]]:
    """Two fully computed worked examples or None."""
    t = (topic or "").lower()
    first = pick_example(topic)
    second = EXAMPLES[(EXAMPLES.index(first) + 1) % len(EXAMPLES)]
    kind = root_method_kind(topic)
    if kind == "falsi":
        return [falsi_steps(first), falsi_steps(second)]
    if kind == "secant":
        return [secant_steps(first), secant_steps(second)]
    if "bisection" in t:
        return [bisection_steps(first), bisection_steps(second)]
    if "newton" in t and "law" not in t:
        return [newton_steps(first), newton_steps(second)]
    if "integration" in t or "simpson" in t or "integral" in t:
        f_int = pick_integral_example(topic)
        s_int = INTEGRAL_EXAMPLES[(INTEGRAL_EXAMPLES.index(f_int) + 1) % len(INTEGRAL_EXAMPLES)]
        return [simpson_steps(f_int), simpson_steps(s_int)]
    return None


def computed_quiz_question(topic: str) -> Optional[Dict]:
    """One multiple-choice question whose answer and distractors come from code."""
    t = (topic or "").lower()
    ex = pick_example(topic)
    f = compile_expr(ex["expr"])
    seed = sum(ord(c) for c in (topic or ""))

    if "bisection" in t:
        grid = [(k, k + 1) for k in range(-3, 5)]
        valid = [g for g in grid if f(g[0]) * f(g[1]) < 0]
        invalid = [g for g in grid if f(g[0]) * f(g[1]) > 0]
        if not valid or len(invalid) < 3:
            return None
        good = valid[seed % len(valid)]
        bad = [invalid[(seed + i * 2) % len(invalid)] for i in range(3)]
        bad = list(dict.fromkeys(bad))
        if len(bad) < 3:
            return None
        opts = [good] + bad
        text = lambda g: f"$[{g[0]},{g[1]}]$"
        return {
            "q": f"For $f(x)={ex['latex']}$, on which interval can you START the bisection method (i.e. $f(a)f(b)<0$)?",
            "options": [text(g) for g in opts],
            "correct": 0,
            "explain": (
                f"$f({good[0]})={f(good[0]):.4f}$ and $f({good[1]})={f(good[1]):.4f}$ have opposite signs, "
                f"so $[{good[0]},{good[1]}]$ brackets a root. The other intervals have endpoints with equal signs."
            ),
        }

    if "newton" in t and "law" not in t:
        df = compile_expr(ex["deriv"])
        x0 = ex["x0"]
        fx, dfx = f(x0), df(x0)
        correct = x0 - fx / dfx
        wrong = [x0 + fx / dfx, x0 - dfx / fx if fx else x0 - 1, x0 - fx]
        wrong = [w for w in wrong if abs(w - correct) > 1e-6]
        wrong = list(dict.fromkeys(round(w, 4) for w in wrong))[:3]
        if len(wrong) < 3:
            return None
        return {
            "q": f"For $f(x)={ex['latex']}$ with $x_0={x0:g}$, what is $x_1$ after ONE Newton step? (Use $f(x_0)={fx:.4f}$ and $f'(x_0)={dfx:.4f}$.)",
            "options": [f"${correct:.4f}$"] + [f"${w:.4f}$" for w in wrong],
            "correct": 0,
            "explain": f"$x_1=x_0-f(x_0)/f'(x_0)={x0:g}-({fx:.4f})/({dfx:.4f})={correct:.4f}$.",
        }

    if "integration" in t or "simpson" in t or "integral" in t:
        iex = pick_integral_example(topic)
        f_int = compile_expr(iex["expr"])
        n_p = int(iex["n_panels"])
        rows = simpson_table(f_int, iex["a"], iex["b"], n_panels=n_p)
        approx = simpson_approx(rows, iex["a"], iex["b"], n_p)
        b_disp = iex.get("b_label") or f"{iex['b']:g}"
        wrong_vals = [round(approx * 0.5, 4), round(approx * 1.25, 4), round(approx + 1.5, 4)]
        wrong_vals = [w for w in wrong_vals if abs(w - approx) > 1e-4]
        while len(wrong_vals) < 3:
            wrong_vals.append(round(approx + len(wrong_vals) + 0.75, 4))
        return {
            "q": f"Using composite Simpson's rule with $n={n_p}$ subintervals on $[{iex['a']:g},{b_disp}]$ for $f(x)={iex['latex']}$, which value is closest to the approximation?",
            "options": [f"${approx:.4f}$"] + [f"${w:.4f}$" for w in wrong_vals[:3]],
            "correct": 0,
            "explain": f"With $n={n_p}$ panels and weights $1,4,2,4,2,4,1$, Simpson's rule gives $\\approx {approx:.4f}$.",
        }

    return None