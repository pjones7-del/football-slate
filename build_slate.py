#!/usr/bin/env python3
"""
build_slate.py - build the football slate page (college and NFL in one page) from ESPN's public scoreboard API.

v2 (9/13/2026): one page carries both leagues. cfb/index.html opens on College, nfl/index.html opens on the NFL, and the
College / NFL control switches inside the page. The renderer is the Slate Lab board: team-colored timeline bars with an
anchored scorebug, cards, live possession and down and distance, live odds, channel logos, per-league package,
conference and team filters, saved views, print.

College: every FBS and FCS game from Tuesday through Monday (ESPN's week; the Tuesday and Wednesday games count), grid on Saturday.
NFL: every game from Wednesday through Monday, grid on Sunday.

Usage:
  python3 build_slate.py                        # both boards for this week
  python3 build_slate.py --league nfl           # just the NFL (the page then carries one league)
  python3 build_slate.py --main 2026-09-12      # a specific grid day (use with --league)
  python3 build_slate.py --template cfb-slate-week2.html --index index.html --summary summary.txt --artifact none

Template: any cfb-slate-week*.html (default: the newest here). Only the block between /*DATA-START*/ and /*DATA-END*/
is replaced, so renderer changes go in that one file. The previous build (the web copy beside --index, else the newest
weekly file) supplies each started game's closing line and each game's original channel and kickoff, so a game moved on
game day (ESPNEWS when the one before it runs long, a start pushed by weather) carries "sched" and the page can say where
it went. Outputs:
  cfb-slate-weekN.html / nfl-slate-weekN.html   the weekly files: the same page, opening on College and on the NFL
  cfb-slate-artifact.html / nfl-slate-artifact.html   the same without the document skeleton, for the hosted artifacts
                                                       (--artifact none to skip; --embed inlines the logos for them)
--index index.html writes the web copies cfb/index.html and nfl/index.html beside it, plus the landing page at index.html.
--summary summary.txt writes cfb/summary.txt and nfl/summary.txt beside it and both into summary.txt.
Needs Python 3.9+ and internet access. No packages to install (--embed wants Pillow, only used by hand).
"""
import argparse, glob, json, math, os, re, sys, unicodedata, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- college
CFB_API = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={d}&groups={g}&limit=300"
CFB_GROUPS = ("80", "81")  # 80 = FBS, 81 = FCS

# ESPN conferenceId -> (code, name). The page's Conf picker lists FBS and FCS as two groups, in the order below (FCS
# alphabetical). 26 and 40 are the old OVC and Big South ids, kept in case ESPN still uses them.
FBS_CONF = {"8": ("SEC", "SEC"), "5": ("B1G", "Big Ten"), "1": ("ACC", "ACC"), "4": ("B12", "Big 12"), "151": ("AAC", "AAC"),
            "9": ("PAC", "Pac-12"), "17": ("MWC", "MWC"), "15": ("MAC", "MAC"), "37": ("SBC", "Sun Belt"), "12": ("CUSA", "CUSA"),
            "18": ("IND", "Ind")}
FCS_CONF = {"20": ("BSKY", "Big Sky"), "179": ("BSO", "Big South-OVC"), "26": ("BSO", "Big South-OVC"), "40": ("BSO", "Big South-OVC"),
            "48": ("CAA", "CAA"), "32": ("FCSI", "FCS Ind"), "22": ("IVY", "Ivy"), "24": ("MEAC", "MEAC"), "21": ("MVFC", "MVFC"),
            "25": ("NEC", "NEC"), "27": ("PAT", "Patriot"), "28": ("PFL", "Pioneer"), "29": ("SOCON", "SoCon"),
            "30": ("SLC", "Southland"), "31": ("SWAC", "SWAC"), "177": ("UAC", "UAC")}


def cfb_conf_table():
    """[[code, name, level], ...] in picker order: FBS as listed, FCS alphabetical, then the non-Division I bucket."""
    rows = [[c, n, "fbs"] for c, n in FBS_CONF.values()]
    seen = set()
    for c, n in sorted(FCS_CONF.values(), key=lambda x: x[1].lower()):
        if c not in seen:
            seen.add(c)
            rows.append([c, n, "fcs"])
    rows.append(["OTHER", "Non-D1", "other"])
    return rows


def cfb_conf_code(cid):
    if cid in FBS_CONF:
        return FBS_CONF[cid][0]
    if cid in FCS_CONF:
        return FCS_CONF[cid][0]
    return "OTHER"


# grid row order for national TV channels; anything else national-TV is appended alphabetically
CFB_TV_ORDER = ["ABC", "CBS", "FOX", "NBC", "CW", "ESPN", "ESPN2", "TNT", "ESPNU", "FS1", "FS2", "USA", "ACCN", "SECN", "BTN", "CBSSN", "ESPNEWS"]
# streaming services and regional feeds, in grid row order after the TV channels (ESPN+ last because it stacks deepest)
CFB_STREAM_ORDER = ["Peacock", "Disney+", "HBO Max", "Paramount+", "Fox One", "SECN+", "ACCNX", "MW+", "YouTube", "HBCU Go", "ESPN3", "ESPN+"]
# what each package carries, as ESPN's channel names. Edit here when carriage changes.
LINEAR = ["ABC", "CBS", "FOX", "NBC", "CW", "ESPN", "ESPN2", "ESPNU", "ESPNEWS", "SECN", "ACCN", "BTN",
          "FS1", "FS2", "CBSSN", "USA", "TNT", "TBS", "TRUTV", "NBCSN"]
CFB_PACKAGES = {
    "YouTube TV":        LINEAR,
    "Hulu + Live TV":    [n for n in LINEAR if n != "CW"] + ["ESPN+", "Disney+"],
    "Fubo":              [n for n in LINEAR if n not in ("TNT", "TBS", "TRUTV")],
    "Cable / satellite": LINEAR,
    "Antenna":           ["ABC", "CBS", "FOX", "NBC", "CW"],
    "ESPN Unlimited":    ["ESPN", "ESPN2", "ESPNU", "ESPNEWS", "SECN", "ACCN", "ESPN+", "SECN+", "ACCNX", "ESPN3"],
    "ESPN+ only":        ["ESPN+", "ESPN3"],
    "Peacock":           ["Peacock", "NBC"],
    "Paramount+":        ["Paramount+", "CBS"],
    "Disney+":           ["Disney+"],
    "HBO Max":           ["HBO Max", "TNT"],
    "Fox One":           ["FOX", "FS1", "FS2"],
    "MW+":               ["MW+"],
    "Free apps":         ["CW", "YouTube", "HBCU Go"],
}
NAME_ALIAS = {"Hawai'i": "Hawaii", "California": "Cal", "Pittsburgh": "Pitt", "Miami": "Miami (FL)",
              "Long Island University": "LIU", "Massachusetts": "UMass"}

# ---------------------------------------------------------------- NFL
NFL_API = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={d}&limit=100"
NFL_DIV = {  # ESPN abbreviation -> division code; the renderer's Div picker groups these by conference
    "BUF": "AFCE", "MIA": "AFCE", "NE": "AFCE", "NYJ": "AFCE",
    "BAL": "AFCN", "CIN": "AFCN", "CLE": "AFCN", "PIT": "AFCN",
    "HOU": "AFCS", "IND": "AFCS", "JAX": "AFCS", "TEN": "AFCS",
    "DEN": "AFCW", "KC": "AFCW", "LV": "AFCW", "LAC": "AFCW",
    "DAL": "NFCE", "NYG": "NFCE", "PHI": "NFCE", "WSH": "NFCE",
    "CHI": "NFCN", "DET": "NFCN", "GB": "NFCN", "MIN": "NFCN",
    "ATL": "NFCS", "CAR": "NFCS", "NO": "NFCS", "TB": "NFCS",
    "ARI": "NFCW", "LAR": "NFCW", "SF": "NFCW", "SEA": "NFCW",
}
NFL_CONFS = [["AFCE", "AFC East", "afc"], ["AFCN", "AFC North", "afc"], ["AFCS", "AFC South", "afc"], ["AFCW", "AFC West", "afc"],
             ["NFCE", "NFC East", "nfc"], ["NFCN", "NFC North", "nfc"], ["NFCS", "NFC South", "nfc"], ["NFCW", "NFC West", "nfc"]]
NFL_TV_ORDER = ["CBS", "FOX", "NBC", "ABC", "ESPN", "ESPN2", "NFL Network"]
NFL_STREAM_ORDER = ["Prime Video", "Peacock", "Netflix", "YouTube", "ESPN+", "NFL+"]
NFL_LINEAR = ["CBS", "FOX", "NBC", "ABC", "ESPN", "ESPN2", "NFL Network"]
NFL_PACKAGES = {   # fewer than college on purpose: the four live-TV services carry the same NFL channels, so they are one chip
    "Antenna":           ["CBS", "FOX", "NBC", "ABC"],
    "Cable or live TV":  NFL_LINEAR,          # YouTube TV, Hulu + Live TV, Fubo, cable, satellite
    "ESPN Unlimited":    ["ESPN", "ESPN2", "ESPN+"],
    "Peacock":           ["Peacock", "NBC"],
    "Paramount+":        ["Paramount+", "CBS"],
    "Prime Video":       ["Prime Video"],
    "Netflix":           ["Netflix"],
    "YouTube":           ["YouTube"],
    "NFL+":              ["NFL+", "NFL Network"],
}

NET_ALIAS = {"SEC Network": "SECN", "ACC Network": "ACCN", "USA Net": "USA", "USA Network": "USA",
             "Big Ten Network": "BTN", "CBS Sports Network": "CBSSN", "The CW": "CW", "CW Network": "CW",
             "TNT/HBO Max": "TNT", "truTV": "TRUTV", "ESPNews": "ESPNEWS", "ESPN News": "ESPNEWS", "NBC Sports Network": "NBCSN",
             "NFL Net": "NFL Network", "NFLN": "NFL Network", "NFL Network": "NFL Network", "Amazon Prime Video": "Prime Video",
             "Prime": "Prime Video", "Amazon Prime": "Prime Video"}
STREAM_TYPES = {"Streaming", "Web"}
DEFAULT_PACKAGES = "everything"   # what a board opens with: "everything" = every channel and service with a game that week,
                                  # or a list of package names, e.g. ["YouTube TV", "Peacock", "ESPN Unlimited"]
CORE_ODDS = "https://sports.core.api.espn.com/v2/sports/football/leagues/{lg}/events/{id}/competitions/{id}/odds?limit=20"

# ---------------------------------------------------------------- second source for a missing network (10/9/2026)
# ESPN sometimes posts a game with no broadcast at all (Iowa at Washington, 10/9: blank in every ESPN feed on game day while
# CBS Sports had it on FOX). When a college game in the window has no network and hasn't ended, the build reads CBS Sports'
# FBS schedule page for the week and takes the network from the row with the same date and kickoff (ET) and a matching team.
# ESPN wins whenever it has anything; this only fills blanks. The page carries the fill between its own polls.
CBS_SCHED = "https://www.cbssports.com/college-football/schedule/FBS/{year}/regular/{week}/"
CBS_NET = {"ESPN": "ESPN", "ESP2": "ESPN2", "ESPN2": "ESPN2", "ESPU": "ESPNU", "ESPNU": "ESPNU", "ESP+": "ESPN+", "ESPN+": "ESPN+", "ESP3": "ESPN3",
           "ESPNN": "ESPNEWS", "ESPNEWS": "ESPNEWS", "SECN": "SECN", "SEC+": "SECN+", "ACCN": "ACCN", "ACCX": "ACCNX", "ACCNX": "ACCNX", "BTN": "BTN",
           "FOX": "FOX", "FS1": "FS1", "FS2": "FS2", "ABC": "ABC", "CBS": "CBS", "NBC": "NBC", "CW": "CW", "CBSSN": "CBSSN", "TNT": "TNT", "TBS": "TBS",
           "TRU": "TRUTV", "TRUTV": "TRUTV", "USA": "USA", "PEAC": "Peacock", "PEACOCK": "Peacock", "MW+": "MW+", "MAX": "HBO Max", "HBO": "HBO Max",
           "PAR+": "Paramount+", "P+": "Paramount+", "DIS+": "Disney+", "YOUTUBE": "YouTube", "YT": "YouTube", "FOXONE": "Fox One", "FOX ONE": "Fox One"}
# CBS's short team names where a plain comparison with ESPN's name wouldn't land (both sides canonized: lower case, "St." to
# "State", punctuation out). Anything not here still matches when one name starts with the other ("Miami" / "Miami (FL)").
CBS_TEAM = {"app state": "appalachian state", "so miss": "southern miss", "c carolina": "coastal carolina", "middle tenn": "middle tennessee",
            "w kentucky": "western kentucky", "w michigan": "western michigan", "e michigan": "eastern michigan", "c michigan": "central michigan",
            "n illinois": "northern illinois", "s alabama": "south alabama", "ga southern": "georgia southern", "ga tech": "georgia tech",
            "la tech": "louisiana tech", "fla atlantic": "florida atlantic", "fla intl": "florida international", "fiu": "florida international",
            "n carolina": "north carolina", "s carolina": "south carolina", "boston col": "boston college", "jksnville state": "jacksonville state",
            "sam hous state": "sam houston", "sam houston state": "sam houston", "miss state": "mississippi state", "n mexico": "new mexico",
            "n mexico state": "new mexico state", "s florida": "south florida", "e carolina": "east carolina", "w virginia": "west virginia",
            "n texas": "north texas", "ul lafayette": "louisiana", "california": "cal", "pittsburgh": "pitt", "fau": "florida atlantic", "miami fla": "miami fl",
            "n dakota state": "north dakota state", "s dakota state": "south dakota state", "e washington": "eastern washington", "n arizona": "northern arizona",
            "n colorado": "northern colorado", "s illinois": "southern illinois", "e illinois": "eastern illinois", "e kentucky": "eastern kentucky",
            "w illinois": "western illinois", "w carolina": "western carolina", "so utah": "southern utah", "se louisiana": "southeastern louisiana",
            "se missouri state": "southeast missouri state", "cent ark": "central arkansas", "abil christian": "abilene christian", "tenn tech": "tennessee tech",
            "new hamp": "new hampshire", "charleston so": "charleston southern", "miss valley state": "mississippi valley state", "bethune cook": "bethune cookman",
            "ark pine bluff": "arkansas pine bluff", "southern u": "southern", "ualbany": "albany", "nc aandt": "north carolina aandt", "nc central": "north carolina central"}


def canon_team(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = s.replace("&amp;", "and").replace("&", "and").replace(".", "").replace("-", " ").replace("'", "")
    s = re.sub(r"\bst(?=\s|$)", "state", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return CBS_TEAM.get(s, s)


def cbs_rows(html):
    """[{date, min, away, home, aab, hab, tv}] from a CBS Sports schedule page: one table per day, each row the away team,
    the home team, the kickoff (ET) with the network under it. The gametracker link (current week only) carries CBS's
    abbreviations. Rows without a time or a network are skipped."""
    rows = []
    for chunk in re.split(r'<h2 class="TableBase-title', html)[1:]:
        m = re.search(r">\s*([A-Z][a-z]+day, [A-Z][a-z]+ \d{1,2}, \d{4})\s*<", chunk)
        if not m:
            continue
        try:
            day = datetime.strptime(m.group(1), "%A, %B %d, %Y").date()
        except ValueError:
            continue
        for row in re.findall(r'<tr class="TableBase-bodyTr">(.*?)</tr>', chunk, re.S):
            names = re.findall(r'class="TeamName"><a [^>]*>\s*([^<]+?)\s*</a>', row)
            t = re.search(r'<div class="CellGame"><a [^>]*>\s*([^<]+?)\s*</a>', row)
            tv = re.search(r'class="CellGameTv">(.*?)</div>', row, re.S)
            if len(names) < 2 or not t or not tv:
                continue
            tm = re.match(r"(\d{1,2}):(\d{2})\s*([ap])m", t.group(1).strip().lower())
            if not tm:
                continue
            minute = (int(tm.group(1)) % 12 + (12 if tm.group(3) == "p" else 0)) * 60 + int(tm.group(2))
            label = re.sub(r"<[^>]+>", " ", tv.group(1))
            label = re.sub(r"\s+", " ", label).strip().upper()
            ab = re.search(r"NCAAF_\d{8}_([A-Z0-9]+)@([A-Z0-9]+)", row)
            rows.append({"date": day, "min": minute, "away": canon_team(names[0]), "home": canon_team(names[1]),
                         "aab": ab.group(1) if ab else "", "hab": ab.group(2) if ab else "", "tv": label})
    return rows


def cbs_fill(games, year, week):
    """Fill the network on the college games ESPN left blank from CBS Sports' schedule. Returns (filled, misses, notes):
    filled = [(game, network)], misses = games with no usable CBS row, notes = labels CBS used that aren't mapped."""
    if not games or not week:
        return [], list(games), []
    rows, notes = [], set()
    for w in (week, week + 1, week - 1):   # the week pages are numbered like ESPN's; the neighbors cover a numbering slip
        if w < 1:
            continue
        try:
            req = urllib.request.Request(CBS_SCHED.format(year=year, week=w), headers={"User-Agent": "Mozilla/5.0 (football-slate build)"})
            with urllib.request.urlopen(req, timeout=30) as r:
                rows = cbs_rows(r.read().decode("utf-8", "ignore"))
        except Exception:
            rows = []
        if rows and any(r["date"] == espn_et(g["kick"])[0] for g in games for r in rows):
            break
    filled, misses = [], []
    for g in games:
        day, minute = espn_et(g["kick"])
        best, score, tie = None, 0, False
        for r in rows:
            if r["date"] != day or abs(r["min"] - minute) > 15:
                continue
            s = 0
            for side, ab in (("away", g["away"]), ("home", g["home"])):
                n = canon_team(ab["name"])
                if n and (n == r[side] or n.startswith(r[side]) or r[side].startswith(n)):
                    s += 2
                if ab["ab"] and r[side[0] + "ab"] == ab["ab"]:
                    s += 1
            if r["min"] == minute:
                s += 1
            if s > score:
                best, score, tie = r, s, False
            elif s == score and s:
                tie = True
        if not best or tie or score < 3:   # at least one team by name, or both by abbreviation, at the right time
            misses.append(g)
            continue
        net = CBS_NET.get(best["tv"], "")
        if not net:
            if best["tv"] and best["tv"] not in ("—", "-", "TBA", "TBD"):
                notes.add(best["tv"])
            misses.append(g)
            continue
        filled.append((g, net))
    return filled, misses, sorted(notes)


def espn_et(kick):
    """(ET calendar date, ET minutes) of a kickoff stamp."""
    dt = datetime.fromisoformat(kick.replace("Z", "+00:00")).astimezone(ET)
    return dt.date(), dt.hour * 60 + dt.minute

LEAGUES = {
    "cfb": {"name": "College Football", "api": CFB_API, "groups": CFB_GROUPS, "file": "cfb-slate", "title": "CFB Slate", "core": "college-football",
            "logo": "/i/teamlogos/ncaa/500/{lg}.png", "main_wd": 5, "before": 4, "after": 2,   # Tuesday through Monday: the midweek games were missed at before=2 (Phil, 10/21)
            "tv": CFB_TV_ORDER, "stream": CFB_STREAM_ORDER, "packages": CFB_PACKAGES},
    "nfl": {"name": "NFL", "api": NFL_API, "groups": ("",), "file": "nfl-slate", "title": "NFL Slate", "core": "nfl",
            "logo": "/i/teamlogos/nfl/500/{lg}.png", "main_wd": 6, "before": 4, "after": 1,
            "tv": NFL_TV_ORDER, "stream": NFL_STREAM_ORDER, "packages": NFL_PACKAGES},
}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "football-slate/2.0 (+https://pjones7-del.github.io/football-slate/)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


# ESPN's channel names as the board spells them, matched without regard to case: the feed started sending "Fox" for FOX
# on 10/9/2026, which had made a second row with no logo, no package and no DirecTV number
KNOWN_NETS = {n.upper(): n for n in CFB_TV_ORDER + CFB_STREAM_ORDER + LINEAR + NFL_TV_ORDER + NFL_STREAM_ORDER + NFL_LINEAR}


def norm_net(n):
    n = NET_ALIAS.get(n, n)
    return KNOWN_NETS.get((n or "").upper(), n)


def team(comp, nfl):
    """One side of a game, in the shape the renderer reads (and rebuilds itself from ESPN when it polls)."""
    t = comp["team"]
    if nfl:
        name = t.get("displayName") or f"{t.get('location', '')} {t.get('name', '')}".strip()
        short = t.get("name") or t.get("shortDisplayName") or name
        conf = NFL_DIV.get(t.get("abbreviation", ""), "OTHER")
    else:
        name = NAME_ALIAS.get(t.get("location", ""), t.get("location", ""))
        short = name
        conf = cfb_conf_code(str(t.get("conferenceId", "")))
    rank = (comp.get("curatedRank") or {}).get("current") or 0
    rec = ((comp.get("records") or [{}])[0].get("summary") or "")
    try:
        score = int(float(comp.get("score") or 0))
    except (TypeError, ValueError):
        score = 0
    return {"id": str(t.get("id")), "ab": t.get("abbreviation", ""), "name": name, "short": short,
            "color": (t.get("color") or "3b4560").lower(), "alt": (t.get("alternateColor") or "").lower(),
            "logo": (t.get("abbreviation", "").lower() if nfl else str(t.get("id"))),
            "rank": rank if 0 < rank <= 25 else 0, "rec": rec if rec and rec != "0-0" else "", "conf": conf,
            "score": score, "winner": bool(comp.get("winner")),
            "line": [int(float(x.get("value") or 0)) for x in comp.get("linescores", [])]}


def game(e, L, nfl):
    """One game in the renderer's shape, or None. Broadcasts are classified the way the old board did: national TV
    first, then national streaming, then regional feeds; the first of those is the channel the game files under."""
    c = e["competitions"][0]
    sides = {x["homeAway"]: x for x in c["competitors"]}
    if "home" not in sides or "away" not in sides:
        return None
    st = e.get("status") or c.get("status") or {}
    typ = st.get("type") or {}
    tv_nat, stream_nat, other = [], [], []
    for gb in c.get("geoBroadcasts", []):
        typ_b, mkt = gb["type"]["shortName"], gb["market"]["type"]
        n = norm_net(gb["media"]["shortName"])
        if typ_b == "Radio":
            continue
        if typ_b == "TV" and mkt == "National":
            tv_nat.append(n)
        elif typ_b in STREAM_TYPES and mkt == "National":
            stream_nat.append(n)
        else:
            other.append(n)
    if not (tv_nat or stream_nat or other):
        for b in c.get("broadcasts", []):
            for n in b.get("names", []):
                n = norm_net(n)
                (tv_nat if n in L["tv"] else stream_nat).append(n)
    carriers = []
    for n in tv_nat + stream_nat + other:
        if n and n not in carriers:
            carriers.append(n)
    odds = (c.get("odds") or [None])[0] or {}
    sit = c.get("situation") or {}
    v = c.get("venue") or {}
    adr = v.get("address") or {}
    where = adr.get("state") if adr.get("country") in (None, "", "USA", "United States") else adr.get("country")
    wx = weather(e.get("weather"))
    ml = moneyline(odds)
    out = {
        "id": e["id"], "kick": c["date"], "tbd": c.get("timeValid") is False,
        "away": team(sides["away"], nfl), "home": team(sides["home"], nfl),
        "neutral": bool(c.get("neutralSite")), "venue": ", ".join(x for x in (adr.get("city"), where) if x) or v.get("fullName", ""),
        "carriers": carriers, "tv": bool(tv_nat), "_tv": tv_nat,
        "spread": odds.get("spread"), "ou": odds.get("overUnder"),
        "provider": ((odds.get("provider") or {}).get("name") or "").replace("Draft Kings", "DraftKings"),
        "state": typ.get("state"), "detail": typ.get("shortDetail"), "period": st.get("period"), "clock": st.get("displayClock"),
        "sit": {"poss": sit.get("possession"), "dd": sit.get("shortDownDistanceText"), "at": sit.get("possessionText"),
                "yl": sit.get("yardLine"), "rz": bool(sit.get("isRedZone")), "ht": sit.get("homeTimeouts"), "at_": sit.get("awayTimeouts"),
                "last": ((sit.get("lastPlay") or {}).get("text") or "")[:140],
                "lt": (((sit.get("lastPlay") or {}).get("type") or {}).get("text") or "")} if sit else None,
        "week": (e.get("week") or {}).get("number"),
    }
    if wx:
        out["wx"] = wx
    if v.get("indoor"):
        out["dome"] = True
    if ml:
        out["ml"] = ml
    return out


def weather(w):
    """ESPN's game-time forecast (AccuWeather): {"t": temperature F, "c": AccuWeather icon number, "d": condition text}.
    For a game that hasn't started, displayValue is the text and conditionId the icon number; once it starts the two
    swap, so take whichever is all digits as the number. Appears about a week out; None when ESPN has nothing."""
    if not w or w.get("temperature") is None:
        return None
    a, b = str(w.get("conditionId") or ""), str(w.get("displayValue") or "")
    code, text = (a, b) if a.isdigit() else (b, a) if b.isdigit() else ("", a or b)
    try:
        t = int(math.floor(float(w["temperature"]) + 0.5))   # half up, the way the page rounds it
    except (TypeError, ValueError):
        return None
    out = {"t": t}
    if code:
        out["c"] = int(code)
    if text:
        out["d"] = text
    return out


def moneyline(odds):
    """[away, home] American prices from the scoreboard's DraftKings object, or None."""
    ml = odds.get("moneyline") or {}
    out = []
    for side in ("away", "home"):
        try:
            out.append(int(str(((ml.get(side) or {}).get("close") or {}).get("odds", "")).replace("+", "")))
        except (TypeError, ValueError):
            return None
    return out


def closing_line(league, eid):
    """(spread, total) of DraftKings' closing line from ESPN's core odds endpoint, for a started game the previous build
    never saw with a line. None if the feed has nothing."""
    try:
        d = fetch(CORE_ODDS.format(lg=LEAGUES[league]["core"], id=eid))
    except Exception:
        return None
    num = lambda v: float(v) if v not in (None, "") else None
    for it in d.get("items", []):
        name = (it.get("provider") or {}).get("name") or ""
        if name.startswith("DraftKings") and "Live" not in name:
            hc = ((it.get("homeTeamOdds") or {}).get("close") or {}).get("pointSpread") or {}
            tc = ((it.get("close") or {}).get("total") or {})
            sp, ou = num(hc.get("american")), num(tc.get("american"))
            if sp is None and ou is None:
                sp, ou = num(it.get("spread")), num(it.get("overUnder"))
            if sp is not None or ou is not None:
                ml = []
                for side in ("awayTeamOdds", "homeTeamOdds"):
                    try:
                        ml.append(int(str((((it.get(side) or {}).get("close") or {}).get("moneyLine") or {}).get("american", "")).replace("+", "")))
                    except (TypeError, ValueError):
                        ml = None
                        break
                return [sp, ou] + ([ml] if ml else [])
    return None


def previous_games(html):
    """{event id: game} from a slate file's data block, one game per line, as the previous build wrote it (the old board's
    format reads the same way). The lines carry forward from here, and so does each game's original channel and kick."""
    out = {}
    m = re.search(r"/\*DATA-START\*/(.*?)/\*DATA-END\*/", html, re.S)
    if not m:
        return out
    for line in m.group(1).splitlines():
        line = line.strip().rstrip(",")
        if line.startswith('{"id":'):
            try:
                g = json.loads(line)
            except ValueError:
                continue
            out[str(g["id"])] = g
    return out


def previous_league(path, league):
    """The whole league block (name, week, days, networks...) from a previous build's data block, so a league whose fetch
    failed can ride along unchanged and the page never drops to one league. (block, pulled) or (None, "")."""
    try:
        html = open(path, encoding="utf-8").read()
        m = re.search(r"const SLATE = (\{.*?\});\n", html, re.S)
        prev = json.loads(m.group(1)) if m else {}
        block = (prev.get("leagues") or {}).get(league)
        return (block, prev.get("pulled", "")) if block and block.get("days") else (None, "")
    except Exception:
        return None, ""


def previous_lines(prev):
    """{event id: [spread, total, [away ML, home ML]]} for the games that had a line last build; the moneyline slot is
    only there when the previous build carried one."""
    out = {}
    for eid, g in prev.items():
        sp, ou, ml = g.get("spread", g.get("sp")), g.get("ou"), g.get("ml")
        if g.get("close"):
            sp, ou = g["close"][0], g["close"][1]
            if len(g["close"]) > 2:
                ml = g["close"][2]
        if sp is not None or ou is not None:
            out[eid] = [sp, ou] + ([ml] if ml else [])
    return out


def slate_date(dt_et):
    """The slate's day for a moment in ET: anything before 6 AM belongs to the previous day."""
    d = dt_et.date()
    return d - timedelta(days=1) if dt_et.hour < 6 else d


def schedule_change(g, prev, on_day, now_iso):
    """The game's original channel and kickoff, kept once either changes on game day (a weather delay that pushes the
    start, a game moved to ESPNEWS when the one before it runs long): {"chan": original first channel, "kick": original
    kick, "at": when the channel was first seen elsewhere}. Carried forward build to build; dropped once the game is back
    on its original channel and time. Changes seen before game day are the networks settling the schedule, not moves,
    and are not tracked (the original simply becomes whatever the previous build had)."""
    if not prev:
        return None
    sc = dict(prev.get("sched") or {})
    oc = (prev.get("carriers") or [""])[0] or ""
    nc = (g["carriers"] or [""])[0] or ""
    if oc and nc != oc and (sc or on_day):
        if not sc.get("chan"):
            sc["chan"] = oc
            sc.setdefault("kick", prev.get("kick"))
        if not sc.get("at") or oc == sc.get("chan"):
            sc["at"] = now_iso
    if prev.get("kick") and kick_gap(prev["kick"], g["kick"]) >= 20 and (sc or on_day):
        sc.setdefault("chan", oc)
        sc.setdefault("kick", prev["kick"])
    if sc and (sc.get("chan") or "") == nc and (not sc.get("kick") or kick_gap(sc["kick"], g["kick"]) < 20):
        return None
    return sc or None


def kick_gap(a, b):
    """Minutes between two kick stamps. Under 20 is ESPN posting the actual kickoff (3:30 becomes 3:36), not a change."""
    try:
        return abs((datetime.fromisoformat(a.replace("Z", "+00:00")) - datetime.fromisoformat(b.replace("Z", "+00:00"))).total_seconds()) / 60
    except (TypeError, ValueError):
        return 0


def artifact_copy(html, title):
    """The hosted artifact viewer supplies doctype, html, head and body, so keep only the title, the font link, the
    styles and the body content. The title stays fixed so the artifact keeps its name from week to week."""
    style = re.search(r"(<link[^>]*fonts\.googleapis[^>]*>\s*)?<style>.*?</style>", html, re.S)
    body = re.search(r"<body>(.*)</body>", html, re.S)
    if not (style and body):
        sys.exit("could not find <style> and <body> in the output; artifact copy not written")
    return f"<title>{title}</title>\n{style.group(0)}\n{body.group(1).strip()}\n"


def embed_logos(html, data):
    """Inline the team logos (logos.json beside the script, from the lab build) and the network logos as data URIs,
    for the artifact copies: the artifact viewer blocks outside images."""
    cache_path = os.path.join(HERE, "logos.json")
    cache = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
    logos = {}
    for lg, L in data["leagues"].items():
        for d in L["days"]:
            for g in d["games"]:
                for side in ("away", "home"):
                    k = lg + ":" + g[side]["logo"]
                    if cache.get(k):
                        logos[k] = cache[k]
    html = html.replace("/*LOGOS*/", "SLATE.logos = " + json.dumps(logos, separators=(",", ":")) + ";", 1)
    net_path = os.path.join(HERE, "netlogos.json")
    if os.path.exists(net_path):
        nets = {k: {"l": v["l"], "d": v.get("d", ""), "w": v.get("w"), "h": v.get("h")} for k, v in json.load(open(net_path)).items() if v.get("l")}
        html = re.sub(r"/\*NETLOGOS-START\*/.*?/\*NETLOGOS-END\*/", lambda m: "/*NETLOGOS-START*/\nconst NETLOGOS = " + json.dumps(nets, separators=(",", ":")) + ";\n/*NETLOGOS-END*/", html, count=1, flags=re.S)
    return html


def newest(pattern, exclude=()):
    """Newest file matching the glob: highest week number in the name, then modification time."""
    def key(f):
        m = re.search(r"(\d+)\.html$", f)
        return (int(m.group(1)) if m else 0, os.path.getmtime(f))
    cands = sorted((f for f in glob.glob(pattern) if os.path.basename(f) not in exclude), key=key)
    return cands[-1] if cands else None


def main_day_for(league, today):
    """Grid day: the league's main weekday (Saturday or Sunday). The days after it through Monday still belong to the
    weekend just played; from Tuesday it rolls forward. Matters for the every-15-minutes rebuild."""
    main_wd, wd = LEAGUES[league]["main_wd"], today.weekday()  # Mon=0 .. Sun=6
    back = (wd - main_wd) % 7
    if 0 < back <= (0 - main_wd) % 7:
        return today - timedelta(days=back)
    return today + timedelta(days=(main_wd - wd) % 7)


def season_type(data):
    """ESPN's season type for a scoreboard answer: 2 the regular season, 3 the postseason. It is at the top of the answer only
    for the postseason dates of a league that is in its postseason at the time (on 12/29/2026 college's bowl dates had it and
    the NFL's Wild Card date did not); each game carries its own, so the first game's stands in. None when there is neither."""
    t = (data.get("season") or {}).get("type")
    if t is None:
        for e in data.get("events") or []:
            t = (e.get("season") or {}).get("type")
            if t is not None:
                break
    return t


# a College Football Playoff game's round, from ESPN's note on it ("College Football Playoff Semifinal at the Capital One Orange Bowl")
CFP_ROUNDS = (("National Championship", "Final"), ("Semifinal", "Semis"), ("Quarterfinal", "Quarters"), ("First Round", "First Round"))


def cfp_round(e):
    """'Semis', 'Final', 'Quarters' or 'First Round' for a College Football Playoff game; None for any other game."""
    for n in ((e.get("competitions") or [{}])[0].get("notes") or []):
        h = (n or {}).get("headline") or ""
        if "College Football Playoff" in h:
            for key, short in CFP_ROUNDS:
                if key in h:
                    return short
    return None


def week_label(data, main_day, nfl=False):
    """'Week 7', or the calendar's name for a postseason week (the NFL's 'Wild Card', college's 'Bowls'), or the week of the grid day."""
    wk = (data.get("week") or {}).get("number")
    stype = season_type(data)
    if wk is not None and stype == 3 and nfl:
        for cal in (data.get("leagues") or [{}])[0].get("calendar", []):
            for en in (cal.get("entries") or []) if isinstance(cal, dict) else []:
                if str(en.get("value")) == str(wk) and "Post" in str(cal.get("label", "")):
                    return en.get("label") or f"Playoffs {wk}", f"post{wk}"
        return f"Playoffs {wk}", f"post{wk}"
    if wk is not None and stype == 3:
        # college's postseason is one ESPN week, the bowls and the playoff: the calendar's name for it ("Bowls"), where the board
        # said "Week 1" and its week row took August's Week 1 for this week (Phil, 12/29). The weekly file keeps its name.
        for cal in (data.get("leagues") or [{}])[0].get("calendar", []):
            for en in (cal.get("entries") or []) if isinstance(cal, dict) else []:
                if str(en.get("value")) == str(wk) and "Post" in str(cal.get("label", "")):
                    return en.get("label") or "Bowls", f"week{wk}"
        return "Bowls", f"week{wk}"
    if wk is not None:
        return f"Week {wk}", f"week{wk}"
    return main_day.strftime("Week of %b %-d"), main_day.strftime("%Y%m%d")


def build_league(league, prev, main_day, start, end):
    """Fetch one league's week. Returns (league data for the page, summary lines, week slug)."""
    L = LEAGUES[league]
    nfl = league == "nfl"
    dates = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    prev_lines = previous_lines(prev)
    now_et = datetime.now(ET)
    today_slate, now_iso = slate_date(now_et), now_et.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    changes = []

    events, week, slug, provider, week_num, post, first = {}, None, None, None, None, False, set()
    for d in dates:
        for g in L["groups"]:
            data = fetch(L["api"].format(d=d.strftime("%Y%m%d"), g=g))
            if (d == main_day or week is None) and g == L["groups"][0] and (data.get("week") or {}).get("number") is not None:
                week, slug = week_label(data, main_day, nfl)
                post = season_type(data) == 3
                week_num = data["week"]["number"] if (season_type(data) or 2) == 2 else None   # regular season only: CBS's pages are numbered by it
            for e in data.get("events", []):
                if e.get("id") and e.get("competitions"):
                    events.setdefault(e["id"], e)
                    if g == L["groups"][0]:
                        first.add(e["id"])   # college: the FBS feed's games (it carries every game with an FBS team)
    if week is None:
        week, slug = week_label({}, main_day, nfl)
    if not events:
        raise LookupError(f"no games between {start} and {end}")

    days, unknown_conf, looked_up, pending = {d: [] for d in dates}, {}, 0, []
    for e in events.values():
        c = e["competitions"][0]
        dt = datetime.fromisoformat(c["date"].replace("Z", "+00:00")).astimezone(ET)
        day = dt.date()
        if dt.hour < 6:  # a game after midnight ET belongs to the previous day's slate
            day -= timedelta(days=1)
        if day not in days:
            continue
        g = game(e, L, nfl)
        if not g:
            continue
        if not nfl:
            for comp in c["competitors"]:
                cid = str(comp["team"].get("conferenceId", ""))
                if cfb_conf_code(cid) == "OTHER":
                    unknown_conf.setdefault(cid or "none", set()).add(NAME_ALIAS.get(comp["team"].get("location", ""), comp["team"].get("location", "")))
        pending.append((day, g))
    if not nfl and post:
        # college's playoff rounds sit among the bowls until the semifinals, so a bowl week stays "Bowls"; a week whose FBS games
        # are all one playoff round is named for the round: "CFP Semis", "CFP Final" (Phil, 12/29: "should probably note the
        # playoff round/level if that makes sense"). The NFL's rounds are ESPN's own weeks (week_label). The file keeps its name.
        rounds = {cfp_round(events[g["id"]]) for d, g in pending if g["id"] in first}
        if len(rounds) == 1 and None not in rounds:
            week = "CFP " + rounds.pop()
    # a college game ESPN posted with no network at all: CBS Sports' schedule fills it before the lines and the change
    # tracking look at the game (else a fill from the previous build would read as a move to "no broadcast")
    fbs = {v[0] for v in FBS_CONF.values()}
    blanks = [g for d, g in pending if not g["carriers"] and not g["tbd"] and g["state"] != "post" and (g["home"]["conf"] in fbs or g["away"]["conf"] in fbs)] if not nfl else []
    filled, misses, cbs_notes = cbs_fill(blanks, main_day.year, week_num) if blanks else ([], [], [])
    for g, net in filled:
        g["carriers"], g["tv"], g["_tv"] = [net], net in L["tv"], [net] if net in L["tv"] else []
    for day, g in pending:
        provider = provider or g["provider"]
        if g["state"] in ("in", "post") and g["spread"] is None and g["ou"] is None:
            # ESPN pulls the odds at kickoff: keep the last pregame number as the closing line, or ask the odds feed once
            line = prev_lines.get(g["id"])
            if (line is None or line[0] is None) and looked_up < 60:
                looked_up += 1
                line = closing_line(league, g["id"]) or line
            if line:
                if len(line) < 3 and prev_lines.get(g["id"]) and len(prev_lines[g["id"]]) > 2:
                    line = line[:2] + [prev_lines[g["id"]][2]]
                g["close"] = line
        sc = schedule_change(g, prev.get(g["id"]), g["state"] == "in" or day == today_slate, now_iso)
        if sc:
            g["sched"] = sc
            changes.append((day, g, sc))
        days[day].append(g)

    for d in days:
        days[d].sort(key=lambda g: (g["kick"], not g["tv"], g["carriers"][0] if g["carriers"] else "~", g["home"]["name"]))

    all_present = {n for gs in days.values() for g in gs for n in g["carriers"]}
    nets_present = {n for gs in days.values() for g in gs for n in g.pop("_tv", [])}   # every national TV channel, simulcasts included
    networks = [n for n in L["tv"] if n in nets_present] + sorted(n for n in nets_present if n not in L["tv"])
    order = networks + [n for n in L["stream"] if n in all_present] + sorted(n for n in all_present if n not in networks and n not in L["stream"])
    have = sorted(all_present) if DEFAULT_PACKAGES == "everything" else sorted({n for p in DEFAULT_PACKAGES for n in L["packages"].get(p, [])})
    out = {
        "name": L["name"], "week": week, "main": main_day.isoformat(), "mainLabel": main_day.strftime("%a, %b %-d"),
        "logo": L["logo"], "networks": networks, "order": order, "tvAll": L["tv"], "streamAll": L["stream"], "packages": L["packages"], "have": have,
        "confs": NFL_CONFS if nfl else cfb_conf_table(),
        "days": [{"label": d.strftime("%a %-m/%-d"), "date": d.isoformat(), "games": days[d]} for d in dates if days[d]],
    }
    pulled = datetime.now(ET).strftime("%a %-m/%-d, %-I:%M %p ET")
    any_line = any(g["spread"] is not None or g.get("close") for gs in days.values() for g in gs)
    lines_src = f"{provider or 'DraftKings'} via ESPN" if any_line else "unavailable"

    # summary, same shape as before (the Thursday health check reads the first line)
    rep = []
    total = sum(len(g) for g in days.values())
    rep.append(f"{L['name']} {week} ({total} games, pulled {pulled}, lines {lines_src})")
    for d in dates:
        gs = days[d]
        if gs:
            rep.append(f"  {d.strftime('%a %-m/%-d')}: {sum(g['tv'] for g in gs)} on TV, {sum(not g['tv'] for g in gs)} not")
    rk = lambda r: f"#{r} " if r else ""

    def line_of(g):
        sp, ou = (g["close"][0], g["close"][1]) if g.get("close") else (g["spread"], g["ou"])
        if sp is None:
            return ""
        fav = g["home"] if sp < 0 else g["away"] if sp > 0 else None
        s = f"  {fav['ab']} -{abs(sp)}" if fav else "  PK"
        if ou is not None:
            s += f", o/u {ou}"
        return s
    def et_clock(g):
        dt = datetime.fromisoformat(g["kick"].replace("Z", "+00:00")).astimezone(ET)
        hh = dt.hour + (24 if dt.hour < 6 else 0)
        return f"{hh:02d}:{dt.minute:02d}"
    listed = [(d, g) for d in dates for g in days[d] if nfl or g["away"]["rank"] or g["home"]["rank"]]
    rep.append("  every game with its line:" if nfl else "  ranked matchups:")
    for d, g in listed:
        rep.append(f"    {d.strftime('%a')} {et_clock(g)} ET  {rk(g['away']['rank'])}{g['away']['name']} {'vs' if g['neutral'] else 'at'} {rk(g['home']['rank'])}{g['home']['name']}  [{g['carriers'][0] if g['carriers'] else 'no TV'}]{line_of(g)}")
    nolines = sum(1 for d in dates for g in days[d] if g["spread"] is None and not g.get("close") and g["tv"])
    rep.append(f"  TV games without a line: {nolines}")
    tbds = [(d, g) for d in dates for g in days[d] if g.get("tbd")]
    rep.append(f"  time TBD: {len(tbds)}" + (": " + "; ".join(f"{g['away']['name']} at {g['home']['name']}" for d, g in tbds) if tbds else ""))
    if changes:
        def et_iso(iso):
            dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET)
            return dt.strftime("%-I:%M %p")
        items = []
        for d, g, sc in sorted(changes, key=lambda x: (x[0], x[1]["kick"])):
            who = f"{g['away']['ab']} {'vs' if g['neutral'] else 'at'} {g['home']['ab']}"
            cur = g["carriers"][0] if g["carriers"] else "no TV"
            bits = []
            if sc.get("chan") and sc["chan"] != cur:
                bits.append(f"{sc['chan']} -> {cur}" + (f" ({et_iso(sc['at'])} ET)" if sc.get("at") else ""))
            if sc.get("kick") and kick_gap(sc["kick"], g["kick"]) >= 20:
                bits.append(f"kick {et_iso(sc['kick'])} -> {'TBD' if g.get('tbd') else et_iso(g['kick'])} ET")
            items.append(f"{d.strftime('%a')} {who}: {', '.join(bits)}")
        rep.append("  schedule changes on game day: " + "; ".join(items))
    if filled:
        rep.append("  network from CBS Sports (ESPN lists none): " + "; ".join(f"{g['away']['name']} at {g['home']['name']} {net}" for g, net in filled))
    if misses:
        rep.append("  no network on ESPN or CBS Sports: " + "; ".join(f"{g['away']['name']} at {g['home']['name']}" for g in misses))
    if cbs_notes:
        rep.append("  CBS Sports network labels not in CBS_NET: " + ", ".join(cbs_notes))
    if unknown_conf:
        rep.append("  non-Division I or unknown conference ids: " + "; ".join(f"{k}: {', '.join(sorted(v))}" for k, v in unknown_conf.items()))
    return out, rep, slug, pulled, lines_src


def data_block(slate):
    """The data block, one game per line so the next build (and the old board's format) can read the lines back."""
    js = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))
    lines = ["const SLATE = {"]
    for k in ("v", "default", "lock", "pulled", "lines", "confIds", "nflDiv", "nameAlias"):
        lines.append(f"  {js(k)}: {js(slate[k])},")
    lines.append('  "leagues": {')
    keys = list(slate["leagues"])
    for li, lg in enumerate(keys):
        L = slate["leagues"][lg]
        lines.append(f"    {js(lg)}: {{")
        for k in ("name", "week", "main", "mainLabel", "logo", "networks", "order", "tvAll", "streamAll", "packages", "have", "confs"):
            lines.append(f"      {js(k)}: {js(L[k])},")
        lines.append('      "days": [')
        for i, d in enumerate(L["days"]):
            lines.append(f'        {{"label": {js(d["label"])}, "date": {js(d["date"])}, "games": [')
            for j, g in enumerate(d["games"]):
                lines.append("          " + js(g) + ("," if j < len(d["games"]) - 1 else ""))
            lines.append("        ]}" + ("," if i < len(L["days"]) - 1 else ""))
        lines.append("      ]")
        lines.append("    }" + ("," if li < len(keys) - 1 else ""))
    lines.append("  }")
    lines.append("};")
    lines.append("/*LOGOS*/")
    return "/*DATA-START*/\n/* Generated by build_slate.py. Do not hand-edit unless the script can't run;\n   see cfb-slate-handoff.md for the field reference. */\n" + "\n".join(lines) + "\n/*DATA-END*/"


REDIRECT = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Football Slate</title>
<meta http-equiv="refresh" content="0; url=../?league={league}">
<script>location.replace("../?league={league}" + location.hash);</script>
<style>html{{color-scheme:dark}}body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#101722;color:#ece9e2;font-family:"Barlow","Helvetica Neue",Arial,sans-serif}}a{{color:#ece9e2}}</style></head>
<body><p>The board is one page now: <a href="../?league={league}">Football Slate</a>. Taking you there.</p></body></html>
"""



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--league", choices=["both", "cfb", "nfl"], default="both", help="which league(s) to fetch (default both; the page carries what was fetched)")
    ap.add_argument("--main", help="grid day, YYYY-MM-DD (default: the coming Saturday for college, Sunday for the NFL); use with --league")
    ap.add_argument("--start", help="first day to include, YYYY-MM-DD (default: main - 4, Tuesday for college and Wednesday for the NFL)")
    ap.add_argument("--end", help="last day to include, YYYY-MM-DD (default: main + 2 college, main + 1 NFL)")
    ap.add_argument("--template", help="slate file to reuse the renderer from (default: newest cfb-slate-week*.html here)")
    ap.add_argument("--out", help="output file for a single-league build (default: cfb-slate-weekN.html or nfl-slate-weekN.html)")
    ap.add_argument("--artifact", default="", help="artifact-ready copies: default cfb-slate-artifact.html / nfl-slate-artifact.html; 'none' to skip")
    ap.add_argument("--embed", action="store_true", help="inline the team and network logos in the artifact copies (needs logos.json and netlogos.json beside the script)")
    ap.add_argument("--index", help="web root index file; writes cfb/index.html and nfl/index.html beside it and a landing page at it")
    ap.add_argument("--summary", help="summary file; writes cfb/summary.txt and nfl/summary.txt beside it too")
    args = ap.parse_args()
    leagues = ["cfb", "nfl"] if args.league == "both" else [args.league]

    template = args.template or newest("cfb-slate-*.html", exclude=("cfb-slate-artifact.html",))
    if not template:
        sys.exit("no cfb-slate-week*.html found to use as the template; pass --template")
    tpl = open(template, encoding="utf-8").read()
    if "/*DATA-START*/" not in tpl or "/*DATA-END*/" not in tpl:
        sys.exit("template is missing the /*DATA-START*/ ... /*DATA-END*/ markers")
    today = datetime.now(ET).date()
    web_root = os.path.dirname(args.index) if args.index else None

    slate = {"v": 2, "default": "cfb", "lock": True, "pulled": "", "lines": "", "leagues": {},
             "confIds": {**{k: v[0] for k, v in FBS_CONF.items()}, **{k: v[0] for k, v in FCS_CONF.items()}},
             "nflDiv": NFL_DIV, "nameAlias": NAME_ALIAS}
    reports, slugs, extra, carried = [], {}, {}, set()
    for league in leagues:
        L = LEAGUES[league]
        main_day = date.fromisoformat(args.main) if args.main else main_day_for(league, today)
        start = date.fromisoformat(args.start) if args.start else main_day - timedelta(days=L["before"])
        end = date.fromisoformat(args.end) if args.end else main_day + timedelta(days=L["after"])
        # last line seen for each game in the previous build (ESPN drops odds at kickoff): the web copy when there is
        # one, else the newest weekly file for that league, else the template
        web_prev = os.path.join(web_root, "index.html") if web_root is not None else None
        if web_prev and os.path.exists(web_prev) and "/*DATA-START*/" not in open(web_prev, encoding="utf-8").read():
            web_prev = os.path.join(web_root, league, "index.html")   # a root page from before 10/3 was the landing page; the per-league copies had the data
        prev_src = web_prev if web_prev and os.path.exists(web_prev) else (newest(f"{L['file']}-*.html", exclude=(f"{L['file']}-artifact.html",)) or template)
        prev = previous_games(open(prev_src, encoding="utf-8").read()) if prev_src and os.path.exists(prev_src) else {}
        got = None
        for attempt in range(3):   # a window with no games (the gap before the season, a Sunday with none) rolls a week forward
            try:
                got = build_league(league, prev, main_day, start, end)
                break
            except LookupError as ex:
                if args.main or attempt == 2:
                    reports.append([f"{L['name']}: {ex}"])
                    break
                main_day, start, end = (x + timedelta(days=7) for x in (main_day, start, end))
            except Exception as ex:   # one league failing shouldn't take the other down
                if len(leagues) == 1:
                    raise
                reports.append([f"{L['name']}: build failed ({ex.__class__.__name__}: {ex})"])
                break
        if got is None:
            # the fetch failed or found nothing: keep the previous build's board for this league rather than hand out
            # a page with one league on it (Phil, 10/3: never reduce the board to one of them)
            block, was = previous_league(prev_src, league) if prev_src else (None, "")
            if block:
                slate["leagues"][league] = block
                carried.add(league)
                reports[-1].append(f"  kept the previous build's {L['name']} board (pulled {was or 'earlier'}) so the page still carries both leagues")
            continue
        data, rep, slug, pulled, lines_src = got
        slate["leagues"][league] = data
        slate["pulled"] = pulled
        if lines_src != "unavailable" or not slate["lines"]:
            slate["lines"] = lines_src
        slugs[league], extra[league] = slug, rep
    if not slate["leagues"]:
        text = "\n\n".join("\n".join(r) for r in reports)
        print(text)
        if args.summary:
            open(args.summary, "w", encoding="utf-8").write(text + "\n")
        sys.exit(1)

    def page(default, lock=True):
        s = dict(slate, default=default, lock=lock)
        html, n = re.subn(r"/\*DATA-START\*/.*?/\*DATA-END\*/", lambda m: data_block(s), tpl, count=1, flags=re.S)
        L = LEAGUES[default]
        wk = slate["leagues"][default]["week"] if default in slate["leagues"] else ""
        return re.sub(r"<title>.*?</title>", f"<title>{L['title']} - {wk}</title>", html, count=1)

    for league in leagues:
        if league not in slate["leagues"] or league in carried:   # a carried league's own files stay as they were
            continue
        L = LEAGUES[league]
        html = page(league)
        out = args.out if (args.out and len(leagues) == 1) else f"{L['file']}-{slugs[league]}.html"
        open(out, "w", encoding="utf-8").write(html)
        notes = [f"  weekly file written to {out}"]
        artifact = args.artifact or f"{L['file']}-artifact.html"
        if artifact != "none":
            open(artifact, "w", encoding="utf-8").write(artifact_copy(embed_logos(html, slate) if args.embed else html, L["title"]))
            notes.append(f"  artifact copy written to {artifact}" + (" (logos embedded)" if args.embed else ""))
        if args.index:
            folder = os.path.join(web_root, league)
            os.makedirs(folder, exist_ok=True)
            open(os.path.join(folder, "index.html"), "w", encoding="utf-8").write(REDIRECT.format(league=league))   # the old per-league link forwards to the one page
            notes.append(f"  {league}/ forwards to the one page")
        rep = extra[league]
        rep[1:1] = notes
        if args.index and args.summary:
            open(os.path.join(web_root, league, "summary.txt"), "w", encoding="utf-8").write("\n".join(rep) + "\n")
        reports.append(rep)
    if args.index:
        # the one page, both leagues, opening on the league last looked at (the renderer remembers it; cfb is the first-time default)
        open(args.index, "w", encoding="utf-8").write(page("cfb", lock=False))
        reports.append([f"  the one page written to {args.index} (opens on the league last viewed; cfb/ and nfl/ forward to it)"])
    text = "\n\n".join("\n".join(r) for r in reports)
    print(text)
    if args.summary:
        open(args.summary, "w", encoding="utf-8").write(text + "\n")


if __name__ == "__main__":
    main()
