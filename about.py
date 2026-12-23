# modules/reader/about.py
"""
What a series is about: other names, summary, people, genres, year, state and a cover, looked up at sources outside this server.
Every source is off until an admin switches it on in Settings. What leaves this server: the name of the series (or the words typed in its place) and requests for the cover images chosen or shown to choose from. The server asks, never the browser of the reader.
One series: the names found are listed and one is taken. All series: in the background, one after another at the pace a source allows; only a name that fits one entry clearly is taken by itself, the rest wait on the Details page to be chosen.
What was found is kept beside the series (its folder's .portal-books.json, as tags and notes are), with where it came from. Fields changed by hand are kept apart ("own"), always win and are never overwritten by a later look-up. The files of the books are not changed.
A source is a function find_<source>(words) -> candidates, one more is a function and a line in SOURCES.
"""
import asyncio, difflib, hashlib, html, json, re, time
from datetime import date
from urllib.parse import urlsplit
import httpx
from . import series as S

R = None   # the reader module: settings, index, notes beside the series, HTML helpers
UA = {"User-Agent": "PortalReader/1.0 (a self-hosted library, looking up its own series)"}
SOURCES = {
    "mangaupdates": {"label": "MangaUpdates", "site": "https://www.mangaupdates.com", "api": "https://api.mangaupdates.com/v1", "images": "mangaupdates.com", "gap": 1.5, "note": "manga, manhwa, manhua and novels; people, genres, state"},
    "anilist": {"label": "AniList", "site": "https://anilist.co", "api": "https://graphql.anilist.co", "images": "anilist.co", "gap": 2.2, "note": "good covers; for non-commercial use only; about 30 requests a minute"},
    "mangadex": {"label": "MangaDex", "site": "https://mangadex.org", "api": "https://api.mangadex.org", "images": "mangadex.org", "gap": 0.5, "note": "many translated names"}}   # gap: seconds between two requests
FIELDS = ("summary", "authors", "genres", "status", "year")   # what can be changed by hand; authors and genres are lists
SURE, CLEAR = 0.92, 0.04   # how well a name must fit to be taken without asking, and how far the next one must be behind
_LOCKS, _LAST = {}, {}
_ALL = {"stop": False, "n": 0, "of": 0, "took": 0}   # the running look-up of all series

# --- Asking a source ---

async def _ask(src: str, method: str, url: str, **kw):
    async with _LOCKS.setdefault(src, asyncio.Lock()), httpx.AsyncClient(timeout=30.0, headers=UA) as c:
        for _ in range(3):
            await asyncio.sleep(max(0.0, _LAST.get(src, 0.0) + SOURCES[src]["gap"] - time.monotonic()))
            r = await c.request(method, url, **kw)
            _LAST[src] = time.monotonic()
            if r.status_code != 429: r.raise_for_status(); return r
            await asyncio.sleep(min(120.0, float(r.headers.get("Retry-After") or 60)))
    raise RuntimeError(f"""{SOURCES[src]["label"]} asks for a longer pause, try again later""")

def _text(s) -> str: return re.sub(r"\n{3,}", "\n\n", html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>|</p>", "\n", str(s or ""), flags=re.I)))).strip()

def _cand(src: str, id, url: str, title: str, titles: list, **kw) -> dict:
    return {"source": src, "id": str(id), "url": url if urlsplit(url or "").scheme == "https" else SOURCES[src]["site"], "title": title, "titles": [t for t in dict.fromkeys(x.strip() for x in titles if x) if t != title][:16], "summary": "", "authors": [], "genres": [], "status": "", "year": "", "kind": "", "score": "", "cover_url": "", **kw}

def _mu(r: dict, hit: str = "") -> dict:
    return _cand("mangaupdates", r["series_id"], r.get("url", ""), html.unescape(r.get("title", "")), [hit, *(a["title"] for a in r.get("associated") or [])], summary=_text(r.get("description")), kind=r.get("type") or "", year=str(r.get("year") or ""), status=_text(r.get("status")).split("\n")[0][:80], score=str(r.get("bayesian_rating") or ""),
                 genres=[g["genre"] for g in r.get("genres") or []], authors=list(dict.fromkeys(a["name"] for a in r.get("authors") or [])), cover_url=((r.get("image") or {}).get("url") or {}).get("original") or "")

async def find_mangaupdates(words: str) -> list: return [_mu(x["record"], x.get("hit_title", "")) for x in (await _ask("mangaupdates", "POST", f"""{SOURCES["mangaupdates"]["api"]}/series/search""", json={"search": words, "perpage": 10})).json().get("results", [])]

_GQL = "query($s:String){Page(perPage:10){media(search:$s,type:MANGA){id siteUrl title{romaji english native} synonyms description(asHtml:false) coverImage{extraLarge} genres status format countryOfOrigin startDate{year} averageScore staff(perPage:6){edges{role node{name{full}}}}}}}"
_STATE = {"RELEASING": "ongoing", "FINISHED": "finished", "NOT_YET_RELEASED": "not yet released", "CANCELLED": "cancelled", "HIATUS": "on hold"}

async def find_anilist(words: str) -> list:
    got, kinds = (await _ask("anilist", "POST", SOURCES["anilist"]["api"], json={"query": _GQL, "variables": {"s": words}})).json()["data"]["Page"]["media"], {"KR": "Manhwa", "CN": "Manhua", "TW": "Manhua"}
    return [_cand("anilist", m["id"], m["siteUrl"], m["title"]["english"] or m["title"]["romaji"] or m["title"]["native"], [m["title"]["romaji"], m["title"]["native"], *(m["synonyms"] or [])], summary=_text(m["description"]), genres=m["genres"] or [], status=_STATE.get(m["status"], ""), year=str((m["startDate"] or {}).get("year") or ""),
                  kind="Novel" if m["format"] == "NOVEL" else kinds.get(m["countryOfOrigin"], "Manga"), score=f"""{m["averageScore"] / 10}""" if m["averageScore"] else "", cover_url=(m["coverImage"] or {}).get("extraLarge") or "", authors=list(dict.fromkeys(e["node"]["name"]["full"] for e in m["staff"]["edges"] if re.match(r"story|art\b|original", e["role"] or "", re.I)))) for m in got]

async def find_mangadex(words: str) -> list:
    out = []
    for m in (await _ask("mangadex", "GET", f"""{SOURCES["mangadex"]["api"]}/manga""", params={"title": words, "limit": 10, "includes[]": ["cover_art", "author", "artist"]})).json()["data"]:
        a, rel = m["attributes"], m.get("relationships") or []
        names, about = [t for x in [a["title"], *(a.get("altTitles") or [])] for t in x.values()], a.get("description") or {}   # an empty object comes as a list
        art = next((x["attributes"]["fileName"] for x in rel if x["type"] == "cover_art" and x.get("attributes")), "")
        out.append(_cand("mangadex", m["id"], f"""{SOURCES["mangadex"]["site"]}/title/{m["id"]}""", names[0], names[1:], summary=_text(about.get("en") if isinstance(about, dict) else ""), status=a.get("status") or "", year=str(a.get("year") or ""), genres=[t["attributes"]["name"].get("en", "") for t in a.get("tags") or []],
                         kind={"ko": "Manhwa", "zh": "Manhua", "zh-hk": "Manhua"}.get(a.get("originalLanguage"), "Manga"), authors=list(dict.fromkeys(x["attributes"]["name"] for x in rel if x["type"] in ("author", "artist") and x.get("attributes"))), cover_url=f"""https://uploads.mangadex.org/covers/{m["id"]}/{art}""" if art else ""))
    return out

async def _whole(c: dict) -> dict:
    """The candidate with everything its source knows: a search at MangaUpdates leaves out people and other names."""
    return {**c, **{k: v for k, v in _mu((await _ask("mangaupdates", "GET", f"""{SOURCES["mangaupdates"]["api"]}/series/{int(c["id"])}""")).json()).items() if v}} if c["source"] == "mangaupdates" else c

async def _image(src: str, url: str, name: str):
    """A cover fetched by this server into covers/<name>.jpg: from the source's own hosts only, and kept as a small picture."""
    host = urlsplit(url).hostname or ""
    if urlsplit(url).scheme != "https" or not (host == SOURCES[src]["images"] or host.endswith(f""".{SOURCES[src]["images"]}""")): raise ValueError(f"no cover is fetched from {host or url}")
    data = (await _ask(src, "GET", url)).content
    if len(data) > 20_000_000: raise ValueError("the cover is larger than 20 MB")
    await asyncio.to_thread(R._save_cover, name, data)

# --- Which entry fits ---

def on() -> list: return [s for s in R._settings()["sources"] if s in SOURCES]
def words(name: str) -> str: return S.bare(name) or S.plain(name)

def _fit(name: str, c: dict, comics: bool) -> float:
    """0 to 1: how well the best of its names fits; an entry of another kind (a novel, a fan work) stands a little behind."""
    want = S.same(words(name))
    best = max((difflib.SequenceMatcher(None, want, S.same(words(t))).ratio() for t in (c["title"], *c["titles"]) if t), default=0.0)
    return round(best - (0.06 if comics and re.search(r"novel|doujin", c["kind"], re.I) else 0.0), 3)

async def look(name: str, comics: bool = True, asked: str = "", every: bool = True) -> tuple:
    """(candidates with their "fit", best first; what went wrong). every=False: the next source is asked only when the one before has no clear answer."""
    out, bad = [], []
    for src in on():
        try: got = [{**c, "fit": _fit(asked or name, c, comics)} for c in await globals()[f"find_{src}"](asked or words(name))]
        except (httpx.HTTPError, RuntimeError, KeyError, TypeError, ValueError) as e: bad.append(f"""{SOURCES[src]["label"]}: {type(e).__name__} {e}"""[:200]); continue
        out += got
        if not every and sure(got): break
    return sorted(out, key=lambda c: -c["fit"]), bad

def sure(got: list) -> dict:
    """The one entry that may be taken without asking, or None: its name fits, and no other entry of the same source comes close."""
    for src in dict.fromkeys(c["source"] for c in got):
        top = sorted((c for c in got if c["source"] == src), key=lambda c: -c["fit"])
        if top[0]["fit"] >= SURE and (len(top) == 1 or top[0]["fit"] - top[1]["fit"] >= CLEAR): return top[0]
    return None

# --- Keeping it ---

def of(m: dict) -> dict: return {**(m.get("about") or {}), **(m.get("own") or {})}   # as shown: found, with what was changed by hand on top

def _found() -> dict: return json.loads((R.DATA / "found.json").read_text(encoding="utf-8")) if (R.DATA / "found.json").exists() else {}   # "root|series" -> what a look-up found and nobody has chosen from yet: {"asked", "list"}
def _keep_found(key: str, rec: dict = None):
    d = _found()
    d.pop(key, None)
    R._write_json(R.DATA / "found.json", {**d, **({key: rec} if rec else {})})

async def take(items: list, c: dict) -> str:
    """Writes a candidate beside its series; the cover is fetched too. -> what was wrong with the cover, or "" """
    c, head, bad, name = await _whole(c), R._head(items), "", f"""about_{hashlib.sha1(f'{items[0]["root"]}|{items[0]["series"]}'.encode()).hexdigest()[:16]}"""
    if c["cover_url"]:
        try: await _image(c["source"], c["cover_url"], name)
        except Exception as e: bad = f"the cover could not be fetched ({type(e).__name__}: {e})"[:200]
    R._meta_set(head, True, about={**{k: v for k, v in c.items() if k != "fit"}, "cover": name if c["cover_url"] and not bad else "", "when": date.today().isoformat()})
    _keep_found(R._series_key(items[0]))
    return bad

def without() -> list:
    """Every series of comics that has no details yet."""
    return [g for g in R.sets() if g[0]["series"] and g[0]["ext"] in R.COMIC and not R.meta(R._head(g), True).get("about")]

async def look_all(again: bool) -> str:
    """Looks up every series without details; again: also those whose last look-up found nothing clear."""
    waiting = _found()
    todo = [g for g in without() if again or R._series_key(g[0]) not in waiting]
    _ALL.update(stop=False, n=0, of=len(todo), took=0)
    failed = 0
    for g in todo:
        if _ALL["stop"]: return f"""Stopped at {_ALL["n"]} of {len(todo)}; {_ALL["took"]} taken"""
        got, bad = await look(g[0]["series"], every=False)
        if best := sure(got): await take(g, best); _ALL["took"] += 1
        elif bad and not got:
            failed += 1
            if failed >= 3: raise RuntimeError(f"""stopped after three failures at {_ALL["n"]} of {len(todo)}: {bad[0]}""")
        else: _keep_found(R._series_key(g[0]), {"asked": words(g[0]["series"]), "list": got[:6]})
        failed = 0 if got or not bad else failed
        _ALL["n"] += 1
    return f"""{_ALL["took"]} of {len(todo)} series got their details; the others are listed below to choose from"""

# --- HTML ---

def _choice(items: list, c: dict, n: int) -> str:
    line = " &#xB7; ".join(R._esc(x) for x in (c["kind"], c["year"], c["status"], ", ".join(c["authors"][:2]), SOURCES[c["source"]]["label"]) if x)
    pic = f"""<img src="/module/reader/found/{items[0]["id"]}/{n}" loading="lazy" alt="" onerror="this.remove()">""" if c["cover_url"] else ""
    return f"""<div class="bk-find row"><div class="bk-cover bk-cover-sm">{pic}</div><div class="grow"><div class="bk-title">{R._esc(c["title"])}</div><div class="status-label">{line}</div><div class="status-label bk-two">{R._esc(c["summary"][:220])}</div></div>
               <a class="cm-qbtn" href="{R._esc(c["url"])}" target="_blank" rel="noopener noreferrer" title="Its page at the source (opens outside)">&#x2197;</a><button class="ui-btn" {R._post("take", bid=items[0]["id"], n=n)}>Take</button></div>"""

def find_html(items: list, note: str = "") -> str:
    """The search box of one series, and what was found."""
    rec = _found().get(R._series_key(items[0])) or {}
    asked = rec.get("asked") or words(items[0]["series"])
    rows = "".join(_choice(items, c, i) for i, c in enumerate(rec.get("list") or []))
    return f"""<form class="row" {R._post("find", bid=items[0]["id"])}><input name="asked" class="module-select grow" value="{R._esc(asked)}" title="Sent to: {R._esc(", ".join(SOURCES[s]["label"] for s in on()))}"><button type="submit" class="ui-btn">Search</button><button type="button" class="ui-btn" {R._post("find_close", bid=items[0]["id"])}>Close</button></form>
               <div class="status-label">{R._esc(note) or ("" if rows else "Nothing found under these words." if rec else "")}</div>{rows}"""

def series_html(items: list) -> str:
    """The details of a series on its page, with the ways to get, change or drop them."""
    m, b = R.meta(R._head(items), True), items[0]
    a, found, joined = of(m), m.get("about") or {}, [o for o in R.own_names(b["root"], b["series"]) if o != b["series"]]
    facts = " &#xB7; ".join(R._esc(x) for x in (a.get("kind"), a.get("year"), a.get("status"), ", ".join(a.get("authors") or [])) if x)
    genres = "".join(f"""<button class="chip" {R._post("view", view="grid", q=g)}>{R._esc(g)}</button>""" for g in a.get("genres") or [])
    also = f"""<div class="status-label">Also: {R._esc(" / ".join(a["titles"][:8]))}</div>""" if a.get("titles") else ""
    credit = f"""<div class="status-label">Details from <a href="{R._esc(found["url"])}" target="_blank" rel="noopener noreferrer">{SOURCES[found["source"]]["label"]}</a>, {found["when"]}{" (changed by hand: " + ", ".join(m["own"]) + ")" if m.get("own") else ""}</div>""" if found else ""
    get = f"""<button class="ui-btn" {R._post("find", bid=b["id"])}>{"Other details" if found else "Find details"}</button>""" if on() else """<span class="status-label">Looking up details is off (&#x2699; Settings, Details of series).</span>"""
    page_cover = f"""<button class="ui-btn" {R._post("cover_found", bid=b["id"])}>Use the found cover</button>""" if found.get("cover") and m.get("cover") else ""
    drop = f"""<button class="ui-btn" {R._post("drop", bid=b["id"])} hx-confirm="Take the details from {SOURCES[found["source"]]["label"]} off this series? What you changed by hand stays.">Take off</button>""" if found else ""
    val = lambda k: R._esc(", ".join(a.get(k) or []) if k in ("authors", "genres") else a.get(k) or "")
    parts = "".join(f"""<div class="row"><span class="status-label grow">{R._esc(o)}</span><button type="button" class="ui-btn" {R._post("name", bid=b["id"], own=o)}>Show under this name</button></div>""" for o in joined)
    edit = f"""<details><summary class="ui-btn">Edit</summary><form class="node-form bk-meta" {R._post("own", bid=b["id"])}>
                   <label class="status-label">Name of the series (the name of another series here joins the two; empty: as found on disk)</label><input name="shown" class="module-select" value="{R._esc(b["series"])}">{parts}
                   <label class="status-label">Summary (an emptied field takes the found text back)</label><textarea name="summary" class="cm-input" rows="5">{val("summary")}</textarea>
                   <div class="row"><input name="authors" class="module-select grow" value="{val("authors")}" placeholder="People, comma-separated"><input name="genres" class="module-select grow" value="{val("genres")}" placeholder="Genres, comma-separated"></div>
                   <div class="row"><input name="status" class="module-select grow" value="{val("status")}" placeholder="State (ongoing, finished ...)"><input name="year" class="module-select" value="{val("year")}" placeholder="Year"><button type="submit" class="ui-btn">Save</button></div></form></details>"""
    return f"""<div class="status-label">{facts}</div><div class="row bk-wrap">{genres}</div>{f'<div class="pre-wrap bk-sum">{R._esc(a["summary"])}</div>' if a.get("summary") else ""}{also}{credit}<div class="row bk-wrap">{get}{page_cover}{drop}{edit}</div><div id="bk-find"></div>"""

def job_html() -> str:
    j = R._JOBS.get("_about") or {}
    if j.get("state") != "running": return f"""<div class="status-label">{R._esc(j.get("msg", ""))}</div>"""
    return f"""<div class="row"><span class="status-label">&#x25CC; {_ALL["n"]} of {_ALL["of"]} looked up, {_ALL["took"]} taken</span><button class="ui-btn" {R._post("about_stop")}>Stop</button></div><div {R._post("job", bid="_about")} hx-trigger="load delay:3s"></div>"""

def page_html(admin: bool) -> str:
    """The Details page: how many series have details, the look-up of all others, and what waits to be chosen."""
    left, waiting = without(), _found()
    all_n = sum(1 for g in R.sets() if g[0]["series"] and g[0]["ext"] in R.COMIC)
    open_ = [g for g in left if R._series_key(g[0]) in waiting]
    running = (R._JOBS.get("_about") or {}).get("state") == "running"
    labels = ", ".join(SOURCES[s]["label"] for s in on())
    start = (f"""<button class="ui-btn" {R._post("about_all")}>Look up {len(left) - len(open_)} series</button>""" if len(left) > len(open_) else "") + (f"""<button class="ui-btn" {R._post("about_all", again=1)}>Again for all {len(left)} without details</button>""" if open_ else "")
    how = start if admin and labels and not running else "" if running else """<span class="status-label">An admin starts the look-up of all series.</span>""" if labels else """<span class="status-label">Off: switch a source on in &#x2699; Settings, Details of series.</span>"""
    row = lambda g, rec: f"""<div class="bk-pick"><div class="row"><span class="form-title grow bk-link" {R._post("view", view="series", root=g[0]["root"], series=g[0]["series"])}>{R._esc(g[0]["series"])}</span><span class="status-label">{len(g)} chapter(s){"" if rec["list"] else ", nothing found"}</span></div>{"".join(_choice(g, c, i) for i, c in enumerate(rec["list"][:3]))}</div>"""
    return f"""<div class="row"><button class="ui-btn" {R._post("view", view="grid")}>&#x2190; Back</button><span class="form-title grow">Details of series</span><span class="status-label">{all_n - len(left)} of {all_n} series have details</span></div>
               <div class="status-label">{f"Asked: {R._esc(labels)}. Only the names of the series are sent." if labels else ""}</div><div class="row bk-wrap">{how}</div><div id="bk-about-job">{job_html()}</div>
               {f'<div class="form-title">To choose ({len(open_)})</div>' if open_ else ""}{"".join(row(g, waiting[R._series_key(g[0])]) for g in open_[:40])}{f'<div class="status-label">{len(open_) - 40} more after these</div>' if len(open_) > 40 else ""}"""

# --- Intent handlers ---

def _set(bid: str) -> list:
    b = R.book(bid)
    return R._series_items(b["root"], b["series"])

async def h_find(request, payload, imr):
    """Opens the search of one series; with words typed (or nothing looked up yet) the sources are asked."""
    items = _set(payload["bid"])
    key, asked, bad = R._series_key(items[0]), str(payload.get("asked", "")).strip(), []
    if on() and (asked or not (_found().get(key) or {}).get("list")):
        got, bad = await look(items[0]["series"], items[0]["ext"] in R.COMIC, asked)
        if got or not bad: _keep_found(key, {"asked": asked or words(items[0]["series"]), "list": got[:12]})
    return imr.oob(find_html(items, "; ".join(bad)), "bk-find")

async def h_find_close(request, payload, imr): return imr.oob("", "bk-find")

async def h_take(request, payload, imr):
    items = _set(payload["bid"])
    bad = await take(items, _found()[R._series_key(items[0])]["list"][int(payload["n"])])
    await R._show(request, imr, await R._view(request))
    return imr.oob(f"""<div class="status-label">{R._esc(bad)}</div>""", "bk-find") if bad and (await R._view(request)).get("view") == "series" else imr

async def h_drop(request, payload, imr):
    R._meta_set(R._head(_set(payload["bid"])), True, about=None)
    return await R._show(request, imr, await R._view(request))

async def h_cover_found(request, payload, imr):
    R._meta_set(R._head(_set(payload["bid"])), True, cover=None)
    return await R._show(request, imr, await R._view(request))

async def h_own(request, payload, imr):
    """Fields changed by hand: only what differs from what was found is kept as one's own; an emptied field takes the found text back."""
    items = _set(payload["bid"])
    head, found = R._head(items), R.meta(R._head(items), True).get("about") or {}
    typed = {k: [x.strip() for x in str(payload.get(k, "")).split(",") if x.strip()] if k in ("authors", "genres") else str(payload.get(k, "")).replace("\r\n", "\n").strip() for k in FIELDS}
    R._meta_set(head, True, own={k: v for k, v in typed.items() if v and v != found.get(k)})
    shown = str(payload.get("shown", "")).strip()
    return await (_rename(request, imr, items, R.own_names(head["root"], head["series"]), shown) if shown != items[0]["series"] else R._show(request, imr, await R._view(request)))

async def _rename(request, imr, items: list, owns: list, shown: str):
    """Shows the series found as `owns` under another name. Tags, notes and details go along; a series that joins another takes the ones of that."""
    root, told = items[0]["root"], R._meta_all(R._meta_file(R._head(items), True)).get(R._mkey(items[0], True))
    was, taken = R._series_key(items[0]), {b["series"] for b in R.index(root).values() if b["own"] not in owns}
    for o in owns: R.show_as(root, o, shown)
    now = next(x for x in R.index(root).values() if x["own"] == owns[0])["series"]
    after = R._head(R._series_items(root, now))
    R._carry(was, R._series_key(after))
    if told and now not in taken: R._meta_set(after, True, **told)
    return await R._show(request, imr, {"view": "series", "root": root, "series": now})

async def h_name(request, payload, imr): return await _rename(request, imr, _set(payload["bid"]), [payload["own"]], payload["own"])

async def h_about_all(request, payload, imr):
    if request.state.user.role != "admin" or not on(): return imr
    if (R._JOBS.get("_about") or {}).get("state") != "running": R._spawn("_about", look_all(str(payload.get("again")) == "1"), "Looking up...")
    return await R._show(request, imr, {"view": "details"})

async def h_about_stop(request, payload, imr):
    if request.state.user.role == "admin": _ALL["stop"] = True
    return imr

HANDLERS = {"find": h_find, "find_close": h_find_close, "take": h_take, "drop": h_drop, "cover_found": h_cover_found, "own": h_own, "name": h_name, "about_all": h_about_all, "about_stop": h_about_stop}
