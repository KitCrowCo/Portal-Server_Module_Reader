# modules/reader/series.py
"""
Which comics belong together. A library is kept in many shapes: chapters in a series folder, volume folders between them, a chapter in a folder of its own, everything loose in the root.
arrange() gives every comic of a root its series from its place and its ComicInfo.xml, so a chapter or volume is never taken for a series. Nothing on disk is changed, and nothing here needs a new read of the files.
What it still gets wrong is put right by hand: names() of a root say what a series is shown as; two series shown under one name are one series.
"""
import re
from collections import Counter
from pathlib import Path

COMIC = (".cbz", ".cbr", ".cb7", ".images")   # .images: a folder of page images, indexed as one comic
_NO = r"\d+(?:[.\-_]\d+)*[a-z]?"
_CH = re.compile(r"(?:(?<![a-z])(?:ch(?:ap(?:ter)?)?|ep(?:isode)?|c)|#)[\s._-]*(\d+(?:\.\d+)?)(?![a-z]{{2}})", re.I)
_VOL = re.compile(r"(?<![a-z])(?:vol(?:ume)?|v|tome|band|season)[\s._-]*(\d+(?:\.\d+)?)(?![a-z]{2})", re.I)
_PART = re.compile(rf"(?:\W|_)*(?<![a-z])(?:(?:ch(?:ap(?:ter)?)?s?|ep(?:isode)?s?|vol(?:ume)?s?|tome|band)[\s._-]*{_NO}|[cv][\s._]?\d+(?:\.\d+)?|#\s*\d+(?:\.\d+)?)(?![a-z]{{2}}).*$", re.I)   # from the chapter or volume mark to the end of a name
_ONLY = re.compile(rf"^\W*(?:(?:season|s|part|book|arc|disc)[\s._-]*)?{_NO}\W*$|^\W*(?:specials?|extras?|omake|bonus|one-?shots?|side stor(?:y|ies)|chapters?|volumes?|oneshot)\W*$", re.I)   # a folder that says nothing but its number, or that it holds more of the same series
_LAST = re.compile(r"[\s._-]+#?\d+(?:\.\d+)?\s*$")

def plain(name: str) -> str:
    """A name without what releases add to it: brackets (group, year, "Digital"), underscores."""
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}", " ", name).replace("_", " ")).strip(" -._,") or name.strip()

def bare(name: str) -> str: return _PART.sub("", plain(name)).strip(" -._,:")   # the series' part of a chapter's name; "" when it is only the mark
def stem(name: str) -> str: return "" if not (b := bare(name)) else b if b != plain(name) else _LAST.sub("", b)   # as bare, and without a last number: "Title 12" is Title
def same(name: str) -> str: return re.sub(r"[\W_]+", "", name.casefold()) or name.casefold()   # one form for "One-Punch Man" and "ONE PUNCH MAN"
def natural(s: str) -> list: return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", str(s)) if t]

def number(name: str) -> str:
    """The chapter in a name; without one its volume; without that its last number, years and scan notes in brackets left out."""
    n = plain(name)
    m = _CH.search(n) or _VOL.search(n) or re.search(r"(\d+(?:\.\d+)?)\D*$", n)
    return m.group(1) if m else ""

def _holds(part: str, above: str) -> bool:
    """Whether a folder is only a part (chapter, volume, season) of the series in the folder above it."""
    return bool(_ONLY.match(plain(part)) or _PART.search(plain(part)) or (above and _LAST.search(plain(part)) and same(_LAST.sub("", plain(part))) == same(plain(above))))

def home(rel: str) -> str:
    """The folder of the series a comic is in, below the root: the lowest folder above it that is not itself a chapter or a volume. "" when there is none."""
    parts = rel.split("/")[:-1]
    while parts and _holds(parts[-1], parts[-2] if len(parts) > 1 else ""): parts.pop()
    return "/".join(parts)

def arrange(entries: dict, shown: dict) -> dict:
    """The index of a root with every comic's "series" (as shown), "own" (as found here), "home" (the series' folder) and "vol"; books that are not comics keep theirs. shown: {found name: shown name}."""
    out, by_home = {}, {}
    for rel, b in entries.items():
        if b["ext"] not in COMIC: out[rel] = {**b, "own": b["series"], "home": rel.rpartition("/")[0], "vol": ""}; continue
        up, name = rel.split("/")[-2:-1], rel.rpartition("/")[2] if b["ext"] == ".images" else Path(rel).stem
        told = b["series"] if b["series"] and b["series"] not in up else ""   # an entry's series is its folder's name when its ComicInfo.xml gave none
        last = re.search(r"(\d+(?:\.\d+)?)\D*$", name)
        vol = _VOL.search(plain(name)) or (_VOL.search(plain(up[0])) if up else None)
        by_home.setdefault(home(rel), []).append((rel, {**b, "vol": vol.group(1) if vol else "", "series_index": number(name) if last and b["series_index"] == last.group(1) else b["series_index"]}, bare(told) or told, name, up))
    for h, items in by_home.items():
        told, first = Counter(same(t) for _, _, t, _, _ in items if t), {}
        for _, _, t, _, _ in items: first.setdefault(same(t), t)
        each = len(told) > 1 and len(told) > len(items) / 2   # ComicInfo.xml files that call every chapter a series of its own
        folder = h.rpartition("/")[2]
        loose = Counter(same(stem(n)) for _, _, t, n, up in items if not t and not folder and not up)
        for rel, b, t, name, up in items:
            guess = stem(name)
            if folder: own = first[same(t)] if t and not each else first[next(iter(told))] if len(told) == 1 else folder
            elif t: own = first[same(t)]
            elif up: own = bare(up[0]) or up[0]   # "Title Vol. 1" right below the root
            else: own = guess if guess and (loose[same(guess)] > 1 or _PART.search(plain(name))) and not _ONLY.match(guess) else ""   # loose in the root: by name, when others share it or it names its chapter
            out[rel] = {**b, "own": own, "home": h}
    spelled = {}
    for b in out.values():   # one series, one spelling
        if b["own"]: b["own"] = spelled.setdefault(same(b["own"]), b["own"]) if b["ext"] in COMIC else b["own"]
        b["series"] = shown.get(b["own"], b["own"])
    return out

def order(items: list) -> list:
    """Chapters in reading order: by chapter; by volume first where every volume starts counting anew."""
    nos = Counter(str(b["series_index"]) for b in items)
    anew = any(n > 1 for n in nos.values()) and len({b["vol"] for b in items if b["vol"]}) > 1 and all(b["vol"] for b in items)
    return sorted(items, key=lambda b: (natural(b["vol"]) if anew else [], natural(b["series_index"]), natural(b["title"])))
