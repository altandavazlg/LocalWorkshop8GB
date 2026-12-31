"""Finding text in conversations. Upper case, accents and the Turkish i make no difference."""
import re
import unicodedata

MARKS = re.compile("[\u0300-\u036f]")


def fold(text):
    text = unicodedata.normalize("NFKD", (text or "").casefold())
    return MARKS.sub("", text).replace("\u0131", "i")


def snippet(text, words, around=70):
    """The part of a text around the first word found, on one line."""
    text = " ".join(text.split())
    # Folding can change the length, so the place is looked up letter by letter.
    folded, origin = [], []
    for i, c in enumerate(text):
        f = fold(c)
        folded.append(f)
        origin += [i] * len(f)
    places = [p for p in map("".join(folded).find, words) if p >= 0]
    at = origin[min(places)] if places else 0
    start, end = max(0, at - around // 2), min(len(text), at + around)
    if start and " " in text[start:at]:
        start = text.index(" ", start) + 1
    return ("..." if start else "") + text[start:end] + ("..." if end < len(text) else "")


def search(db, query, limit=50):
    """Conversations in which one message, the title or a file name contains all words, newest first."""
    words = fold(query).split()[:10]
    if not words:
        return []
    db.con.create_function("has", 1, lambda text: all(w in fold(text) for w in words),
                           deterministic=True)
    found = {}
    for m in db.all("SELECT id, conversation_id, content FROM messages WHERE has(content)"
                    " ORDER BY id DESC"):
        hit = found.setdefault(m["conversation_id"], {"count": 0})
        hit["count"] += 1
        if hit["count"] == 1:
            hit.update(message=m["id"], text=snippet(m["content"], words))
    for f in db.all("SELECT conversation_id, name FROM files WHERE has(name)"):
        hit = found.setdefault(f["conversation_id"], {"count": 0})
        hit.setdefault("text", f"File: {f['name']}")
    out = []
    for c in db.all("SELECT *, has(title) AS named FROM conversations ORDER BY updated DESC"):
        if c["named"] or c["id"] in found:
            hit = found.get(c["id"], {"count": 0})
            out.append({"id": c["id"], "title": c["title"], "kind": c["kind"], "updated": c["updated"],
                        "count": hit["count"], "message": hit.get("message"), "text": hit.get("text")})
    return out[:limit]
