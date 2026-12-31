"""Make the five test PDFs. Contents are known, so reading them can be graded by code.

Needs reportlab, pillow, numpy and pypdfium2 (the separate PDF environment).
"""
import io

import numpy as np
import pypdfium2
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

IDEA = [
    "Video idea: Harbour Morning",
    "The clip lasts four seconds and has no spoken words. Fog lies over a small harbour just "
    "before sunrise. A wooden fishing boat with a red stripe enters from the left and moves "
    "slowly towards the pier.",
    "After two seconds the sun breaks through and the water turns gold. Three gulls take off "
    "from the pier. The camera follows the boat and never cuts.",
    "The finished application shows the clip on its start page, with a play button and a counter "
    "for the number of views.",
]
TURKISH = ("Sisli bir sabahta küçük balıkçı teknesi limana yaklaşıyor. Güneş doğarken üç martı "
           "iskeleden havalanıyor ve ışık suyun üzerinde ağır ağır yayılıyor.")
BUDGET = [["Scene", "Seconds", "Camera", "Light"], ["Fog", "1.5", "Static", "Blue"],
          ["Boat", "1.0", "Tracking", "Grey"], ["Sunrise", "1.5", "Tracking", "Gold"]]
PARTS = [["Part", "File", "Size", "Status"], ["Player", "player.js", "14 KB", "Ready"],
         ["Counter", "views.py", "3 KB", "Draft"], ["Clip", "harbour.mp4", "920 KB", "Missing"],
         ["Page", "index.html", "6 KB", "Ready"]]


def styles():
    if "Body" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Body", "C:/Windows/Fonts/arial.ttf"))
    return ParagraphStyle("body", fontName="Body", fontSize=11, leading=16, spaceAfter=8)


def table(rows, lines=True):
    style = [("FONTNAME", (0, 0), (-1, -1), "Body"), ("FONTSIZE", (0, 0), (-1, -1), 11)]
    if lines:
        style.append(("GRID", (0, 0), (-1, -1), 0.6, colors.black))
    return Table(rows, colWidths=[110] * len(rows[0]), rowHeights=22, style=style)


def digital(*blocks):
    out, body = io.BytesIO(), styles()
    story = []
    for b in blocks:
        story += [Paragraph(b, body) if isinstance(b, str) else b, Spacer(1, 8)]
    SimpleDocTemplate(out, pagesize=A4, invariant=1).build(story)
    return out.getvalue()


def scanned(pdf, dpi, angle, noise, blur, quality):
    """Turn a PDF into pictures of paper: slightly turned, noisy, with no text inside."""
    rng, out = np.random.default_rng(7), io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4, invariant=1)
    source = pypdfium2.PdfDocument(pdf)
    for page in source:
        img = page.render(scale=dpi / 72).to_pil().convert("L")
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
        img = img.filter(ImageFilter.GaussianBlur(blur))
        data = np.asarray(img, dtype=np.float32) * 0.9 + 12 + rng.normal(0, noise, img.size[::-1])
        jpeg = io.BytesIO()
        Image.fromarray(data.clip(0, 255).astype(np.uint8)).save(jpeg, "JPEG", quality=quality)
        c.drawImage(ImageReader(jpeg), 0, 0, *A4)
        c.showPage()
    c.save()
    return out.getvalue()


def joined(*pdfs):
    new, out = pypdfium2.PdfDocument.new(), io.BytesIO()
    for p in pdfs:
        new.import_pages(pypdfium2.PdfDocument(p))
    new.save(out)
    return out.getvalue()


def make_turkish():
    """Extra files in the same form as make(). They are not part of the five-file goal."""
    text = ["Video fikri: Liman Sabahı", TURKISH,
            "Şu görüntüler gerekli: kıyıdaki ışıklar, çığlık atan martılar, ahşap tekne ve "
            "gökyüzü."]
    page = digital(*text)
    return {"turkish-scan": (scanned(page, 200, 0.6, 6, 0.5, 80), text, [], [True]),
            "turkish-hard-scan": (scanned(page, 110, 1.8, 16, 0.7, 45), text, [], [True])}


def make():
    """name -> (pdf bytes, expected paragraphs, expected tables, which pages are scans)"""
    idea = digital(*IDEA)
    plan = digital("Scene plan", table(BUDGET), "Files of the application", table(PARTS, False))
    plan_text = ["Scene plan", "Files of the application"]
    hard = digital(*IDEA[:3], table(BUDGET))
    return {
        "1-text": (digital(*IDEA, TURKISH), [*IDEA, TURKISH], [], [False]),
        "2-tables": (plan, plan_text, [BUDGET, PARTS], [False]),
        "3-mixed": (joined(plan, scanned(idea, 200, 0.3, 4, 0.4, 85)), plan_text + IDEA,
                    [BUDGET, PARTS], [False, True]),
        "4-scan": (scanned(idea, 200, 0.6, 6, 0.5, 80), IDEA, [], [True]),
        "5-hard-scan": (scanned(hard, 110, 1.8, 16, 0.7, 45), IDEA[:3], [BUDGET], [True]),
    }
