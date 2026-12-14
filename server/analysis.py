"""Chat parsing and texting-pattern analysis (a Python port of the web app's logic).

Everything here is pure: it takes messages in, returns numbers out, and never
stores anything. Messages are dicts: {"t": epoch_ms, "s": sender, "x": text}.
Optional metadata keys: "words", "emoji", "question", "sentiment".
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from statistics import median as _median

MIN = 60_000
HOUR = 60 * MIN
DAY = 24 * HOUR
NEW_CONVO = 8 * HOUR
HOSTILE = re.compile(r"\b(stupid|idiot|dumb(ass)?|bitch|pathetic|ugly|worthless|loser|moron|shut (up|your)|kill yourself|kys|piece of shit|fuck (you|off)|you'?re (fucking )?blocked|block you)\b", re.I)
LAUGH = re.compile(r"\b(lol|lmao|lmfao|haha+|hehe+|jk|jp)\b|😂|🤣|💀|😭|😆", re.I)  # "shut up lol" is a joke, not hostility

POS = set("love loved lovely amazing great good happy fun excited awesome sweet best haha hahaha lol yes yay "
          "definitely glad miss beautiful perfect thanks thank enjoy enjoyed hilarious wonderful cute proud "
          "fantastic absolutely course adorable lifesaver deal funny".split())
NEG = set("sorry busy tired ugh sad bad hate annoyed upset stressed slammed whatever fine ok k meh crazy mad noted fuck fucked fucking asshole immature dumbass wuss idiot stupid shit uncomfortable pressured pressure weird rude gross creepy annoying".split())
HEDGES = [re.compile(p, re.I) for p in (r"\bmaybe\b", r"\bnot sure\b", r"we'?ll see", r"\bidk\b", r"\blater\b", r"\bbusy\b")]
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
WORD = re.compile(r"[a-z']+")

RE_ISO = re.compile(r"^\[?(\d{4})-(\d{2})-(\d{2})[ T,]+(\d{1,2}):(\d{2})(?::\d{2})?\]?\s*[-–]?\s*([^:\n]{1,40}?):\s(.*)$")
RE_US = re.compile(r"^\[?(\d{1,2})/(\d{1,2})/(\d{2,4}),?\s+(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp]\.?[Mm]\.?)?\]?\s*[-–]?\s*([^:\n]{1,40}?):\s(.*)$")


def median(xs):
    xs = [x for x in xs if x is not None]
    return _median(xs) if xs else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def parse_chat(raw: str) -> list[dict]:
    """Parse a WhatsApp export or '[YYYY-MM-DD HH:MM] Name: text' lines."""
    msgs: list[dict] = []
    raw = raw.replace(" ", " ").replace(" ", " ").replace("‎", "")
    for line in raw.splitlines():
        if not line.strip():
            continue
        t = s = x = None
        m = RE_ISO.match(line)
        if m:
            y, mo, d, h, mi = (int(v) for v in m.groups()[:5])
            t, s, x = _ms(datetime(y, mo, d, h, mi)), m.group(6), m.group(7)
        else:
            m = RE_US.match(line)
            if m:
                a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if y < 100:
                    y += 2000
                mo, d = (b, a) if a > 12 else (a, b)
                h, ap = int(m.group(4)), (m.group(6) or "").lower()
                if ap.startswith("p") and h < 12:
                    h += 12
                if ap.startswith("a") and h == 12:
                    h = 0
                try:
                    t = _ms(datetime(y, mo, d, h, int(m.group(5))))
                except ValueError:
                    t = None
                s, x = m.group(7), m.group(8)
        if t is not None:
            if x.strip().lower() == "<media omitted>":
                continue
            msgs.append({"t": t, "s": s.strip(), "x": x.strip()[:1000]})
        elif msgs:
            msgs[-1]["x"] = (msgs[-1]["x"] + "\n" + line.strip())[:1000]
    msgs.sort(key=lambda m: m["t"])
    return msgs


def features(m: dict) -> dict:
    text = m.get("x") or ""
    words = WORD.findall(text.lower())
    pos = sum(w in POS for w in words)
    neg = sum(w in NEG for w in words)
    emo = m.get("emoji") if m.get("emoji") is not None else len(EMOJI.findall(text))
    ex = min(2, text.count("!"))
    hedge = sum(bool(r.search(text)) for r in HEDGES)
    dot = 1 if re.fullmatch(r"[a-z ,']{1,20}\.", text.strip(), re.I) else 0
    n_words = m.get("words") if m.get("words") is not None else len(words) or (1 if emo else 0)
    q = m.get("question") if m.get("question") is not None else ("?" in text)
    base = m["sentiment"] * 2.5 if m.get("sentiment") is not None else pos - neg - 0.6 * hedge - 0.5 * dot
    warm = base + 0.6 * emo + 0.4 * ex + min(1, n_words / 12) * 0.5
    return {**m, "words": n_words, "q": bool(q), "emo": emo, "hedge": hedge, "dot": dot, "warm": warm}


def _stats(msgs, people, days):
    inits = [m for m in msgs if m["init"]]
    out = {}
    for p in people:
        mine = [m for m in msgs if m["s"] == p]
        out[p] = {
            "n": len(mine),
            "per_day": len(mine) / days,
            "reply_min": median([m["reply"] / MIN for m in mine if m["reply"] is not None]),
            "words": mean([m["words"] for m in mine]),
            "warmth": mean([m["warm"] for m in mine]),
            "question_rate": (sum(m["q"] for m in mine) / len(mine)) if mine else 0,
            "starts_share": (sum(m["s"] == p for m in inits) / len(inits)) if inits else 0,
        }
    return out


def pace(msgs, person):
    """Find where someone's reply pace changed the most (best single split point)."""
    rs = [(m["t"], m["reply"] / MIN) for m in msgs if m["s"] == person and m["reply"] is not None]
    if len(rs) < 8:
        return {"replies": len(rs), "kind": "few", "typical_min": median([d for _, d in rs])}
    best = None
    for k in range(4, len(rs) - 3):
        b, a = median([d for _, d in rs[:k]]), median([d for _, d in rs[k:]])
        score = abs(math.log((a + 1) / (b + 1)))
        if best is None or score > best[0]:
            best = (score, k, b, a)
    _, k, b, a = best
    ratio = (a + 1) / (b + 1)
    return {"replies": len(rs), "kind": "slowed" if ratio >= 2 else "faster" if ratio <= 0.5 else "steady",
            "before_min": b, "after_min": a, "changed_at": rs[k][0], "typical_min": median([d for _, d in rs]),
            "recent_min": median([d for _, d in rs[-5:]])}


def analyze(messages: list[dict]) -> dict:
    msgs = [features(m) for m in sorted(messages, key=lambda m: m["t"])]
    for i, m in enumerate(msgs):
        prev = msgs[i - 1] if i else None
        m["i"] = i
        m["init"] = prev is None or (m["t"] - prev["t"]) >= NEW_CONVO
        m["reply"] = (m["t"] - prev["t"]) if prev and prev["s"] != m["s"] and not m["init"] else None
    people = sorted({m["s"] for m in msgs}, key=lambda p: -sum(m["s"] == p for m in msgs))[:2]
    enough = len(msgs) >= 6 and len(people) == 2
    if not msgs:
        return {"messages": [], "people": [], "enough": False}
    t0, t1 = msgs[0]["t"], msgs[-1]["t"]
    mid, days = msgs[len(msgs) // 2]["t"], max(1, (t1 - t0) / DAY)   # halves split by message count
    first = [m for m in msgs if m["t"] < mid]
    second = [m for m in msgs if m["t"] >= mid]
    result = {
        "messages": msgs, "people": people, "enough": enough, "start": t0, "end": t1,
        "whole": _stats(msgs, people, days),
        "first_half": _stats(first, people, max(1, (mid - t0) / DAY)),
        "second_half": _stats(second, people, max(1, (t1 - mid) / DAY)),
        "pace": {p: pace(msgs, p) for p in people},
    }
    short = enough and (len(msgs) < 20 or (t1 - t0) < 2 * HOUR) or enough and any(sum(m["s"] == p for m in half) < 3 for p in people for half in (first, second))
    result["short"] = short
    result["changes"] = changes(result) if enough and not short else []
    result["verdict"] = verdict(result)
    return result


def changes(r) -> list[dict]:
    out = []
    for p in r["people"]:
        e, n = r["first_half"][p], r["second_half"][p]
        if e["reply_min"] is not None and n["reply_min"] is not None:
            ratio = n["reply_min"] / max(e["reply_min"], 0.5)
            if ratio >= 1.6 or ratio <= 0.6:
                out.append({"who": p, "what": "reply time", "dir": -1 if ratio >= 1.6 else 1,
                            "big": ratio >= 3 or ratio <= 0.33, "then": e["reply_min"], "now": n["reply_min"]})
        if e["words"] and n["words"] and abs(n["words"] - e["words"]) >= 1.5:
            ch = n["words"] / e["words"]
            if ch <= 0.75 or ch >= 1.3:
                out.append({"who": p, "what": "message length", "dir": -1 if ch <= 0.75 else 1,
                            "big": ch <= 0.55 or ch >= 1.6, "then": e["words"], "now": n["words"]})
        if e["warmth"] is not None and n["warmth"] is not None:
            d = n["warmth"] - e["warmth"]
            if abs(d) >= 0.45:
                out.append({"who": p, "what": "warmth", "dir": 1 if d > 0 else -1, "big": abs(d) >= 0.9,
                            "then": e["warmth"], "now": n["warmth"]})
        dq = n["question_rate"] - e["question_rate"]
        if abs(dq) >= 0.15:
            out.append({"who": p, "what": "questions", "dir": 1 if dq > 0 else -1, "big": abs(dq) >= 0.25,
                        "then": e["question_rate"], "now": n["question_rate"]})
    return out


def verdict(r) -> dict:
    if not r.get("enough"):
        return {"kind": "listening", "confidence": 0}
    people = r.get("people") or []
    them_name = "Them" if "Them" in people else (people[-1] if people else None)
    mean = [m for m in r.get("messages", []) if m.get("s") == them_name and HOSTILE.search(m.get("x") or "") and not LAUGH.search(m.get("x") or "")]
    if len(mean) >= 3:   # insults and "shut up" override every other verdict
        return {"kind": "redflag", "confidence": min(95, 60 + 8 * len(mean))}
    if r.get("short"):
        return {"kind": "snapshot", "confidence": 0}
    score = {p: {"neg": 0, "pos": 0} for p in r["people"]}
    for c in r["changes"]:
        score[c["who"]]["neg" if c["dir"] < 0 else "pos"] += 2 if c["big"] else 1
    them = "Them" if "Them" in score else r["people"][-1]
    you = next((p for p in r["people"] if p != them), them)
    t, y = score[them], score[you]
    if t["neg"] >= 4 and y["neg"] >= 4 and t["pos"] < 2 and y["pos"] < 2:
        return {"kind": "cold", "confidence": min(95, 60 + 3 * (t["neg"] + y["neg"]))}
    net = t["pos"] - t["neg"]
    if net <= -3:
        return {"kind": "fading", "confidence": min(95, 55 + 5 * t["neg"])}
    if net >= 2:
        return {"kind": "warming", "confidence": min(95, 55 + 6 * t["pos"])}
    if not any(c["who"] == them for c in r["changes"]):
        return {"kind": "steady", "confidence": 80}
    return {"kind": "mixed", "confidence": 50}


def fmt_min(m) -> str:
    if m is None:
        return "-"
    if m < 1:
        return "<1 min"
    if m < 60:
        return f"{round(m)} min"
    if m < 1440:
        return f"{m / 60:.1f} h"
    return f"{m / 1440:.1f} d"


def summary_text(r) -> str:
    """A compact, name-free description of the analysis for an LLM prompt."""
    if not r.get("messages"):
        return "No messages yet."
    lines = [f"VERDICT FROM THE DATA: {r['verdict']['kind']} (confidence {r['verdict']['confidence']}%)."]
    for p in r["people"]:
        e, n = r["first_half"][p], r["second_half"][p]
        lines.append(f"{p}: reply time {fmt_min(e['reply_min'])} -> {fmt_min(n['reply_min'])}; words/msg "
                     f"{(e['words'] or 0):.1f} -> {(n['words'] or 0):.1f}; warmth {(e['warmth'] or 0):.2f} -> "
                     f"{(n['warmth'] or 0):.2f}; questions {e['question_rate']:.0%} -> {n['question_rate']:.0%}; "
                     f"starts convos {e['starts_share']:.0%} -> {n['starts_share']:.0%}.")
        pc = r["pace"][p]
        if pc["kind"] in ("slowed", "faster"):
            when = datetime.fromtimestamp(pc["changed_at"] / 1000).strftime("%b %d")
            lines.append(f"PACE: {p} {'slowed down' if pc['kind'] == 'slowed' else 'sped up'} around {when}: "
                         f"{fmt_min(pc['before_min'])} -> {fmt_min(pc['after_min'])} per reply.")
    return "\n".join(lines)


def transcript(msgs, limit=160) -> str:
    out = []
    for m in msgs[-limit:]:
        when = datetime.fromtimestamp(m["t"] / 1000).strftime("%b %d %H:%M")
        gap = f" · after {fmt_min(m['reply'] / MIN)}" if m.get("reply") and m["reply"] >= HOUR else ""
        body = m.get("x") or f"(metadata only: {m['words']} words, {m['emo']} emoji{', asks a question' if m['q'] else ''})"
        out.append(f"[{when}{gap}] {m['s']}: {body}")
    return "\n".join(out)
