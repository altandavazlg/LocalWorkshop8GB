"""Grade text read from the test PDFs. Standard library only."""
import difflib
import re

MIN_DIGITAL, MIN_SCAN = 0.99, 0.95


def words(text):
    return re.findall(r"\w+", text.lower())


def recall(expected, text):
    """Share of the expected words found in the right order."""
    want, got = words(" ".join(expected)), words(text)
    match = difflib.SequenceMatcher(None, want, got, autojunk=False)
    return sum(b.size for b in match.get_matching_blocks()) / max(len(want), 1)


def broken_rows(table, text):
    """Rows whose cells do not appear, in order, as one row of a Markdown table."""
    rows = [[" ".join(words(c)) for c in line.strip().strip("|").split("|")]
            for line in text.splitlines() if line.strip().startswith("|")]
    return [row for row in table if [" ".join(words(c)) for c in row] not in rows]


def grade(paragraphs, tables, scans, text):
    found = [recall([p], text) for p in paragraphs]
    everything = recall(paragraphs, text)
    bad = [row for t in tables for row in broken_rows(t, text)]
    limit = MIN_SCAN if any(scans) else MIN_DIGITAL
    return {"words_found": round(everything, 4), "worst_paragraph": round(min(found), 4),
            "limit": limit, "broken_table_rows": bad,
            "passed": everything >= limit and not bad}
