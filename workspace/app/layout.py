"""Puts back text that the PDF layout tool loses.

Docling keeps tables and headings, but treats text in coloured boxes as a picture and drops it.
The PDF's own text has everything, without the structure. So lines missing from the first are
added from the second.
"""
import re
from collections import Counter

PICTURE = "[Picture, not included in this text]"
HEADING = "Text from boxes or margins of this page:"


def words(text):
    return re.findall(r"\w{2,}", text)


def _pattern(line):
    return re.sub(r"\d+", "#", " ".join(line.split()))  # "Page 3 of 9" and "Page 4 of 9" are alike


def repeated_lines(pages):
    """Headers and footers: lines found on more than half of the pages (of four or more)."""
    if len(pages) < 4:
        return set()
    counts = Counter(p for text in pages for p in {_pattern(line) for line in text.splitlines()})
    return {p for p, n in counts.items() if p and n > len(pages) / 2}


def restore(layout, plain, repeated=()):
    """layout: the tool's Markdown. plain: the PDF's own text of the same page."""
    if not layout.replace("<!-- image -->", "").strip():
        return plain
    kept, lost = Counter(words(layout)), []
    layout = layout.replace("<!-- image -->", PICTURE)  # so the models know something is missing
    for line in plain.splitlines():
        own = words(line)
        if not own or _pattern(line) in repeated:
            continue
        missing = sum(kept[w] <= 0 for w in own)
        kept.subtract(own)  # a word kept once cannot stand for two lines
        if missing > len(own) / 2:
            lost.append(" ".join(line.split()))
    if not lost:
        return layout
    return layout.rstrip() + f"\n\n{HEADING}\n\n" + "\n".join(lost)
