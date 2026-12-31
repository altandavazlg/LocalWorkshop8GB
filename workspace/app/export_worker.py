"""Writes a conversation as a Word or PDF file. Runs with the PDF environment's Python.

python -I export_worker.py OUTPUT.docx|OUTPUT.pdf   reads the conversation as JSON from its input
"""
import json
import os
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from markdown_it import MarkdownIt

GREY, BLUE = "5A6A70", "17525E"


def blocks(text):
    """Markdown as a flat list: (kind, details, runs). runs: [(text, set of bold/italic/code/strike)]"""
    out, lists, quote, style, table = [], [], 0, set(), None
    head = 0

    def runs(token):
        result, now = [], set()
        for t in token.children or ():
            if t.type in ("strong_open", "em_open", "s_open"):
                now.add(t.type[:-5])
            elif t.type in ("strong_close", "em_close", "s_close"):
                now.discard(t.type[:-6])
            elif t.type in ("softbreak", "hardbreak"):
                result.append(("\n" if t.type == "hardbreak" else " ", frozenset(now)))
            elif t.type == "image":
                result.append((f"[picture: {t.content}]", frozenset(now)))
            elif t.content:
                result.append((t.content, frozenset(now | ({"code"} if t.type == "code_inline" else set()))))
        return result

    # Raw HTML stays visible as text, and addresses are never opened.
    parser = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    for t in parser.parse(text):
        if t.type == "heading_open":
            head = int(t.tag[1])
        elif t.type == "heading_close":
            head = 0
        elif t.type in ("bullet_list_open", "ordered_list_open"):
            lists.append(int(t.attrGet("start") or 1) if t.type[0] == "o" else None)
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif t.type == "list_item_open":
            style.add("item")
        elif t.type == "blockquote_open":
            quote += 1
        elif t.type == "blockquote_close":
            quote -= 1
        elif t.type == "table_open":
            table = []
        elif t.type == "tr_open":
            table.append([])
        elif t.type == "table_close":
            out.append(("table", None, table))
            table = None
        elif t.type == "hr":
            out.append(("line", None, []))
        elif t.type in ("fence", "code_block"):
            out.append(("code", None, t.content.rstrip("\n")))
        elif t.type == "inline":
            if table is not None:
                table[-1].append(runs(t))
            elif head:
                out.append(("heading", head, runs(t)))
            elif lists:
                mark = None
                if "item" in style:
                    style.discard("item")
                    mark = "\u2022" if lists[-1] is None else f"{lists[-1]}."
                    if lists[-1] is not None:
                        lists[-1] += 1
                out.append(("item", (len(lists), mark), runs(t)))
            else:
                out.append(("quote" if quote else "text", None, runs(t)))
    return out


# Word

def word(data, path):
    from docx import Document
    from docx.enum.text import WD_TAB_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    # what XML cannot contain
    def fine(text):
        return re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", text)

    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Cm(2.2)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Segoe UI", Pt(10.5)
    normal.paragraph_format.space_after = Pt(6)
    for n in range(1, 5):
        s = doc.styles[f"Heading {n}"]
        s.font.name, s.font.size, s.font.color.rgb = "Segoe UI", Pt((16, 13, 11.5, 11)[n - 1]), RGBColor.from_string(BLUE)
        s.element.rPr.rFonts.set(qn("w:asciiTheme"), "")
        for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            s.element.rPr.rFonts.attrib.pop(qn(f"w:{a}"), None)

    def write(p, runs):
        for text, style in runs:
            r = p.add_run(fine(text))
            r.bold, r.italic = "strong" in style or None, "em" in style or None
            r.font.strike = "s" in style or None
            if "code" in style:
                r.font.name, r.font.size = "Consolas", Pt(9.5)
        return p

    def shade(properties, colour):
        e = OxmlElement("w:shd")
        for k, v in (("val", "clear"), ("color", "auto"), ("fill", colour)):
            e.set(qn(f"w:{k}"), v)
        properties.append(e)

    def small(text):
        r = doc.add_paragraph().add_run(fine(text))
        r.font.size, r.font.color.rgb = Pt(9), RGBColor.from_string(GREY)

    doc.core_properties.title, doc.core_properties.author = fine(data["title"])[:250], ""
    doc.add_heading(fine(data["title"]), 1)
    small(data["about"])
    for m in data["messages"]:
        doc.add_heading(fine(m["who"]), 2)
        for kind, detail, content in blocks(m["text"]):
            if kind == "heading":
                write(doc.add_heading("", min(detail + 2, 4)), content)
            elif kind == "item":
                depth, mark = detail
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.7 * depth)
                p.paragraph_format.space_after = Pt(3)
                if mark:
                    p.paragraph_format.first_line_indent = Cm(-0.6)
                    p.paragraph_format.tab_stops.add_tab_stop(Cm(0.7 * depth), WD_TAB_ALIGNMENT.LEFT)
                    p.add_run(mark + "\t")
                write(p, content)
            elif kind == "code":
                p = doc.add_paragraph()
                shade(p._p.get_or_add_pPr(), "F0F3F3")
                r = p.add_run(fine(content))
                r.font.name, r.font.size = "Consolas", Pt(9)
            elif kind == "table":
                width = max(map(len, content), default=0)
                if not width:
                    continue
                t = doc.add_table(rows=0, cols=width, style="Table Grid")
                for n, row in enumerate(content):
                    cells = t.add_row().cells
                    for cell, runs in zip(cells, row):
                        write(cell.paragraphs[0], [(x, s | {"strong"}) for x, s in runs] if n == 0 else runs)
                        cell.paragraphs[0].paragraph_format.space_after = Pt(2)
                        if n == 0:
                            shade(cell._tc.get_or_add_tcPr(), "EAF0F0")
                doc.add_paragraph()
            elif kind == "line":
                doc.add_paragraph("\u2014" * 12)
            else:
                p = write(doc.add_paragraph(), content)
                if kind == "quote":
                    p.paragraph_format.left_indent = Cm(0.8)
        for picture in m["pictures"]:
            doc.add_picture(picture, width=Cm(13))
        if m["note"]:
            small(m["note"])
    doc.save(path)


# PDF

def pdf(data, path):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFError, TTFont
    from reportlab.platypus import (HRFlowable, Image, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle, XPreformatted)

    folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    letters = {}
    for name, file in {"Main": "segoeui.ttf", "Main-B": "segoeuib.ttf", "Main-I": "segoeuii.ttf",
                       "Main-BI": "segoeuiz.ttf", "Code": "consola.ttf", "Symbol": "seguisym.ttf",
                       "East": "msyh.ttc", "Korean": "malgun.ttf"}.items():
        try:
            pdfmetrics.registerFont(TTFont(name, str(folder / file)))
            letters[name] = pdfmetrics.getFont(name).face.charToGlyph
        except (TTFError, OSError):
            if name == "Main":
                raise
    pdfmetrics.registerFontFamily("Main", "Main", *(n if n in letters else "Main"
                                                    for n in ("Main-B", "Main-I", "Main-BI")))

    def mark(text, font="Main"):
        """Letters the font does not have come from another font, or become a question mark."""
        out, now, piece = [], font, ""

        def close():
            if piece:
                e = escape(piece)
                out.append(e if now == font else f'<font name="{now}">{e}</font>')
        for c in text:
            if c in "\ufe0e\ufe0f\u200d\u200b":
                continue
            need = font
            if ord(c) >= 32 and ord(c) not in letters.get(font, ()):
                need = next((n for n in ("Main", "Symbol", "East", "Korean") if ord(c) in letters.get(n, ())), None)
                if need is None:
                    need, c = font, "?"
            if need != now:
                close()
                now, piece = need, ""
            piece += c
        close()
        return "".join(out)

    def markup(runs):
        out = ""
        for text, style in runs:
            code = "code" in style and "Code" in letters
            piece = mark(text, "Code" if code else "Main").replace("\n", "<br/>")
            if code:
                piece = f'<font name="Code" size="9">{piece}</font>'
            for name, tag in (("strong", "b"), ("em", "i"), ("s", "strike")):
                if name in style:
                    piece = f"<{tag}>{piece}</{tag}>"
            out += piece
        return out

    base = ParagraphStyle("base", fontName="Main", fontSize=10, leading=14.5, spaceAfter=6, alignment=TA_LEFT,
                          splitLongWords=1)

    def styled(**more):
        return ParagraphStyle("x", parent=base, **more)
    heads = {1: styled(fontName="Main-B", fontSize=17, leading=22, textColor=HexColor("#" + BLUE)),
             2: styled(fontName="Main-B", fontSize=12, leading=16, spaceBefore=12, keepWithNext=1, textColor=HexColor("#" + BLUE)),
             3: styled(fontName="Main-B", fontSize=11.5, leading=15, spaceBefore=6),
             4: styled(fontName="Main-B", fontSize=10.5, leading=14, spaceBefore=4)}
    little = styled(fontSize=8.5, leading=12, textColor=HexColor("#" + GREY))
    code = styled(fontName="Code" if "Code" in letters else "Main", fontSize=8.5, leading=11.5, backColor=HexColor("#F0F3F3"),
                  borderPadding=5, spaceBefore=6, spaceAfter=11)
    width = A4[0] - 4.4 * cm
    story = [Paragraph(mark(data["title"]), heads[1]), Paragraph(mark(data["about"]), little)]
    for m in data["messages"]:
        story.append(Paragraph(mark(m["who"]), heads[2]))
        for kind, detail, content in blocks(m["text"]):
            if kind == "heading":
                story.append(Paragraph(markup(content), heads[min(detail + 2, 4)]))
            elif kind == "item":
                depth, sign = detail
                story.append(Paragraph(markup(content), styled(leftIndent=16 * depth, bulletIndent=16 * depth - 13, spaceAfter=3),
                                       bulletText=sign))
            elif kind == "code":
                rows = []
                for row in content.expandtabs(4).split("\n"):  # long lines are wrapped, not cut off
                    rows += [row[i:i + 98] for i in range(0, len(row), 98)] or [""]
                for i in range(0, len(rows), 50):
                    story.append(XPreformatted(mark("\n".join(rows[i:i + 50]), code.fontName), code))
            elif kind == "table":
                columns = max(map(len, content), default=0)
                if not columns:
                    continue
                cell = styled(fontSize=9, leading=12, spaceAfter=0)
                rows = [[Paragraph(("<b>%s</b>" if n == 0 else "%s") % markup(c), cell) for c in row]
                        + [""] * (columns - len(row)) for n, row in enumerate(content)]
                longest = [max(min(40, sum(len(t) for t, _ in row[c])) if c < len(row) else 0 for row in content) + 4
                           for c in range(columns)]
                t = Table(rows, [width * n / sum(longest) for n in longest], repeatRows=1, spaceAfter=10,
                          spaceBefore=4)
                t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, HexColor("#C5CFD0")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("BACKGROUND", (0, 0), (-1, 0), HexColor("#EAF0F0"))]))
                story.append(t)
            elif kind == "line":
                story.append(HRFlowable(width="100%", color=HexColor("#C5CFD0"), spaceBefore=4, spaceAfter=8))
            else:
                story.append(Paragraph(markup(content), styled(leftIndent=18, textColor=HexColor("#" + GREY)) if kind == "quote" else base))
        for picture in m["pictures"]:
            w, h = ImageReader(picture).getSize()
            scale = min(13 * cm / w, 16 * cm / h)
            story += [Image(picture, w * scale, h * scale), Spacer(1, 6)]
        if m["note"]:
            story.append(Paragraph(mark(m["note"]), little))

    def number(canvas, doc):
        canvas.setFont("Main", 8)
        canvas.setFillColor(HexColor("#" + GREY))
        canvas.drawRightString(A4[0] - 2.2 * cm, 1.2 * cm, str(doc.page))
    SimpleDocTemplate(path, pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm, topMargin=2 * cm,
                      bottomMargin=2 * cm, title=data["title"], author="").build(story, onFirstPage=number, onLaterPages=number)


if __name__ == "__main__":
    conversation = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    (word if sys.argv[1].endswith(".docx") else pdf)(conversation, sys.argv[1])
