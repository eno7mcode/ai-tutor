"""Turn a lesson (the same markdown the app shows) into a clean A4 PDF on the server.

Why on the server: phones are far too slow at "photographing" a long lesson in the browser. Here the PDF is real
text (small file, searchable, sharp at any zoom) and every maths formula is drawn by matplotlib's mathtext.
Typical lesson: 20-30 pages in a few seconds.

Supported markdown (everything the lesson writer produces): #/##/### headings, paragraphs, **bold**, *italic*,
`code`, [links](url), - bullets, 1. numbered lists, | tables |, > callouts (💡 ⚠️ 🎯 🌍), ``` code blocks ```,
--- rules, inline $maths$ and display $$maths$$ (also \\( \\) and \\[ \\]).
"""
import html
import io
import os
import re
from functools import lru_cache

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")  # containers often have no writable home folder

import matplotlib  # noqa: E402

matplotlib.use("Agg")
from matplotlib import font_manager, mathtext  # noqa: E402
from matplotlib.font_manager import FontProperties  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.enums import TA_CENTER  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle  # noqa: E402
from reportlab.lib.units import cm  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402
from reportlab.platypus import (  # noqa: E402
    HRFlowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
    XPreformatted,
)

matplotlib.rcParams["mathtext.fontset"] = "dejavusans"

# ---------------------------------------------------------------- fonts (DejaVu ships inside matplotlib)
_FONT_DIR = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf")
_FONTS_READY = False


def _fonts():
    global _FONTS_READY
    if _FONTS_READY:
        return
    for name, file in [
        ("DV", "DejaVuSans.ttf"),
        ("DV-B", "DejaVuSans-Bold.ttf"),
        ("DV-I", "DejaVuSans-Oblique.ttf"),
        ("DV-BI", "DejaVuSans-BoldOblique.ttf"),
        ("DVMono", "DejaVuSansMono.ttf"),
    ]:
        pdfmetrics.registerFont(TTFont(name, os.path.join(_FONT_DIR, file)))
    pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV-I", boldItalic="DV-BI")
    _FONTS_READY = True


INK = colors.HexColor("#111827")
MUTED = colors.HexColor("#6b7280")
ACCENT = colors.HexColor("#4c3fd1")
CALLOUTS = {  # emoji -> (background, left bar)
    "💡": ("#eef2ff", "#6d5efc"),
    "⚠": ("#fff7ed", "#f59e0b"),
    "🎯": ("#ecfdf5", "#10b981"),
    "🌍": ("#eff6ff", "#3b82f6"),
}


def _styles():
    base = dict(fontName="DV", textColor=INK)
    return {
        "title": ParagraphStyle("title", fontName="DV-B", fontSize=24, leading=29, textColor=INK, spaceAfter=4),
        "subtitle": ParagraphStyle("subtitle", fontName="DV", fontSize=9.5, leading=13, textColor=MUTED, spaceAfter=10),
        "h1": ParagraphStyle("h1", fontName="DV-B", fontSize=18, leading=23, textColor=INK, spaceBefore=14, spaceAfter=6),
        "h2": ParagraphStyle("h2", fontName="DV-B", fontSize=15, leading=19, textColor=ACCENT, spaceBefore=14, spaceAfter=6),
        "h3": ParagraphStyle("h3", fontName="DV-B", fontSize=12.5, leading=16, textColor=INK, spaceBefore=10, spaceAfter=4),
        "body": ParagraphStyle("body", fontSize=10.5, leading=15.5, spaceAfter=5, **base),
        "li": ParagraphStyle("li", fontSize=10.5, leading=15, spaceAfter=2.5, leftIndent=16, bulletIndent=4, **base),
        "cell": ParagraphStyle("cell", fontSize=9, leading=12, **base),
        "cellh": ParagraphStyle("cellh", fontName="DV-B", fontSize=9, leading=12, textColor=INK),
        "code": ParagraphStyle("code", fontName="DVMono", fontSize=8.5, leading=11.5, textColor=INK),
        "ref": ParagraphStyle("ref", fontSize=8.5, leading=11.5, textColor=MUTED, spaceAfter=2, **{k: v for k, v in base.items() if k != "textColor"}),
        "formula_text": ParagraphStyle("formula_text", fontName="DVMono", fontSize=9.5, leading=13, alignment=TA_CENTER, textColor=INK),
    }


# ---------------------------------------------------------------- maths -> picture
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\uFE0F\u200D]")


def _to_mathtext(tex: str) -> str:
    """Make common LaTeX understandable to matplotlib's mathtext (a large LaTeX subset)."""
    t = tex.strip()
    t = re.sub(r"\\[dt]frac", r"\\frac", t)
    t = re.sub(r"\\frac\s*(\d)\s*(\d)", r"\\frac{\1}{\2}", t)  # \frac13 -> \frac{1}{3}
    t = re.sub(r"\\(text|textbf|textrm|operatorname|mbox)\s*\{", r"\\mathrm{", t)
    t = t.replace("\\lvert", "|").replace("\\rvert", "|").replace("\\lVert", "\\Vert").replace("\\rVert", "\\Vert")
    t = re.sub(r"\\(displaystyle|textstyle|limits|nolimits|!)", "", t)
    t = re.sub(r"\\boxed\s*\{", "{", t)
    t = re.sub(r"\\(qquad)", r"\\quad", t)
    t = t.replace("\\dots", "\\ldots").replace("\\le ", "\\leq ").replace("\\ge ", "\\geq ")
    t = t.replace("&", "")
    t = t.replace("%", "\\%") if "\\%" not in t else t
    return t


@lru_cache(maxsize=2048)
def _formula_png(tex: str, size: float, color: str = "#111827"):
    """Render one formula. Returns (png bytes, width_pt, height_pt, depth_pt) or None if mathtext can't draw it."""
    try:
        buf = io.BytesIO()
        prop = FontProperties(size=size)
        depth = mathtext.math_to_image(f"${_to_mathtext(tex)}$", buf, prop=prop, dpi=220, format="png", color=color)
        buf.seek(0)
        from PIL import Image as PILImage

        with PILImage.open(io.BytesIO(buf.getvalue())) as im:
            w_px, h_px = im.size
        scale = 72.0 / 220.0
        return buf.getvalue(), w_px * scale, h_px * scale, float(depth) * scale
    except Exception:
        return None


_SUPER = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "theta": "θ",
    "lambda": "λ", "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "omega": "ω",
    "Delta": "Δ", "Sigma": "Σ", "Omega": "Ω", "approx": "≈", "times": "×", "cdot": "·", "le": "≤", "leq": "≤",
    "ge": "≥", "geq": "≥", "neq": "≠", "infty": "∞", "to": "→", "rightarrow": "→", "Rightarrow": "⇒", "pm": "±",
    "sqrt": "√", "sum": "Σ", "int": "∫", "partial": "∂", "in": "∈", "ldots": "…", "cdots": "⋯",
}


def _plain_math(tex: str) -> str:
    """Last-resort readable text for a formula mathtext could not draw."""
    t = re.sub(r"\\(begin|end)\{[A-Za-z*]+\}", " ", tex)
    t = re.sub(r"\\[,;:! ]|\\q?quad", " ", t)
    t = t.replace("\\\\", "; ").replace("&", ", ")
    t = re.sub(r"\\[dt]?frac\s*(\d)\s*(\d)", r"\1/\2", t)
    t = re.sub(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", t)
    t = re.sub(r"\\sqrt\{([^{}]*)\}", r"√(\1)", t)
    t = re.sub(r"\\(text|mathrm|operatorname)\{([^{}]*)\}", r"\2", t)
    t = re.sub(r"\\([A-Za-z]+)", lambda m: _GREEK.get(m.group(1), ""), t)
    t = re.sub(r"\^\{([^{}]*)\}", lambda m: m.group(1).translate(_SUPER), t)
    t = re.sub(r"\^(\w)", lambda m: m.group(1).translate(_SUPER), t)
    t = re.sub(r"_\{([^{}]*)\}", lambda m: m.group(1).translate(_SUB), t)
    t = re.sub(r"_(\w)", lambda m: m.group(1).translate(_SUB), t)
    t = t.replace("{", "").replace("}", "")
    return re.sub(r"\s{2,}", " ", t).strip(" ,;")


class _ImgStore:
    """reportlab's <img> needs a file path: keep each formula picture in a temp folder for this one PDF."""

    def __init__(self):
        import tempfile

        self.dir = tempfile.mkdtemp(prefix="sp_pdf_")
        self.n = 0
        self.paths = {}

    def path_for(self, data: bytes) -> str:
        key = hash(data)
        if key not in self.paths:
            self.n += 1
            p = os.path.join(self.dir, f"f{self.n}.png")
            with open(p, "wb") as fh:
                fh.write(data)
            self.paths[key] = p
        return self.paths[key]

    def cleanup(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- inline markdown -> reportlab markup
# $maths$: no space just inside the dollars and no digit right after the closing one, so "$5 and $10" stays money
_INLINE = re.compile(r"(\$(?=\S)[^$\n]+?(?<=\S)\$(?!\d)|`[^`\n]+`)")


def _inline(text: str, store: _ImgStore, size: float = 10.5) -> str:
    """Markdown line -> reportlab markup. Formulas and code are swapped for placeholders first, so **bold** and
    *italic* still work when they contain a formula (e.g. **Step 1: compute $f(0)$.**)."""
    text = _EMOJI.sub("", text)
    pieces = []

    def keep(markup: str) -> str:
        pieces.append(markup)
        return f"\u0000{len(pieces) - 1}\u0000"

    def repl(m):
        part = m.group(0)
        if part.startswith("$"):
            tex = part[1:-1]
            r = _formula_png(tex, size)
            if r:
                png, w, h, depth = r
                return keep(f'<img src="{store.path_for(png)}" width="{w:.2f}" height="{h:.2f}" valign="{-depth:.2f}"/>')
            return keep(f'<font name="DVMono">{html.escape(_plain_math(tex))}</font>')
        return keep(f'<font name="DVMono" backColor="#f3f4f6">{html.escape(part[1:-1])}</font>')

    s = _INLINE.sub(repl, text)
    s = html.escape(s, quote=False)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<link href="\2" color="#4c3fd1"><u>\1</u></link>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<i>\1</i>", s)
    s = s.replace("**", "")  # an unmatched ** left by the writer: hide it rather than print it
    return re.sub("\u0000(\\d+)\u0000", lambda m: pieces[int(m.group(1))], s)


def _normalise_math(md: str) -> str:
    md = re.sub(r"\\\[(.*?)\\\]", lambda m: "\n$$\n" + m.group(1).strip() + "\n$$\n", md, flags=re.S)
    md = re.sub(r"\\\((.*?)\\\)", lambda m: "$" + m.group(1).strip() + "$", md, flags=re.S)
    # "$$ x = 1 $$" written on one line -> own block
    md = re.sub(r"(?m)^\s*\$\$(.+?)\$\$\s*$", lambda m: "$$\n" + m.group(1).strip() + "\n$$", md)
    return md


def _display_math(tex: str, store: _ImgStore, st, max_w: float):
    lines = [ln for ln in re.split(r"\\\\", re.sub(r"\\(begin|end)\{(aligned|align\*?|gather\*?|cases|array)\}(\{[^}]*\})?", "", tex)) if ln.strip()]
    flows = []
    for ln in lines or [tex]:
        r = _formula_png(ln, 13)
        if r:
            png, w, h, _ = r
            if w > max_w:  # very long formula: shrink to fit the page
                h, w = h * max_w / w, max_w
            img = Image(store.path_for(png), width=w, height=h)
            img.hAlign = "CENTER"
            flows.append(img)
        else:
            flows.append(Paragraph(html.escape(_plain_math(ln)), st["formula_text"]))
    return [Spacer(1, 4), *flows, Spacer(1, 6)]


# ---------------------------------------------------------------- block parser
def _table(rows, store, st, width):
    cells = []
    for r in rows:
        parts = [c.strip() for c in r.strip().strip("|").split("|")]
        cells.append(parts)
    cells = [c for c in cells if not all(re.fullmatch(r":?-{2,}:?", x or "") for x in c)]
    if not cells:
        return []
    ncol = max(len(c) for c in cells)
    data = []
    for i, row in enumerate(cells):
        row = row + [""] * (ncol - len(row))
        data.append([Paragraph(_inline(c, store, 9), st["cellh" if i == 0 else "cell"]) for c in row])
    t = Table(data, colWidths=[width / ncol] * ncol, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [Spacer(1, 4), t, Spacer(1, 8)]


def _callout(text, store, st, width):
    emoji = next((e for e in CALLOUTS if e in text), "💡")
    bg, bar = CALLOUTS[emoji]
    p = Paragraph(_inline(text, store), st["body"])
    t = Table([[p]], colWidths=[width])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)),
                ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor(bar)),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [Spacer(1, 3), t, Spacer(1, 7)]


def markdown_to_flowables(md: str, store: _ImgStore, st, width: float):
    lines = _normalise_math(md or "").split("\n")
    out, para = [], []
    i = 0

    def flush():
        if para:
            out.append(Paragraph(_inline(" ".join(x.strip() for x in para), store), st["body"]))
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            flush()
            i += 1
            continue
        if s.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            box = XPreformatted(html.escape("\n".join(code)), st["code"])
            t = Table([[box]], colWidths=[width])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f3f4f6")), ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
            out += [Spacer(1, 3), t, Spacer(1, 7)]
            continue
        if s == "$$" or (s.startswith("$$") and not s.endswith("$$")):
            flush()
            tex = [s[2:]] if s != "$$" else []
            i += 1
            while i < len(lines) and not lines[i].strip().endswith("$$") and not re.match(r"#{1,6}\s", lines[i].strip()):
                tex.append(lines[i])
                i += 1
            if i < len(lines) and lines[i].strip().endswith("$$"):
                tex.append(lines[i].strip()[:-2])
                i += 1
            out += _display_math(" ".join(tex), store, st, width)
            continue
        m = re.match(r"(#{1,6})\s+(.*)", s)
        if m:
            flush()
            level = len(m.group(1))
            style = st["h1"] if level == 1 else st["h2"] if level == 2 else st["h3"]
            out.append(Paragraph(_inline(m.group(2), store, style.fontSize), style))
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", s):
            flush()
            out.append(HRFlowable(width="100%", color=colors.HexColor("#e5e7eb"), spaceBefore=6, spaceAfter=6))
            i += 1
            continue
        if s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i])
                i += 1
            out += _table(rows, store, st, width)
            continue
        if s.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out += _callout(" ".join(quote), store, st, width)
            continue
        m = re.match(r"(\s*)([-*•]|\d+[.)])\s+(.*)", line)
        if m:
            flush()
            indent = len(m.group(1).replace("\t", "    ")) // 2
            bullet = "•" if m.group(2) in "-*•" else m.group(2).rstrip(")").rstrip(".") + "."
            text = [m.group(3)]
            i += 1
            while (
                i < len(lines)
                and lines[i].strip()
                and not re.match(r"\s*([-*•]|\d+[.)])\s+", lines[i])
                and not re.match(r"\s*(#{1,6}\s|\||>|\$\$|```)", lines[i])
                and not re.match(r"\*\*[^*]+:\*\*", lines[i])  # a new "**Answer:**"-style line starts after the list
            ):
                text.append(lines[i].strip())
                i += 1
            style = ParagraphStyle(f"li{indent}", parent=st["li"], leftIndent=16 + 14 * indent, bulletIndent=4 + 14 * indent)
            out.append(Paragraph(_inline(" ".join(text), store), style, bulletText=bullet))
            continue
        para.append(line)
        i += 1
    flush()
    return out


def build_lesson_pdf(title: str, subtitle: str, markdown: str, sources=None, videos=None) -> bytes:
    _fonts()
    st = _styles()
    store = _ImgStore()
    buf = io.BytesIO()
    margin = 1.8 * cm
    width = A4[0] - 2 * margin
    clean_title = _EMOJI.sub("", title or "Lesson").strip() or "Lesson"

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setFont("DV", 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(margin, A4[1] - 1.1 * cm, f"StudyPilot · {clean_title}"[:110])
        canvas.drawRightString(A4[0] - margin, 1.0 * cm, f"page {doc.page}")
        canvas.restoreState()

    try:
        doc = SimpleDocTemplate(
            buf, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
            title=f"{clean_title} - StudyPilot", author="StudyPilot",
        )
        story = [Paragraph(html.escape(clean_title), st["title"])]
        if subtitle:
            story.append(Paragraph(html.escape(_EMOJI.sub("", subtitle)), st["subtitle"]))
        story.append(HRFlowable(width="100%", color=ACCENT, thickness=1.5, spaceAfter=8))
        story += markdown_to_flowables(markdown, store, st, width)
        refs = [s for s in (sources or []) if isinstance(s, dict)][:15]
        vids = [v for v in (videos or []) if isinstance(v, dict)][:10]
        if refs or vids:
            block = [Paragraph("References and videos", st["h2"])]
            for n, s in enumerate(refs, 1):
                block.append(Paragraph(f"[{n}] {html.escape(str(s.get('title') or s.get('source') or ''))} — "
                                       f'<link href="{html.escape(str(s.get("url", "")))}" color="#4c3fd1">{html.escape(str(s.get("url", "")))}</link>', st["ref"]))
            for n, v in enumerate(vids, 1):
                ch = f" ({html.escape(str(v.get('channel')))})" if v.get("channel") else ""
                block.append(Paragraph(f"[V{n}] {html.escape(str(v.get('title', '')))}{ch} — "
                                       f'<link href="{html.escape(str(v.get("url", "")))}" color="#4c3fd1">{html.escape(str(v.get("url", "")))}</link>', st["ref"]))
            story.append(KeepTogether(block[:3]))
            story += block[3:]
        doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
        return buf.getvalue()
    finally:
        store.cleanup()