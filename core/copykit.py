"""copykit: the shared core of the Follow the Money skills.

One file, standard library only (plus the free pypdf reader for House trade
reports), Python 3.8+. Every skill folder carries an identical copy
(tools/sync_core.py copies it from core/), so each skill folder works on its own.

What lives here:
  * fetching with a polite cache (the same rules and the same ~/.investor
    settings as Investor Skills, so one SEC contact works for both packs)
  * 13F holdings from SEC EDGAR: find a manager, read a quarter, apply
    amendments, compare two quarters, match names to tickers
  * Congress: members, committees (@unitedstates data), House PTR PDFs,
    Senate eFD reports, and the committee-to-industry map
  * report pages, cards, tags and bar charts

Offline and recording, for tests and reproducible demos:
  INVESTOR_OFFLINE=<dir>  read every URL from <dir> instead of the network
  INVESTOR_RECORD=<dir>   also write every fetched response into <dir>
"""

import datetime
import gzip
import hashlib
import html
import http.cookiejar
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


VERSION = "1.0.0"

DISCLAIMER = ("Education and research tooling, not financial advice. "
              "Numbers come from public SEC, House and Senate filings, which can lag or be wrong.")

# the full disclaimer, word for word, at the foot of every report page
REPORT_DISCLAIMER = ("This content is for educational purposes only and should not be considered financial advice. "
                     "Nothing here is a recommendation to buy or sell any security. I am not a licensed financial "
                     "advisor. All investing carries risk including total loss of capital, and past performance does "
                     "not predict future results. AI tools can make mistakes. To the fullest extent permitted by law I "
                     "accept no liability for any loss arising from your use of this content. Your decisions are your "
                     "own. Speak to a licensed professional before investing.")

GZIP_MAGIC = bytes([0x1F, 0x8B])

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def setup_console():
    """Windows consoles default to a legacy code page; print UTF-8 instead."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


class InvestError(Exception):
    """An error with a message meant for the user."""


# ---------------------------------------------------------------- paths/config

def today():
    """Today's date, or INVESTOR_TODAY (YYYY-MM-DD) to replay a past day exactly."""
    pinned = os.environ.get("INVESTOR_TODAY")
    if pinned:
        return datetime.date(int(pinned[:4]), int(pinned[5:7]), int(pinned[8:10]))
    return datetime.date.today()


def data_dir():
    """Where results, charts and reports go: investor/ in the folder you work in."""
    return os.environ.get("INVESTOR_DIR") or "investor"


def home_dir():
    """Settings and downloaded data shared by every folder: ~/.investor."""
    return os.environ.get("INVESTOR_HOME") or os.path.join(os.path.expanduser("~"), ".investor")


def cache_dir():
    if os.environ.get("INVESTOR_CACHE"):
        return os.environ["INVESTOR_CACHE"]
    if os.environ.get("INVESTOR_DIR"):
        return os.path.join(data_dir(), "cache")
    return os.path.join(home_dir(), "cache")


def _read_json(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def load_config():
    """Settings from ~/.investor/config.json, overridden by investor/config.json in the current folder."""
    cfg = _read_json(os.path.join(home_dir(), "config.json"))
    cfg.update(_read_json(os.path.join(data_dir(), "config.json")))
    return cfg


def save_contact(name, email):
    """Save the SEC contact once, for every folder. Returns the file path."""
    name, email = name.strip(), email.strip()
    if not name or not re.match(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$", email):
        raise InvestError("Give a name and a real email address, e.g. save-contact \"Jane Doe\" jane@mail.com")
    path = os.path.join(home_dir(), "config.json")
    cfg = _read_json(path)
    cfg["sec_user_agent"] = "%s %s" % (name, email)
    os.makedirs(home_dir(), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    return path


def sec_user_agent():
    ua = os.environ.get("SEC_USER_AGENT") or load_config().get("sec_user_agent", "")
    if not ua or "@" not in ua or "example.com" in ua:
        raise InvestError(
            "SEC EDGAR needs a name and contact email on every request (its fair-access rule).\n"
            "Ask the user for theirs, then run:  python copykit.py save-contact \"Their Name\" their@email.com\n"
            "(copykit.py is in this skill's folder). It is saved once, in %s, for every folder."
            % os.path.join(home_dir(), "config.json"))
    return ua


# ---------------------------------------------------------------- fetching

_last_sec_call = [0.0]
_yahoo = {"opener": None, "crumb": None}


def url_key(url):
    """A stable, readable file name for a URL (used by the cache and fixtures)."""
    url = re.sub(r"[?&]crumb=[^&]*", "", url)
    parsed = urllib.parse.urlparse(url)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", parsed.netloc.split(".")[0] + parsed.path + "-" + parsed.query)
    slug = slug.strip("-")[:90]
    digest = hashlib.sha1(url.encode()).hexdigest()[:10]
    return "%s-%s" % (slug, digest)


def _read_response(resp):
    body = resp.read()
    if resp.headers.get("Content-Encoding") == "gzip" or body[:2] == GZIP_MAGIC:
        body = gzip.decompress(body)
    return body


def _http(url, headers, opener=None, tries=4):
    req = urllib.request.Request(url, headers=headers)
    delay = 1.0
    for attempt in range(tries):
        try:
            if opener:
                resp = opener.open(req, timeout=60)
            else:
                resp = urllib.request.urlopen(req, timeout=60)
            with resp:
                return _read_response(resp)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            if e.code == 404:
                raise InvestError("Not found (404): %s" % url)
            if e.code == 403 and "sec.gov" in url:
                raise InvestError("SEC refused the request (403). Check sec_user_agent has a real name and email.")
            raise InvestError("HTTP %s from %s" % (e.code, url))
        except (urllib.error.URLError, OSError) as e:
            if attempt < tries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise InvestError("Network error for %s: %s" % (url, e))


def _write_bytes_atomic(path, body):
    """Cache writes go to a temporary file first, so a parallel reader never sees half a file."""
    import threading
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "wb") as f:
        f.write(body)
    try:
        os.replace(tmp, path)
    except OSError:  # Windows can refuse while another thread swaps the same file; the cache is optional
        try:
            os.remove(tmp)
        except OSError:
            pass


def fetch(url, kind="other", ttl_hours=12.0, key=None, opener=None):
    """GET a URL with caching. kind is 'sec', 'yahoo' or 'other'. Returns bytes.
    `key` names the cache and fixture file when the URL itself changes daily."""
    key = key or url_key(url)
    offline = os.environ.get("INVESTOR_OFFLINE")
    if offline:
        path = os.path.join(offline, key)
        if not os.path.exists(path):
            raise InvestError("offline: no fixture for %s (%s)" % (url, key))
        with open(path, "rb") as f:
            body = f.read()
        return gzip.decompress(body) if body[:2] == GZIP_MAGIC else body

    cpath = os.path.join(cache_dir(), key)
    if ttl_hours and os.path.exists(cpath) and time.time() - os.path.getmtime(cpath) < ttl_hours * 3600:
        with open(cpath, "rb") as f:
            body = f.read()
    else:
        if kind == "sec":
            wait = 0.12 - (time.time() - _last_sec_call[0])  # SEC asks for <= 10 requests a second
            if wait > 0:
                time.sleep(wait)
            _last_sec_call[0] = time.time()
            body = _http(url, {"User-Agent": sec_user_agent(), "Accept-Encoding": "gzip"})
        elif kind == "yahoo":
            body = _http(url, {"User-Agent": BROWSER_UA, "Accept-Encoding": "gzip"}, opener=_yahoo["opener"])
        else:
            body = _http(url, {"User-Agent": BROWSER_UA, "Accept-Encoding": "gzip"}, opener=opener)
        if ttl_hours:
            os.makedirs(cache_dir(), exist_ok=True)
            _write_bytes_atomic(cpath, body)

    record = os.environ.get("INVESTOR_RECORD")
    if record:
        os.makedirs(record, exist_ok=True)
        with open(os.path.join(record, key), "wb") as f:
            f.write(body)
    return body


def fetch_json(url, kind="other", ttl_hours=12.0, key=None):
    body = fetch(url, kind, ttl_hours, key)
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise InvestError("Expected JSON from %s" % url)



# ---------------------------------------------------------------- SEC EDGAR basics

def sec_tickers():
    return fetch_json("https://www.sec.gov/files/company_tickers.json", "sec", ttl_hours=24 * 7)


def sec_lookup(ticker):
    """(cik, title) for a ticker, via SEC's ticker file. BRK.B and BRK-B both work. None if not listed."""
    want = ticker.strip().upper().replace(".", "-")
    for row in sec_tickers().values():
        if row["ticker"].upper().replace(".", "-") == want:
            return int(row["cik_str"]), row["title"]
    return None


def sec_submissions(cik, ttl_hours=12):
    return fetch_json("https://data.sec.gov/submissions/CIK%010d.json" % int(cik), "sec", ttl_hours=ttl_hours)


def sec_fulltext(query, forms="13F-HR"):
    params = {"q": query, "forms": forms}
    url = "https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode(params)
    return fetch_json(url, "sec", ttl_hours=24)


def filing_index_url(cik, accn):
    return "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (int(cik), accn.replace("-", ""))


def _strip_ns(tree_root):
    """Drop XML namespaces so 13F files read the same whatever prefix they use."""
    for el in tree_root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return tree_root


def _xml(body):
    import xml.etree.ElementTree as ET
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
    try:
        return _strip_ns(ET.fromstring(text))
    except ET.ParseError as e:
        raise InvestError("Could not read an XML file: %s" % e)


def _txt(el, path, default=""):
    found = el.find(path)
    return (found.text or "").strip() if found is not None and found.text else default


# ---------------------------------------------------------------- big investors (13F)
#
# A preset is a shortcut for a famous filer. "check" is a word that must be in the
# SEC name for that CIK; if it is not (a CIK typo, a renamed firm), the name is
# searched for instead, so a wrong preset can never silently show someone else.

PRESETS = {
    "berkshire": {"cik": 1067983, "name": "Berkshire Hathaway", "who": "Warren Buffett", "check": "BERKSHIRE",
                  "aliases": ["berkshire hathaway", "buffett", "warren buffett", "brk"]},
    "scion": {"cik": 1649339, "name": "Scion Asset Management", "who": "Michael Burry", "check": "SCION",
              "aliases": ["scion asset management", "burry", "michael burry"]},
    # Pershing Square moved its 13F filing to the newly listed Pershing Square Inc. in 2026
    "pershing": {"cik": 2026053, "name": "Pershing Square", "who": "Bill Ackman", "check": "PERSHING",
                 "aliases": ["pershing square", "pershing square capital management", "ackman", "bill ackman"]},
    "bridgewater": {"cik": 1350694, "name": "Bridgewater Associates", "who": "Ray Dalio (founder)", "check": "BRIDGEWATER",
                    "aliases": ["dalio", "ray dalio"]},
    "duquesne": {"cik": 1536411, "name": "Duquesne Family Office", "who": "Stanley Druckenmiller", "check": "DUQUESNE",
                 "aliases": ["duquesne family office", "druckenmiller", "stanley druckenmiller"]},
    "appaloosa": {"cik": 1656456, "name": "Appaloosa", "who": "David Tepper", "check": "APPALOOSA",
                  "aliases": ["appaloosa management", "tepper", "david tepper"]},
    "baupost": {"cik": 1061768, "name": "Baupost Group", "who": "Seth Klarman", "check": "BAUPOST",
                "aliases": ["baupost group", "klarman", "seth klarman"]},
    "himalaya": {"cik": 1709323, "name": "Himalaya Capital Management", "who": "Li Lu", "check": "HIMALAYA",
                 "aliases": ["himalaya capital", "li lu"]},
    "third-point": {"cik": 1040273, "name": "Third Point", "who": "Dan Loeb", "check": "THIRD POINT",
                    "aliases": ["third point", "loeb", "dan loeb"]},
    # David Einhorn's 13F has been filed by DME Capital Management since 2024 (Greenlight Capital Inc stopped)
    "greenlight": {"cik": 1489933, "name": "DME Capital Management", "who": "David Einhorn", "check": "DME",
                   "aliases": ["greenlight capital", "greenlight", "dme capital", "einhorn", "david einhorn"]},
    "pabrai": {"cik": 1549575, "name": "Dalal Street", "who": "Mohnish Pabrai", "check": "DALAL",
               "aliases": ["dalal street", "pabrai", "mohnish pabrai"]},
    "akre": {"cik": 1112520, "name": "Akre Capital Management", "who": "Chuck Akre (founder)", "check": "AKRE",
             "aliases": ["akre capital", "akre", "chuck akre"]},
    "icahn": {"cik": 921669, "name": "Icahn Carl C", "who": "Carl Icahn", "check": "ICAHN",
              "aliases": ["carl icahn", "icahn enterprises"]},
    "tiger-global": {"cik": 1167483, "name": "Tiger Global Management", "who": "Chase Coleman", "check": "TIGER GLOBAL",
                     "aliases": ["tiger global", "chase coleman"]},
    "coatue": {"cik": 1135730, "name": "Coatue Management", "who": "Philippe Laffont", "check": "COATUE",
               "aliases": ["coatue management", "laffont", "philippe laffont"]},
    "lone-pine": {"cik": 1061165, "name": "Lone Pine Capital", "who": "Stephen Mandel (founder)", "check": "LONE PINE",
                  "aliases": ["lone pine", "lone pine capital"]},
    "viking": {"cik": 1103804, "name": "Viking Global Investors", "who": "Andreas Halvorsen", "check": "VIKING",
               "aliases": ["viking global", "halvorsen"]},
    "ark": {"cik": 1697748, "name": "ARK Investment Management", "who": "Cathie Wood", "check": "ARK",
            "aliases": ["ark invest", "ark investment", "cathie wood", "cathie"]},
    "gates": {"cik": 1166559, "name": "Gates Foundation Trust", "who": "Bill and Melinda Gates Foundation Trust", "check": "GATES",
              "aliases": ["gates foundation", "bill gates"]},
    "situational-awareness": {"cik": 2045724, "name": "Situational Awareness LP", "who": "Leopold Aschenbrenner",
                              "check": "SITUATIONAL", "aliases": ["situational awareness", "aschenbrenner", "leopold aschenbrenner"]},
}

# The Pollster's default crowd: well-known stock pickers (index-like giants left out,
# since they own everything and would win every vote).
CROWD = ["berkshire", "pabrai", "pershing", "duquesne", "appaloosa", "baupost", "himalaya", "third-point",
         "greenlight", "tiger-global", "coatue", "lone-pine", "viking", "icahn", "situational-awareness"]


# One or two plain lines on who each preset investor is, for The Pollster's crowd and The X-Ray's menu.
BIOS = {
    "berkshire": "The world's best-known long-term investor. Buys great businesses and holds them for decades. "
                 "Handed the CEO job to Greg Abel at the end of 2025.",
    "pabrai": "A value investor who openly copies Buffett's playbook. Makes a few big, patient bets on cheap stocks.",
    "pershing": "An activist investor. Owns about a dozen big stakes and pushes the companies to change course.",
    "duquesne": "Ran money for George Soros, then went 30 years without a losing year. Now invests his family's fortune.",
    "appaloosa": "A hedge fund legend famous for bold bets when markets panic. Also owns the Carolina Panthers.",
    "baupost": "Wrote the cult value-investing book 'Margin of Safety'. Patient, picky, happy to sit on cash.",
    "himalaya": "A value investor Charlie Munger trusted with his own family's money. Few holdings, held for years.",
    "third-point": "An activist hedge fund manager known for blunt public letters to company boards.",
    "greenlight": "A value investor and famous short seller who bet against Lehman Brothers before it collapsed.",
    "tiger-global": "A 'Tiger Cub' fund that grew up backing internet and software companies.",
    "coatue": "A tech specialist investing in AI, chips and software, in both public and private companies.",
    "lone-pine": "A 'Tiger Cub' fund known for concentrated bets on high-quality growing companies.",
    "viking": "A 'Tiger Cub' fund that picks stocks through deep research on each company, in every sector.",
    "icahn": "The original corporate raider. Buys big stakes and fights boards until they change.",
    "situational-awareness": "A former OpenAI researcher whose fund bets on the AI build-out: chips, power and data centers.",
    "scion": "The investor from The Big Short. Closed his fund in late 2025, so his last filing is for Q3 2025.",
    "bridgewater": "The world's biggest hedge fund, founded by Ray Dalio. Holds hundreds of stocks.",
    "ark": "Bets on disruptive technology: Tesla, crypto, genomics and AI.",
    "gates": "The investment trust of the Gates Foundation, holding a few very large US companies.",
    "akre": "Known for owning 'compounders' such as Mastercard and Moody's for decades.",
}


def _norm(s):
    s = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def preset_for(query):
    q = _norm(query)
    for slug, p in PRESETS.items():
        if q == _norm(slug) or q == _norm(p["name"]) or q in [_norm(a) for a in p["aliases"]]:
            return slug, p
    return None, None


def search_managers(query):
    """13F filers whose filings mention the name. Returns [(cik, name)] best first."""
    data = sec_fulltext('"%s"' % query.strip('"'), forms="13F-HR")
    seen, out = set(), []
    words = _norm(query).split()
    for h in (data.get("hits") or {}).get("hits") or []:
        src = h.get("_source", {})
        for i, cik in enumerate(src.get("ciks") or []):
            names = src.get("display_names") or []
            name = re.sub(r"\s+\(.*$", "", names[i] if i < len(names) else "").strip()
            if int(cik) in seen:
                continue
            seen.add(int(cik))
            out.append((int(cik), name))
    out.sort(key=lambda r: -sum(w in _norm(r[1]) for w in words))
    return out


def find_manager(query):
    """Resolve 'Berkshire', 'Michael Burry', a CIK, or any 13F filer name to
    {'cik','name','who','slug'}. Raises InvestError with choices when unsure."""
    q = query.strip()
    if re.fullmatch(r"(?:CIK)?0*\d{3,10}", q, re.I):
        cik = int(re.sub(r"\D", "", q))
        sub = sec_submissions(cik)
        nm = manager_name(sub.get("name", "CIK %d" % cik))
        return {"cik": cik, "name": nm, "who": "", "slug": slugify(nm)}
    slug, p = preset_for(q)
    if p:
        if p.get("cik"):
            try:
                sub = sec_submissions(p["cik"])
                if p["check"] in (sub.get("name") or "").upper():
                    return {"cik": p["cik"], "name": manager_name(sub["name"]), "who": p["who"], "slug": slug}
            except InvestError:
                pass
        hits = [h for h in search_managers(p["name"]) if p["check"] in h[1].upper()]
        if hits:
            return {"cik": hits[0][0], "name": manager_name(hits[0][1]), "who": p["who"], "slug": slug}
        raise InvestError("Could not find %s's 13F filings on SEC EDGAR." % p["name"])
    hits = search_managers(q)
    words = _norm(q).split()
    exact = [h for h in hits if all(w in _norm(h[1]) for w in words)]
    if len(exact) == 1 or (exact and _norm(exact[0][1]).startswith(_norm(q))):
        return {"cik": exact[0][0], "name": manager_name(exact[0][1]), "who": "", "slug": slugify(manager_name(exact[0][1]))}
    if hits:
        raise InvestError("More than one 13F filer could match \"%s\". Run again with the CIK number of the one you mean:\n%s"
                          % (q, "\n".join("  %s  CIK %d" % (n, c) for c, n in (exact or hits)[:8])))
    raise InvestError("No 13F filer found for \"%s\". Only managers with $100M+ in US stocks file a 13F. "
                      "Try the firm name (e.g. \"Scion Asset Management\") rather than the person." % q)


def manager_name(raw):
    """'BANK OF AMERICA CORP /DE/' -> 'Bank Of America Corp'; mixed-case names stay as filed."""
    n = re.sub(r"\s*/[A-Z]{2,3}/?\s*$", "", (raw or "").strip())
    return nice_name(n) if n.isupper() else n


def slugify(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (s or "").lower())).strip("-")[:60] or "unknown"


def thirteenf_filings(cik):
    """Every 13F-HR and 13F-HR/A, newest first: accn, form, filed, period."""
    sub = sec_submissions(cik)
    rows = []

    def add(block):
        n = len(block.get("accessionNumber", []))
        for i in range(n):
            form = block["form"][i]
            if form not in ("13F-HR", "13F-HR/A"):
                continue
            rows.append({"accn": block["accessionNumber"][i], "form": form, "filed": block["filingDate"][i],
                         "period": (block.get("reportDate") or [""] * n)[i] or ""})

    add((sub.get("filings") or {}).get("recent") or {})
    if len(rows) < 3:  # a filer with many other forms may have older 13Fs on an extra page
        for f in ((sub.get("filings") or {}).get("files") or [])[:2]:
            try:
                add(fetch_json("https://data.sec.gov/submissions/" + f["name"], "sec", ttl_hours=24 * 7))
            except InvestError:
                pass
    rows.sort(key=lambda r: (r["filed"], r["accn"]), reverse=True)
    return rows


def _filing_files(cik, accn):
    idx = fetch_json(filing_index_url(cik, accn) + "index.json", "sec", ttl_hours=24 * 365)
    return [it["name"] for it in (idx.get("directory") or {}).get("item") or []]


def read_13f(cik, accn, filed):
    """One 13F filing: its cover page facts and every information-table row."""
    files = _filing_files(cik, accn)
    base = filing_index_url(cik, accn)
    primary = next((f for f in files if f.lower() == "primary_doc.xml"), None)
    tables = [f for f in files if f.lower().endswith(".xml") and f.lower() != "primary_doc.xml"]
    info = {"accn": accn, "filed": filed, "url": base, "amendment": "", "period": "", "confidential_omitted": False}
    if primary:
        root = _xml(fetch(base + primary, "sec", ttl_hours=24 * 365))
        info["period"] = _iso(_txt(root, ".//reportCalendarOrQuarter") or _txt(root, ".//periodOfReport"))
        info["amendment"] = _txt(root, ".//amendmentType").upper()
        info["confidential_omitted"] = _txt(root, ".//isConfidentialOmitted").lower() == "true"
    rows = []
    for name in tables:
        root = _xml(fetch(base + name, "sec", ttl_hours=24 * 365))
        if root.tag != "informationTable" and root.find(".//infoTable") is None:
            continue
        rows.extend(parse_infotable(root, filed))
    info["rows"] = rows
    return info


def _iso(mmddyyyy):
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})", mmddyyyy or "")
    return "%s-%s-%s" % (m.group(3), m.group(1), m.group(2)) if m else (mmddyyyy or "")


def parse_infotable(root, filed):
    """Rows of a 13F information table, values in dollars. Filings before 2023-01-03
    were meant to report thousands of dollars, so those are multiplied by 1,000,
    unless the share prices show the filer used whole dollars anyway."""
    if isinstance(root, (bytes, str)):
        root = _xml(root)
    scale = 1000.0 if (filed or "9999") < "2023-01-03" else 1.0
    out = []
    for it in root.iter("infoTable"):
        try:
            value = float(_txt(it, "value") or 0) * scale
            qty = float(_txt(it, "shrsOrPrnAmt/sshPrnamt") or 0)
        except ValueError:
            continue
        out.append({"name": _txt(it, "nameOfIssuer"), "cls": _txt(it, "titleOfClass"),
                    "cusip": _txt(it, "cusip").upper(), "value": value, "shares": qty,
                    "kind": _txt(it, "shrsOrPrnAmt/sshPrnamtType") or "SH", "option": _txt(it, "putCall").title()})
    # Some older filers already reported whole dollars. If multiplying by 1,000 gives a
    # typical share price in the tens of thousands, the file was in dollars all along.
    prices = sorted(r["value"] / r["shares"] for r in out if r["shares"] and r["kind"] == "SH" and not r["option"])
    typical = prices[len(prices) // 2] if prices else None
    if scale != 1.0 and typical and typical > 2000:
        for r in out:
            r["value"] /= scale
    # And the reverse: since 2023 values must be whole dollars, but some filers still send thousands.
    # A typical share price under $1 gives that away.
    elif scale == 1.0 and typical is not None and typical < 1.0:
        for r in out:
            r["value"] *= 1000.0
    return out


def combine(rows):
    """Sum rows of the same security (a filer lists one row per sub-manager).
    Key: CUSIP plus Put/Call, so options never mix with the shares."""
    pos = {}
    for r in rows:
        k = r["cusip"] + ("|" + r["option"] if r["option"] else "")
        p = pos.setdefault(k, {"key": k, "name": r["name"], "cls": r["cls"], "cusip": r["cusip"], "option": r["option"],
                               "kind": r["kind"], "value": 0.0, "shares": 0.0})
        p["value"] += r["value"]
        p["shares"] += r["shares"]
    return pos


def periods_of(filings):
    return sorted({f["period"] for f in filings if f["period"]}, reverse=True)


def portfolio(cik, period=None, filings=None):
    """The holdings for one quarter, amendments applied: the newest full report
    (the original or a RESTATEMENT amendment) plus any NEW HOLDINGS amendments
    filed after it. Returns {'period','filed','positions','total','sources','notes'}."""
    filings = filings if filings is not None else thirteenf_filings(cik)
    if not filings:
        raise InvestError("This filer has no 13F holdings reports on SEC EDGAR.")
    periods = periods_of(filings)
    period = period or periods[0]
    same = [f for f in filings if f["period"] == period]
    if not same:
        raise InvestError("No 13F for the quarter ending %s. Quarters on file: %s" % (period, ", ".join(periods[:8])))
    docs = [dict(read_13f(cik, f["accn"], f["filed"]), form=f["form"]) for f in sorted(same, key=lambda f: f["filed"])]
    full = [d for d in docs if d["form"] == "13F-HR" or d["amendment"] == "RESTATEMENT"] or docs[:1]
    base = full[-1]
    extra = [d for d in docs if d["form"] == "13F-HR/A" and d["amendment"] == "NEW HOLDINGS" and d["filed"] >= base["filed"]]
    rows = list(base["rows"])
    for d in extra:
        rows.extend(d["rows"])
    positions = sorted(combine(rows).values(), key=lambda p: -p["value"])
    total = sum(p["value"] for p in positions)
    for p in positions:
        p["weight"] = p["value"] / total if total else 0.0
    notes = []
    if any(d["confidential_omitted"] for d in [base] + extra):
        notes.append("The filer asked the SEC to keep some positions secret for now (confidential treatment), so this list is not complete.")
    if extra:
        notes.append("Includes %d amendment(s) that added holdings after the first report." % len(extra))
    if any(p["option"] for p in positions):
        notes.append("Options are shown at the value of the shares they control, not what was paid for them.")
    return {"period": period, "filed": base["filed"], "positions": positions, "total": total,
            "sources": [("%s filed %s" % (d["form"], d["filed"]), d["url"]) for d in [base] + extra], "notes": notes}


def quarter_label(period):
    """2026-09-30 -> 'Q3 2026'."""
    try:
        y, m = int(period[:4]), int(period[5:7])
        return "Q%d %d" % ((m - 1) // 3 + 1, y)
    except (ValueError, IndexError, TypeError):
        return period or ""


def days_between(a, b):
    try:
        return (datetime.date(*map(int, b.split("-"))) - datetime.date(*map(int, a.split("-")))).days
    except (ValueError, TypeError, AttributeError):
        return None


# ---------------------------------------------------------------- 13F names to tickers
#
# A 13F lists a CUSIP and a short issuer name, not a ticker. First the name is
# matched to SEC's company list; any that do not match go to OpenFIGI (a free
# CUSIP lookup), a few at a time, and every answer is cached for good.

_ABBREV = {"AMER": "AMERICA", "PETE": "PETROLEUM", "HLDGS": "HOLDINGS", "HLDG": "HOLDING", "INTL": "INTERNATIONAL",
           "FINL": "FINANCIAL", "SVCS": "SERVICES", "SYS": "SYSTEMS", "TECHNOLOGIES": "TECHNOLOGY", "MTRS": "MOTORS",
           "PHARMACEUTICALS": "PHARMACEUTICAL", "COMMUNICATIONS": "COMMUNICATION", "LABS": "LABORATORIES",
           "MFG": "MANUFACTURING", "BANCORPORATION": "BANCORP", "ENTMT": "ENTERTAINMENT", "SOLUTIONS": "SOLUTION",
           "INDS": "INDUSTRIES", "PPTYS": "PROPERTIES", "RLTY": "REALTY", "TR": "TRUST", "GRP": "GROUP"}
_DROP = {"INC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "PLC", "NV", "SA", "AG", "SE", "LLC", "LP",
         "THE", "NEW", "DEL", "COM", "CL", "CLASS", "A", "B", "C", "HOLDINGS", "HOLDING", "GROUP", "ADR", "SPONSORED",
         "ORD", "SHS", "N", "V", "S", "INCORPORATED", "DE", "MD", "OF", "AND"}


def _name_key(name):
    words = re.sub(r"[^A-Z0-9 ]+", " ", (name or "").upper().replace(".COM", " COM").replace("&", " ")).split()
    words = [_ABBREV.get(w, w) for w in words]
    return " ".join(w for w in words if w not in _DROP)


def _ticker_index():
    idx = {}
    for row in sec_tickers().values():
        k = _name_key(row["title"])
        if k and k not in idx:  # the first listed ticker is SEC's main one for that company
            idx[k] = row["ticker"]
    return idx


def _ticker_titles():
    """{ticker: company name as SEC lists it} for every listed ticker."""
    return {row["ticker"].upper().replace(".", "-"): row["title"] for row in sec_tickers().values()}


def company_name(title):
    """SEC's company title made readable: 'BANK OF AMERICA CORP /DE/' -> 'BANK OF AMERICA CORP'."""
    t = re.sub(r"\s*/[A-Za-z]{2,3}/?\s*$", "", (title or "").strip())
    t = re.sub(r"[.,]+$", "", t).upper()
    return re.sub(r"^(\w+) COM\b", r"\1.COM", t)  # 'AMAZON COM INC' -> 'AMAZON.COM INC'


def _figi_cache_path():
    return os.path.join(cache_dir(), "cusip-tickers.json")


import threading
_CACHE_LOCK = threading.RLock()


def _read_cache_json(path):
    """A cache file as JSON, or {} if it is missing or damaged (it is rebuilt as it is used)."""
    try:
        with _CACHE_LOCK:
            return _read_json(path)
    except (ValueError, OSError):
        return {}


def _write_json_atomic(path, data):
    """Write to a temporary file, then swap it in, so a reader never sees half a file."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


def map_tickers(positions, figi_budget=60):
    """Sets p['ticker'] (or '') on each position, and swaps the 13F's short issuer
    name ('BANK OF AMER CORP') for SEC's company name once the ticker is known.
    A name match that would give two different securities the same ticker
    (class A and class C shares) is checked by CUSIP instead.
    Returns how many are still unknown."""
    idx = _ticker_index()
    cache = _read_cache_json(_figi_cache_path())
    todo = []
    by_name = {}
    for p in positions:
        if p.get("ticker"):
            continue
        if cache.get(p["cusip"]):
            p["ticker"] = cache[p["cusip"]]
            continue
        p["ticker"] = idx.get(_name_key(p["name"]), "")
        if p["ticker"]:
            by_name.setdefault(p["ticker"], set()).add(p["cusip"])
    clash = {t for t, cus in by_name.items() if len(cus) > 1}
    for p in positions:
        if p["ticker"] in clash and not cache.get(p["cusip"]):
            p["ticker"] = ""
        if not p["ticker"] and p["cusip"] not in todo and p["cusip"] not in cache:
            todo.append(p["cusip"])
    found = openfigi(todo[:figi_budget]) if todo and figi_budget else {}
    if found:
        with _CACHE_LOCK:  # several bots can map tickers at once (The Matchmaker loads 17 portfolios in parallel)
            merged = _read_cache_json(_figi_cache_path())
            merged.update(found)
            _write_json_atomic(_figi_cache_path(), merged)
    titles = _ticker_titles()
    for p in positions:
        if not p["ticker"] and found.get(p["cusip"]):
            p["ticker"] = found[p["cusip"]]
        title = titles.get((p["ticker"] or "").upper())
        if title:
            p.setdefault("issuer", p["name"])
            p["name"] = company_name(title)
    return sum(1 for p in positions if not p["ticker"])


def openfigi(cusips):
    """{cusip: ticker} from OpenFIGI's free mapping API (10 per request, no key needed).
    Unknown CUSIPs map to '' so they are not asked again. Returns {} if it cannot be reached."""
    out = {}
    if os.environ.get("INVESTOR_OFFLINE"):
        return out
    key = load_config().get("openfigi_key")
    for i in range(0, len(cusips), 10):
        chunk = cusips[i:i + 10]
        jobs = [{"idType": "ID_CUSIP", "idValue": c, "exchCode": "US"} for c in chunk]
        headers = {"Content-Type": "application/json"}
        if key:
            headers["X-OPENFIGI-APIKEY"] = key
        try:
            res = json.loads(post("https://api.openfigi.com/v3/mapping", json.dumps(jobs).encode(), headers,
                                  ttl_hours=0).decode("utf-8"))
        except (InvestError, ValueError):
            break
        for c, r in zip(chunk, res):
            data = (r or {}).get("data") or []
            common = [d for d in data if (d.get("securityType") or "").lower() in ("common stock", "adr", "reit", "etp")] or data
            out[c] = (common[0].get("ticker") or "").replace("/", "-").replace(" ", "-") if common else ""
        if not key and i + 10 < len(cusips):
            time.sleep(2.5)  # free use allows about 25 requests a minute
    return out


# ---------------------------------------------------------------- comparing two quarters

def changes(cur, prev):
    """Sort every holding into new, added, trimmed, sold out or unchanged, by share count.
    Each row: status, name, ticker, shares_now, shares_before, change (fraction),
    value_now, flow (shares changed x the quarter-end price), split (bool)."""
    cur_p = {p["key"]: p for p in cur["positions"]}
    prev_p = {p["key"]: p for p in prev["positions"]}
    out = []
    for k in set(cur_p) | set(prev_p):
        c, b = cur_p.get(k), prev_p.get(k)
        now, before = (c["shares"] if c else 0.0), (b["shares"] if b else 0.0)
        ref = c or b
        price = (c["value"] / c["shares"]) if c and c["shares"] else ((b["value"] / b["shares"]) if b and b["shares"] else 0.0)
        split = False
        if c and b and before and now:
            ratio = now / before
            vratio = (c["value"] / b["value"]) if b["value"] else 1.0
            for r in (2, 3, 4, 5, 10, 20, 0.5, 0.25, 0.1):
                if abs(ratio - r) < 0.002 * r and 0.6 < vratio < 1.6:
                    split = True
        if not b:
            status = "new"
        elif not c:
            status = "sold"
        elif split:
            status = "same"
        elif now > before * 1.005:
            status = "added"
        elif now < before * 0.995:
            status = "trimmed"
        else:
            status = "same"
        out.append({"key": k, "status": status, "name": ref["name"], "ticker": (c or {}).get("ticker") or (b or {}).get("ticker", ""),
                    "cusip": ref["cusip"], "option": ref["option"], "cls": ref["cls"], "shares_now": now,
                    "shares_before": before, "change": ((now - before) / before) if before else None,
                    "value_now": c["value"] if c else 0.0, "value_before": b["value"] if b else 0.0,
                    "weight_now": c["weight"] if c else 0.0, "weight_before": b["weight"] if b else 0.0,
                    "flow": (now - before) * price if not split else 0.0, "split": split})
    out.sort(key=lambda r: -abs(r["flow"]))
    return out


# ---------------------------------------------------------------- Congress: people and committees
#
# Who sits on which committee comes from the free, volunteer-maintained
# @unitedstates/congress-legislators data (updated as assignments change).

LEGISLATORS = "https://unitedstates.github.io/congress-legislators/"


def legislators():
    return fetch_json(LEGISLATORS + "legislators-current.json", ttl_hours=24)


def committee_list():
    return fetch_json(LEGISLATORS + "committees-current.json", ttl_hours=24)


def committee_membership():
    return fetch_json(LEGISLATORS + "committee-membership-current.json", ttl_hours=24)


def _plain(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    return _norm("".join(ch for ch in s if not unicodedata.combining(ch)))


def _member_row(p):
    t = p["terms"][-1]
    nm = p["name"]
    return {"bioguide": p["id"]["bioguide"], "name": nm.get("official_full") or "%s %s" % (nm["first"], nm["last"]),
            "first": nm.get("first", ""), "last": nm.get("last", ""), "nickname": nm.get("nickname", ""),
            "chamber": "senate" if t["type"] == "sen" else "house", "state": t["state"],
            "district": t.get("district"), "party": t.get("party", "")}


def find_member(query, required=True):
    """A current member of Congress from a name ('Nancy Pelosi', 'Pelosi', 'Sen. Tuberville').
    Returns dict: bioguide, name, first, last, chamber ('house'/'senate'), state, district, party."""
    q = re.sub(r"^(rep|sen|senator|representative|congressman|congresswoman|hon|speaker|leader)\s+", "", _plain(query))
    people = []
    for p in legislators():
        nm = p["name"]
        names = {_plain(nm.get("official_full") or ""), _plain("%s %s" % (nm.get("first", ""), nm.get("last", ""))),
                 _plain("%s %s" % (nm.get("nickname", ""), nm.get("last", ""))) if nm.get("nickname") else ""} - {""}
        people.append((p, names, _plain(nm.get("last", ""))))
    hit = [x for x in people if q in x[1]] or [x for x in people if x[2] == q]
    if not hit:
        words = q.split()
        hit = [x for x in people if len(words) > 1 and words[-1] == x[2] and any(n.startswith(words[0]) for n in x[1])]
    if len(hit) == 1:
        return _member_row(hit[0][0])
    if not required:
        return None
    if hit:
        raise InvestError("More than one member of Congress is called \"%s\". Use the full name:\n%s" % (
            query, "\n".join("  %s (%s, %s)" % (r["name"], r["state"], r["chamber"].title())
                             for r in (_member_row(x[0]) for x in hit))))
    raise InvestError("\"%s\" is not a current member of Congress (the list covers sitting members only)." % query)


def suggest_members(n=8, extra=("Nancy Pelosi",)):
    """Members of Congress worth checking: House members who filed electronic trade reports in the
    last 12 months and sit on a committee that oversees an industry, busiest first, alternating
    parties so neither side dominates the list. Returns [{'member','reports','committees'}]."""
    since = (today() - datetime.timedelta(days=365)).isoformat()
    counts = {}
    for year in (today().year - 1, today().year):
        try:
            index = house_index(year)
        except InvestError:
            continue
        for r in index:
            if r["FilingType"] == "P" and r["DocID"].startswith("2") and _mdy(r["FilingDate"]) >= since:
                k = (_plain(r["Last"]), (r["StateDst"] or "")[:2])
                counts[k] = counts.get(k, 0) + 1
    people = [_member_row(p) for p in legislators()]
    by_key = {(_plain(m["last"]), m["state"]): m for m in people if m["chamber"] == "house"}
    rows = []
    for k, c in sorted(counts.items(), key=lambda kv: -kv[1]):
        m = by_key.get(k)
        if not m or c < 3:
            continue
        cm = member_committees(m["bioguide"])
        committee_industries(cm)
        if not any(x["industries"] for x in cm):
            continue
        rows.append({"member": m, "reports": c, "committees": cm})
    by_party = {}
    for r in rows:
        by_party.setdefault(r["member"]["party"][:1], []).append(r)
    order, picked = sorted(by_party, key=lambda p: -len(by_party[p])), []
    while len(picked) < n and any(by_party.values()):
        for p in order:
            if by_party[p] and len(picked) < n:
                picked.append(by_party[p].pop(0))
    for name in extra:
        m = find_member(name, required=False)
        if m and all(x["member"]["bioguide"] != m["bioguide"] for x in picked):
            cm = member_committees(m["bioguide"])
            committee_industries(cm)
            picked.append({"member": m, "reports": counts.get((_plain(m["last"]), m["state"]), 0), "committees": cm})
    return picked


def member_committees(bioguide):
    """[{'id','name','role','subs':[names]}] for one member: full committees, with subcommittees under each."""
    names, subnames = {}, {}
    for c in committee_list():
        names[c["thomas_id"]] = c["name"]
        for s in c.get("subcommittees") or []:
            subnames[c["thomas_id"] + s["thomas_id"]] = s["name"]
    out = {}
    for cid, members in committee_membership().items():
        m = next((m for m in members if m.get("bioguide") == bioguide), None)
        if not m:
            continue
        parent = cid[:4]
        row = out.setdefault(parent, {"id": parent, "name": names.get(parent, parent), "role": "", "subs": []})
        if cid == parent:
            row["role"] = m.get("title", "")
        else:
            row["subs"].append(subnames.get(cid, cid))
    return sorted(out.values(), key=lambda r: r["name"])


# ---------------------------------------------------------------- Congress: trade reports (STOCK Act)

AMOUNT_RE = r"(?:\$[\d,]+\s*-\s*\$[\d,]+|Over \$[\d,]+|Spouse/DC Over \$[\d,]+|\$[\d,]+\s*\+|\$[\d,]+\.\d{2}\b)"


def amount_range(text):
    """'$1,001 - $15,000' -> (1001, 15000); 'Over $50,000,000' -> (50000000, None)."""
    nums = [float(n.replace(",", "")) for n in re.findall(r"\$([\d,]+(?:\.\d+)?)", text or "")]
    if len(nums) >= 2:
        return nums[0], nums[1]
    if nums and ("over" in (text or "").lower() or "+" in (text or "")):
        return nums[0], None
    if nums:  # one exact figure, e.g. '$15.00' for shares received in a spin-off
        return nums[0], nums[0]
    return None, None


def _mdy(s):
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2))) if m else ""


def _txn_type(t):
    t = (t or "").strip().lower()
    if t.startswith("p"):
        return "buy"
    if "partial" in t:
        return "sell (partial)"
    if t.startswith("s"):
        return "sell"
    if t.startswith("e"):
        return "exchange"
    return t or "?"


# House: the Clerk publishes a yearly index of every filing, and each PTR as a PDF.
HOUSE = "https://disclosures-clerk.house.gov/public_disc/"


def house_index(year):
    import zipfile
    ttl = 6 if year >= today().year else 24 * 30
    body = fetch(HOUSE + "financial-pdfs/%dFD.zip" % year, ttl_hours=ttl)
    try:
        z = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile:
        raise InvestError("The House Clerk's %d index could not be opened." % year)
    xml_name = next((n for n in z.namelist() if n.lower().endswith(".xml")), None)
    if not xml_name:
        raise InvestError("The House Clerk's %d index has no XML file." % year)
    root = _xml(z.read(xml_name))
    return [{k: _txt(m, k) for k in ("Prefix", "Last", "First", "Suffix", "FilingType", "StateDst", "Year",
                                     "FilingDate", "DocID")} for m in root.iter("Member")]


def house_ptr_list(member, since):
    out = []
    for year in range(int(since[:4]), today().year + 1):
        try:
            index = house_index(year)
        except InvestError:
            if year == today().year:  # early January: this year's index may not exist yet
                continue
            raise
        for r in index:
            if r["FilingType"] != "P" or _plain(r["Last"]) != _plain(member["last"]):
                continue
            sd = r["StateDst"] or ""
            if sd[:2] != member["state"]:
                continue
            try:
                if member.get("district") is not None and int(sd[2:] or 0) != int(member["district"]):
                    continue
            except ValueError:
                pass
            filed = _mdy(r["FilingDate"])
            if filed and filed < since:
                continue
            yr = r["Year"] or str(year)
            out.append({"doc_id": r["DocID"], "filed": filed, "url": HOUSE + "ptr-pdfs/%s/%s.pdf" % (yr, r["DocID"])})
    seen, uniq = set(), []
    for r in sorted(out, key=lambda r: r["filed"], reverse=True):
        if r["doc_id"] not in seen:
            seen.add(r["doc_id"])
            uniq.append(r)
    return uniq


def pdf_text(body):
    """Text of a PDF, with pypdf if it is installed, else the pdftotext program.
    Raises InvestError('needs pypdf ...') when neither is there."""
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(body))
        return "\n".join((pg.extract_text() or "") for pg in reader.pages)
    except ImportError:
        pass
    import shutil
    import subprocess
    if shutil.which("pdftotext"):
        res = subprocess.run(["pdftotext", "-layout", "-", "-"], input=body, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=60)
        return res.stdout.decode("utf-8", "replace")
    raise InvestError("needs pypdf: House trade reports are PDFs. Install the free PDF reader once with:  "
                      "python -m pip install pypdf")


_TAIL = re.compile(r"(?<![A-Za-z])(P|S \(partial\)|S|E)\s+(\d{1,2}/\d{1,2}/\d{4})\s*(\d{1,2}/\d{1,2}/\d{4})\s*(%s)" % AMOUNT_RE)
_LABELS = re.compile(r"\b(?:F S|S O|D|C|L|I P O|Filing Status|Subholding Of|Description|Comments|Location)\s*:\s*")
_ASSET_TAGS = r"\[(?:ST|OP|EF|MF|GS|CS|PS|AB|OT|BA|CT|HN|OL|RS|IH|PE|FN|SA|OI|DO|FA|IR|VA|WU|DB|EQ|5F|5P|PM|RE|CO|ET)\]"


_LABEL_LINE = re.compile(r"(?:F S|S O|D|C|L|Filing Status|Subholding Of|Description|Comments|Location)\s*:")
_RUNS_ON = re.compile(r"(?:[,\-&/]|\b(?:of|and|the|a|an|to|for|in|on|with|from|at|by|or))$", re.I)


def _split_labels(chunk):
    """Split 'S O: Family Trust\\nEaton Corp PLC Ordinary\\nShares (ETN)' into the previous row's
    label text and this row's asset name. A label's text runs on to the next line only when
    that line starts in lower case, or with a digit after an unfinished line, or when the
    line before it ends mid-phrase ('... expiration date of'). Returns (labels, asset)."""
    lines = [ln.strip() for ln in chunk.split("\n") if ln.strip()]
    last = max((i for i, ln in enumerate(lines) if _LABEL_LINE.match(ln)), default=None)
    if last is None:
        return "", chunk
    j = last + 1
    while j < len(lines):
        prev, nxt = lines[j - 1], lines[j]
        cont = (nxt[:1].islower() or (nxt[:1].isdigit() and not prev.endswith(".")) or _RUNS_ON.search(prev)
                or _LABEL_LINE.match(nxt) or nxt[:1] in "-,;)&")
        if not cont:
            break
        j += 1
    if j >= len(lines) and len(lines) > last + 1:
        j = len(lines) - 1  # never leave a row without a name: its last line is the asset
    return "\n".join(lines[:j]), "\n".join(lines[j:])


def parse_house_ptr(text):
    """Transactions from the text of an electronic House PTR. Returns (trades, warnings).
    Each trade: owner, asset, ticker, asset_type, type, date, notified, amount, low, high, note."""
    # pypdf keeps the PDF's hidden null characters inside labels ('F\x00 S\x00: New').
    # Line breaks are kept: they show where a label's text ends and the next asset name starts.
    flat = (text or "").replace("\x00", "")
    flat = re.sub(r" *\n[\s]*", "\n", re.sub(r"[ \t\r\f\v]+", " ", flat)).strip()
    head = re.search(r"Cap\.?\s*Gains\s*>?\s*\$200\??", flat)
    start = head.end() if head else 0
    # a table that runs onto the next page repeats its header (and the filing ID) mid-row
    flat = flat[:start] + re.sub(r"\s*(?:Filing ID #\d+\s*)?ID\s+Owner\s+Asset\s+Transaction\s+Type\s+Date\s+Notification\s+"
                                 r"Date\s+Amount\s+Cap\.?\s*Gains\s*>?\s*\$200\??\s*", "\n", flat[start:])
    flat = re.sub(r"\s*Filing ID #\d+\s*", "\n", flat)
    # an amended report starts each row with its transaction ID ('2000152815SP Bitcoin ...')
    flat = re.sub(r"(?m)^\d{6,}(?=(?:SP|JT|DC)\s|[A-Z])", "", flat)
    # a row cut by that page break: its type, dates and amount come before the rest of its name
    # ('Tempus AI - Class A CommonP 01/16/2026 01/16/2026 $50,001 - Stock (TEM) [ST] $100,000').
    # A whole row always has its [XX] asset code just before the type, so any other text there means a cut row.
    flat = re.sub(r"(?<=[^\]\s])\s*(P|S\s\(partial\)|S|E)\s+(\d{1,2}/\d{1,2}/\d{4})\s*(\d{1,2}/\d{1,2}/\d{4})\s*"
                  r"(\$[\d,]+\s*-)\s+([^\[\]$]{0,120}?\[[A-Z0-9]{2}\])\s*(\$[\d,]+)",
                  r" \5 \1 \2\3\4 \6", flat)
    flat = re.sub(r"(?<=[^\]\s])\s*(P|S\s\(partial\)|S|E)\s+(\d{1,2}/\d{1,2}/\d{4})\s*(\d{1,2}/\d{1,2}/\d{4})\s*"
                  r"(%s)\s+([^\[\]$:]{0,120}?\[[A-Z0-9]{2}\])" % AMOUNT_RE, r" \5 \1 \2\3\4", flat)
    trades, warnings = [], []
    prev_end = start
    for m in _TAIL.finditer(flat, start):
        between = flat[prev_end:m.start()]
        tag = re.search(r"\[([A-Z0-9]{2})\]\s*$", between)
        if not tag:
            prev_end = m.end()
            continue
        chunk = between[:tag.start()].rstrip()
        # before the asset name sit the previous row's labels (F S:, S O:, D:)
        # one-word labels ("F S: New") never run into the asset name
        chunk = re.sub(r"\b(?:F S|Filing Status)\s*:\s*(?:New|Amended|Partial|Original)\b", " ", chunk).strip()
        if trades:
            note = ""
            owner_m = list(re.finditer(r"(?:^|\s)(SP|JT|DC)\s", chunk + " "))
            if owner_m:
                cut = owner_m[-1].start()
                note, chunk = chunk[:cut], chunk[cut:]
            else:  # no owner code (the member's own trade): the asset starts on the line after the labels
                note, chunk = _split_labels(chunk)
            desc = re.search(r"\bD(?:escription)?\s*:\s*(.+)$", note, re.S)
            if desc:
                trades[-1]["note"] = re.sub(r"\s+", " ", desc.group(1)).strip()
        owner = ""
        om = re.match(r"\s*(SP|JT|DC)\s+", chunk)
        if om:
            owner, chunk = om.group(1), chunk[om.end():]
        chunk = re.sub(r"\s+", " ", chunk).strip()
        tk = re.search(r"\(([A-Z][A-Z0-9.\-]{0,6})\)\s*$", chunk)
        low, high = amount_range(m.group(4))
        trades.append({"owner": {"SP": "spouse", "JT": "joint", "DC": "dependent child"}.get(owner, "self"),
                       "asset": chunk.strip(" -,"), "ticker": tk.group(1).replace(".", "-") if tk else "",
                       "asset_type": tag.group(1), "type": _txn_type(m.group(1)), "date": _mdy(m.group(2)),
                       "notified": _mdy(m.group(3)), "amount": re.sub(r"\s+", " ", m.group(4)), "low": low,
                       "high": high, "note": ""})
        prev_end = m.end()
    if trades:  # the last row's description (stopping before the asset-code footnote and the sections after it)
        tail = re.split(r"\* For the complete list|\bI V D\b|Investment Vehicle Details|\bI P O\b|Initial Public Offering",
                        flat[prev_end:])[0]
        desc = re.search(r"\bD(?:escription)?\s*:\s*(.+?)\s*(?:\bC\s*:|$)", tail, re.S)
        if desc:
            trades[-1]["note"] = re.sub(r"\s+", " ", desc.group(1)).strip()
    tags = len(re.findall(_ASSET_TAGS, flat[start:]))
    if tags > len(trades):
        warnings.append("Read %d trades but the report seems to list %d. Open the PDF to check the rest." % (len(trades), tags))
    if not trades and len(flat.strip()) < 200:
        warnings.append("This report has no readable text (probably a scanned paper filing). Open the PDF to read it.")
    return trades, warnings


# House yearly report ("Annual Report", filed each May): Schedule A lists every asset
# the member, spouse and children held at the end of the year, as value ranges.

ASSET_GROUPS = [  # (label, House asset-type codes)
    ("Stocks", ["ST", "RS"]),
    ("Options", ["OP", "SA"]),
    ("Funds", ["EF", "MF", "ET", "RE", "5F", "5P", "MA", "IC"]),
    ("Real estate", ["RP", "FA"]),
    ("Private investments", ["OL", "OI", "PS", "AB", "HE", "HN", "DS", "TR"]),
    ("Bonds", ["CS", "GS"]),
    ("Cash", ["BA", "BK", "IH"]),
    ("Retirement and insurance", ["4K", "IR", "PE", "DB", "5C", "FN", "VA", "VI", "WU"]),
    ("Crypto", ["CT"]),
]


def asset_group(code):
    return next((g for g, codes in ASSET_GROUPS if code in codes), "Other")


def house_annual_filing(member):
    """The member's latest electronic yearly report: {'doc_id','year','filed','url'} or None.
    Paper reports (ID not starting with 1) are returned with 'paper': True."""
    best = None
    for year in (today().year - 1, today().year - 2):
        try:
            index = house_index(year)
        except InvestError:
            continue
        for r in index:
            if r["FilingType"] != "O" or _plain(r["Last"]) != _plain(member["last"]) or (r["StateDst"] or "")[:2] != member["state"]:
                continue
            filed = _mdy(r["FilingDate"])
            if not best or filed > best["filed"]:
                best = {"doc_id": r["DocID"], "year": int(r["Year"] or year), "filed": filed,
                        "url": HOUSE + "financial-pdfs/%s/%s.pdf" % (r["Year"] or year, r["DocID"]),
                        "paper": not r["DocID"].startswith("1")}
        if best:
            return best
    return best


_VALUE_RE = r"(?:%s|Spouse/DC Over \$[\d,]+|Undetermined|None)" % AMOUNT_RE


def parse_house_annual(text):
    """Assets from Schedule A of a House yearly report. Returns (assets, warnings).
    Each asset: name, ticker, code, group, owner, value (text), low, high. Assets worth 'None'
    (sold during the year) are left out."""
    t = re.sub(r" *\n\s*", "\n", re.sub(r"[ \t\r\f\v]+", " ", (text or "").replace("\x00", "")))
    a = re.search(r"\nS A:[^\n]*\n", t)
    b = re.search(r"\nS B:", t)
    if not a:
        return [], ["Could not find the list of assets in this report."]
    sec = t[a.end():b.start() if b and b.start() > a.end() else len(t)]
    sec = re.sub(r"\s*(?:Filing ID #\d+\s*)?Asset\s+Owner\s+Value of Asset\s+Income Type\(s\)\s+Income\s+Tx\.\s*>\s*"
                 r"\$1,000\?\s*", "\n", sec)
    sec = re.sub(r"\s*Filing ID #\d+\s*", "\n", sec)
    # a value range cut by a page break: '[OL] SP $100,001 - None' ... '$250,000'
    sec = re.sub(r"(\]\s*(?:(?:SP|JT|DC)\s+)?)(\$[\d,]+\s*-)\s*(None|[A-Za-z][^\n$]{0,40})\s*\n\s*(\$[\d,]+)",
                 lambda m: "%s%s %s\n%s" % (m.group(1), m.group(2), m.group(4), m.group(3)), sec)
    row_re = re.compile(r"\[([A-Z0-9]{2})\]\s*(?:(SP|JT|DC)\s+)?(%s)" % _VALUE_RE)
    assets, prev_end = [], 0
    for m in row_re.finditer(sec):
        chunk = sec[prev_end:m.start()]
        if assets:
            # the previous row's income type and amount come first (a few short lines at most),
            # then its L:/D:/C: labels
            cut = re.match(r"\s*(?:[^\n$\[]*\n){0,3}?[^\n$\[]*?(?:%s|\bNone\b)" % AMOUNT_RE, chunk)
            chunk = chunk[cut.end():] if cut else re.sub(r"^\s*(?:Tax-Deferred|None)\b", "", chunk)
            _, chunk = _split_labels(chunk)
        name = re.sub(r"\s+", " ", chunk).strip(" ,-")
        name = name.split("\u21d2")[-1].strip()  # 'Brokerage Account => Microsoft (MSFT)': keep the holding
        tk = re.search(r"\(([A-Z][A-Z0-9.\-]{0,6})\)\s*$", name)
        low, high = amount_range(m.group(3)) if m.group(3) not in ("None", "Undetermined") else (None, None)
        prev_end = m.end()
        if m.group(3) == "None" or not name:
            continue
        assets.append({"name": name, "ticker": tk.group(1).replace(".", "-") if tk else "", "code": m.group(1),
                       "group": asset_group(m.group(1)), "owner": {"SP": "spouse", "JT": "joint", "DC": "child"}.get(m.group(2), "self"),
                       "value": re.sub(r"\s+", " ", m.group(3)), "low": low, "high": high})
    warnings = []
    # a row cut by a page break is repeated in full on the next page, so one or two loose codes are normal
    loose = sum(1 for m in re.finditer(r"\[[A-Z0-9]{2}\]", sec) if not row_re.match(sec, m.start()))
    if loose > 2:
        warnings.append("%d assets in the yearly report could not be read. Open the PDF to check." % loose)
    return assets, warnings


def mid(low, high):
    """The middle of a reported range (or its floor when the range is open)."""
    if low is None:
        return 0.0
    return (low + high) / 2.0 if high else low


def house_holdings(member):
    """What a House member owned at the end of their latest yearly report.
    Returns {'filing', 'year', 'assets', 'warnings'} or None when there is no readable report."""
    f = house_annual_filing(member)
    if not f:
        return None
    if f["paper"]:
        return {"filing": f, "year": f["year"], "assets": [], "warnings": [
            "The %d yearly report was filed on paper (a scanned image), so it cannot be read automatically." % f["year"]]}
    assets, warn = parse_house_annual(pdf_text(fetch(f["url"], ttl_hours=24 * 365)))
    return {"filing": f, "year": f["year"], "assets": assets, "warnings": warn}


def house_trades(member, since):
    trades, filings, warnings, paper = [], [], [], []
    for f in house_ptr_list(member, since):
        body = fetch(f["url"], ttl_hours=24 * 365)
        rows, warn = parse_house_ptr(pdf_text(body))
        is_paper = not rows and any("no readable text" in w for w in warn)
        for r in rows:
            r.update({"filed": f["filed"], "source": f["url"]})
        filings.append(dict(f, trades=len(rows), warnings=warn, paper=is_paper))
        if is_paper:
            paper.append(f)
        else:
            warnings.extend("Report filed %s (%s): %s" % (f["filed"], f["url"], w) for w in warn)
        trades.extend(rows)
    if paper:
        warnings.insert(0, "%d of %d trade reports were filed on paper (scanned images), which cannot be read automatically, "
                           "so their trades are not counted here. Open them from the sources list to read them."
                        % (len(paper), len(filings)))
    return trades, filings, warnings


# Senate: the eFD site shows each electronic PTR as an HTML table. It asks every
# visitor to agree to its terms first, so the user agrees once (saved in the config).
SENATE = "https://efdsearch.senate.gov"
_senate = {"opener": None, "csrf": ""}

SENATE_TERMS = ("The Senate's disclosure site asks every visitor to agree that they will not use the reports for "
                "an unlawful purpose, for any commercial purpose other than news and communications media, or to "
                "work out anyone's credit rating or to raise money (the rule in 5 U.S.C. 13107). Ask the user if "
                "they agree; if yes, run:  python copykit.py agree-senate-terms")


def senate_terms_ok():
    return bool(load_config().get("senate_terms_ok")) or bool(os.environ.get("INVESTOR_OFFLINE"))


def save_setting(key, value):
    path = os.path.join(home_dir(), "config.json")
    cfg = _read_json(path)
    cfg[key] = value
    os.makedirs(home_dir(), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    return path


def _senate_session():
    if _senate["opener"] or os.environ.get("INVESTOR_OFFLINE"):
        return
    if not senate_terms_ok():
        raise InvestError("senate terms: " + SENATE_TERMS)
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    hdr = {"User-Agent": BROWSER_UA}
    try:
        home = op.open(urllib.request.Request(SENATE + "/search/home/", headers=hdr), timeout=30).read().decode("utf-8", "replace")
        tok = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', home)
        data = urllib.parse.urlencode({"prohibition_agreement": "1", "csrfmiddlewaretoken": tok.group(1) if tok else ""}).encode()
        op.open(urllib.request.Request(SENATE + "/search/home/", data=data,
                                       headers=dict(hdr, Referer=SENATE + "/search/home/")), timeout=30).read()
    except (urllib.error.URLError, OSError) as e:
        raise InvestError("The Senate disclosure site could not be reached: %s" % e)
    _senate["opener"] = op
    _senate["csrf"] = next((c.value for c in jar if c.name == "csrftoken"), "")


def senate_ptr_list(member, since):
    fields = {"start": "0", "length": "100", "report_types": "[11]", "filer_types": "[]",
              "submitted_start_date": "%s/%s/%s 00:00:00" % (since[5:7], since[8:10], since[:4]),
              "submitted_end_date": "", "candidate_state": "", "senator_state": "", "office_id": "",
              "first_name": "", "last_name": member["last"]}
    key = url_key(SENATE + "/search/report/data/?" + urllib.parse.urlencode(sorted(fields.items())))
    _senate_session()
    body = post(SENATE + "/search/report/data/", None, {"Referer": SENATE + "/search/"}, ttl_hours=6, key=key,
                form=dict(fields, csrfmiddlewaretoken=_senate["csrf"]), opener=_senate["opener"],
                extra_headers={"X-CSRFToken": _senate["csrf"]})
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError:
        raise InvestError("The Senate disclosure site sent something unexpected. Try again in a minute.")
    firsts = {_plain(member["first"]), _plain(member.get("nickname", ""))} - {""}
    out = []
    for row in data.get("data") or []:
        first, last, link, filed = _plain(row[0]), _plain(row[1]), row[3], row[4]
        if last != _plain(member["last"]) or (firsts and not any(first.startswith(f) or f.startswith(first) for f in firsts)):
            continue
        href = re.search(r'href="([^"]+)"', link)
        if not href:
            continue
        out.append({"url": SENATE + href.group(1), "filed": _mdy(filed), "paper": "/paper/" in href.group(1),
                    "title": re.sub(r"<[^>]+>", "", link).strip()})
    return out


def parse_senate_ptr(html_text):
    """Rows of an electronic Senate PTR table."""
    rows_html = re.findall(r"<tr[^>]*>(.*?)</tr>", html_text or "", re.S | re.I)
    if not rows_html:
        return []

    def cells(r, tag):
        return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), r, re.S | re.I)]

    head = [h.lower() for h in cells(rows_html[0], "th")]

    def col(name, exact=False):
        return next((i for i, h in enumerate(head) if (h == name if exact else name in h)), None)

    ix = {"date": col("transaction date"), "owner": col("owner"), "ticker": col("ticker"), "asset": col("asset name"),
          "atype": col("asset type"), "type": col("type", exact=True), "amount": col("amount"), "comment": col("comment")}
    out = []
    for r in rows_html[1:]:
        c = cells(r, "td")
        if len(c) < 5:
            continue

        def g(k):
            i = ix.get(k)
            return c[i] if i is not None and i < len(c) else ""
        low, high = amount_range(g("amount"))
        tk = g("ticker")
        out.append({"owner": (g("owner") or "self").lower(), "asset": g("asset"),
                    "ticker": "" if tk in ("--", "") else tk.split()[0].replace(".", "-").upper(),
                    "asset_type": g("atype"), "type": _txn_type(g("type")), "date": _mdy(g("date")),
                    "notified": "", "amount": g("amount"), "low": low, "high": high, "note": g("comment").strip("- ")})
    return out


def senate_trades(member, since):
    trades, filings, warnings = [], [], []
    for f in senate_ptr_list(member, since):
        if f["paper"]:
            filings.append(dict(f, trades=0))
            continue
        page_html = fetch(f["url"], ttl_hours=24 * 365, opener=_senate["opener"]).decode("utf-8", "replace")
        rows = parse_senate_ptr(page_html)
        for r in rows:
            r.update({"filed": f["filed"], "source": f["url"]})
        filings.append(dict(f, trades=len(rows)))
        trades.extend(rows)
    paper = [f for f in filings if f["paper"]]
    if paper:
        warnings.insert(0, "%d of %d trade reports were filed on paper (scanned images), which cannot be read automatically, "
                           "so their trades are not counted here. Open them from the sources list to read them."
                        % (len(paper), len(filings)))
    return trades, filings, warnings


def member_trades(member, days=365):
    """Every trade a member reported in the last `days` days (by trade date), newest first.
    Returns (trades, filings, warnings)."""
    since = (today() - datetime.timedelta(days=days)).isoformat()
    filed_since = (today() - datetime.timedelta(days=days)).isoformat()
    if member["chamber"] == "house":
        trades, filings, warnings = house_trades(member, filed_since)
    else:
        trades, filings, warnings = senate_trades(member, filed_since)
    trades = [t for t in trades if (t["date"] or t["filed"]) >= since]
    for t in trades:
        # shares given to a charity are reported as a sale, but nothing was sold
        if t["type"].startswith("sell") and GIFT_RE.search(t.get("note") or ""):
            t["type"] = "gift"
    trades.sort(key=lambda t: (t["date"], t["ticker"]), reverse=True)
    return trades, filings, warnings


GIFT_RE = re.compile(r"donor[- ]advised|charit|\bgift|\bdonat|contribution of [\d,]+ shares", re.I)


def short_asset(asset):
    """'Bloom Energy Corporation Class A Common Stock (BE)' -> 'Bloom Energy Corporation'."""
    a = re.sub(r"\s*\([A-Z0-9.:\-]{1,12}\)\s*$", "", (asset or "").split(" - ")[0]).strip()
    a = re.sub(r"[\s,]*\b(?:Class [A-Z]\s+)?(?:Common Stock|Common Shares|Ordinary Shares|New York Registry Shares|"
               r"American Depositary Shares|Units)\b.*$", "", a, flags=re.I).strip(" ,-")
    a = re.sub(r"\s+New$", "", a)  # 'Berkshire Hathaway Inc. New'
    return a or (asset or "")


def plural(n, word):
    """plural(1, 'buy') -> '1 buy'; plural(2, 'buy') -> '2 buys'."""
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


# ---------------------------------------------------------------- daily prices (Yahoo Finance)

def daily_closes(ticker, years=2, ttl_hours=12.0):
    """(dates, closes) of a US stock over the last few years, dividends and splits folded in
    (Yahoo's adjusted close). Raises InvestError when Yahoo has no chart."""
    sym = ticker.strip().upper().replace(".", "-")
    end = ((today() - datetime.date(1970, 1, 1)).days + 1) * 86400
    start = end - int(years * 365.25 * 86400)
    url = ("https://query2.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d&interval=1d&events=div%%2Csplit"
           % (urllib.parse.quote(sym), start, end))
    key = url_key("https://query2.finance.yahoo.com/v8/finance/chart/%s?years=%s&interval=1d" % (urllib.parse.quote(sym), years))
    try:
        data = fetch_json(url, "yahoo", ttl_hours, key)
    except InvestError:
        raise InvestError("No price history for %s" % ticker)
    res = ((data.get("chart") or {}).get("result") or [None])[0]
    if not res:
        raise InvestError("No price history for %s" % ticker)
    ts = res.get("timestamp") or []
    adj = ((res.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []
    close = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    off = (res.get("meta") or {}).get("gmtoffset", 0) or 0
    dates, out = [], []
    for i, t in enumerate(ts):
        c = adj[i] if i < len(adj) and adj[i] is not None else (close[i] if i < len(close) else None)
        if c is None:
            continue
        d = (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=t + off)).date().isoformat()
        if dates and dates[-1] == d:
            out[-1] = c
            continue
        dates.append(d)
        out.append(c)
    if len(out) < 20:
        raise InvestError("No price history for %s" % ticker)
    return dates, out


def close_on(series, day):
    """The first close on or after `day` (YYYY-MM-DD), or None if the series ends before it."""
    import bisect
    dates, closes = series
    i = bisect.bisect_left(dates, day)
    return (closes[i], dates[i]) if i < len(dates) else (None, None)


def house_ptrs_filed(since):
    """Every electronic House trade report filed since `since`: [{'last','first','state','doc_id','filed','url'}]."""
    out = []
    for year in range(int(since[:4]), today().year + 1):
        try:
            index = house_index(year)
        except InvestError:
            continue
        for r in index:
            if r["FilingType"] != "P" or not r["DocID"].startswith("2"):
                continue
            filed = _mdy(r["FilingDate"])
            if filed < since:
                continue
            out.append({"last": r["Last"], "first": r["First"], "state": (r["StateDst"] or "")[:2],
                        "district": (r["StateDst"] or "")[2:], "doc_id": r["DocID"], "filed": filed,
                        "url": HOUSE + "ptr-pdfs/%s/%s.pdf" % (r["Year"] or year, r["DocID"])})
    return out


def range_text(low, high):
    if low is None:
        return "n/a"
    if high is None:
        return "over %s" % money(low, 0)
    return "%s to %s" % (money(low, 0), money(high, 0))


# ---------------------------------------------------------------- industries and committees
#
# Each traded company's industry comes from its SIC code on SEC EDGAR (plus a short
# list of well-known names whose SIC code hides what they do). Each committee's
# industries are the ones it writes laws for or oversees. A flag means "worth a
# look", never "proof of anything".

INDUSTRIES = {
    "defense": {"label": "Defense and aerospace",
                "sic": [(3480, 3489), (3720, 3729), (3730, 3732), (3760, 3769), (3795, 3795), (3812, 3812)],
                "tickers": ["LMT", "RTX", "NOC", "GD", "LHX", "BA", "HII", "LDOS", "BAH", "CACI", "SAIC", "KTOS",
                            "AVAV", "PLTR", "TXT", "HWM", "TDG", "HEI"]},
    "finance": {"label": "Banks and finance", "sic": [(6000, 6499), (6700, 6797), (6799, 6799)], "tickers": ["V", "MA", "PYPL", "COIN", "HOOD", "XYZ"]},
    # property companies and REITs: not flagged by the banking committees, which oversee lenders, not landlords
    "realestate": {"label": "Real estate and REITs", "sic": [(6500, 6599), (6798, 6798)], "tickers": []},
    "energy": {"label": "Oil, gas and coal", "sic": [(1200, 1399), (2900, 2999), (4610, 4619), (4920, 4925)], "tickers": []},
    "utilities": {"label": "Utilities and power", "sic": [(4900, 4919), (4926, 4999)],
                  "tickers": ["CEG", "VST", "NRG", "TLN", "OKLO", "SMR", "CCJ"]},
    "mining": {"label": "Mining and metals", "sic": [(1000, 1099), (1400, 1499), (3310, 3339)], "tickers": ["MP"]},
    "healthcare": {"label": "Healthcare and drugs",
                   "sic": [(2830, 2836), (3841, 3851), (5047, 5047), (5122, 5122), (6324, 6324), (8000, 8099)], "tickers": []},
    "tech": {"label": "Tech hardware and chips", "sic": [(3570, 3579), (3660, 3679)],
             "tickers": ["AAPL", "NVDA", "AMD", "AVGO", "TSM", "ASML"]},
    "software": {"label": "Software and internet", "sic": [(7370, 7379)],
                 "tickers": ["GOOGL", "GOOG", "META", "MSFT", "AMZN", "NFLX"]},
    "telecom": {"label": "Telecom and media", "sic": [(4800, 4899)], "tickers": ["T", "VZ", "TMUS", "CMCSA", "CHTR", "DIS"]},
    "transport": {"label": "Transport and cars", "sic": [(3710, 3716), (3740, 3743), (4000, 4799)], "tickers": ["TSLA", "UBER", "RIVN"]},
    "agriculture": {"label": "Farming and food", "sic": [(100, 999), (2000, 2099), (2870, 2879), (3523, 3523), (5150, 5159)],
                    "tickers": ["DE", "ADM", "BG", "CTVA"]},
    "construction": {"label": "Construction and building materials", "sic": [(1500, 1799), (3240, 3299), (8711, 8711)],
                     "tickers": []},
}

COMMITTEE_INDUSTRIES = {
    # House
    "HSAG": (["agriculture"], "farm policy, food programs and farm commodity markets"),
    "HSAS": (["defense"], "the yearly defense law and how the military buys weapons"),
    "HSBA": (["finance"], "banks, insurance, securities markets and housing finance"),
    "HSIF": (["energy", "utilities", "healthcare", "telecom", "tech", "software"],
             "energy, public health and drug approval, telecom, and consumer technology"),
    "HSHM": (["defense", "software"], "homeland security, including cybersecurity"),
    "HSII": (["energy", "mining"], "oil, gas and mining on federal land and waters"),
    "HLIG": (["defense", "software"], "the intelligence agencies and their contractors"),
    "HSJU": (["software", "tech"], "antitrust law, which covers big tech"),
    "HSPW": (["transport", "construction"], "highways, aviation, rail, shipping and infrastructure"),
    "HSSY": (["tech", "software"], "federal science and technology research, including space"),
    "HSWM": (["healthcare"], "taxes and Medicare (taxes touch every industry, so only the health part is flagged)"),
    "HSVR": (["healthcare"], "veterans' healthcare"),
    "HSFA": (["defense"], "foreign policy, including arms sales abroad"),
    "HSZS": (["tech"], "competition with China, including chip export controls"),
    # Senate
    "SSAF": (["agriculture"], "farm policy, food programs and farm commodity markets"),
    "SSAS": (["defense"], "the yearly defense law and how the military buys weapons"),
    "SSBK": (["finance", "construction"], "banks, securities markets and housing"),
    "SSCM": (["telecom", "tech", "software", "transport"], "telecom, the internet, technology and transportation"),
    "SSEG": (["energy", "utilities", "mining"], "energy policy, power and mining"),
    "SSEV": (["utilities", "construction", "transport"], "environmental rules, highways and public works"),
    "SSFI": (["healthcare"], "taxes, Medicare and Medicaid (taxes touch every industry, so only the health part is flagged)"),
    "SSFR": (["defense"], "foreign policy, including arms sales abroad"),
    "SSGA": (["software", "defense"], "homeland security, including cybersecurity"),
    "SSHR": (["healthcare"], "health policy, drugs and medical devices"),
    "SSJU": (["software", "tech"], "antitrust law, which covers big tech"),
    "SLIN": (["defense", "software"], "the intelligence agencies and their contractors"),
    "SPAG": (["healthcare"], "issues affecting older Americans, including Medicare"),
    "SSVA": (["healthcare"], "veterans' healthcare"),
}


def industries_for_sic(sic):
    try:
        n = int(sic)
    except (TypeError, ValueError):
        return []
    return [k for k, v in INDUSTRIES.items() if any(lo <= n <= hi for lo, hi in v["sic"])]


def ticker_industry(ticker):
    """(sic, sic description, [industry keys]) for a US-listed ticker. ('', '', []) when SEC has no record."""
    t = (ticker or "").upper()
    if not t:
        return "", "", []
    extra = [k for k, v in INDUSTRIES.items() if t in v["tickers"]]
    hit = sec_lookup(t)
    if not hit:
        return "", "", extra
    try:
        sub = sec_submissions(hit[0], ttl_hours=24 * 30)
    except InvestError:
        return "", "", extra
    keys = industries_for_sic(sub.get("sic"))
    order = list(INDUSTRIES)
    return sub.get("sic", ""), sub.get("sicDescription", ""), sorted(set(keys + extra), key=order.index)


def committee_industries(committees):
    """Adds 'industries' and 'covers' to each committee row. Returns {industry key: [committee rows]}."""
    out = {}
    for c in committees:
        keys, why = COMMITTEE_INDUSTRIES.get(c["id"], ([], ""))
        c["industries"], c["covers"] = keys, why
        for k in keys:
            out.setdefault(k, []).append(c)
    return out


# ---------------------------------------------------------------- POST requests (OpenFIGI, Senate)

def post(url, body, headers=None, ttl_hours=12.0, key=None, form=None, opener=None, extra_headers=None):
    """POST with the same offline / record / cache rules as fetch(). `form` is url-encoded when given."""
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
    key = key or url_key(url + "#" + hashlib.sha1(body or b"").hexdigest()[:12])
    offline = os.environ.get("INVESTOR_OFFLINE")
    if offline:
        path = os.path.join(offline, key)
        if not os.path.exists(path):
            raise InvestError("offline: no fixture for POST %s (%s)" % (url, key))
        with open(path, "rb") as f:
            return f.read()
    cpath = os.path.join(cache_dir(), key)
    if ttl_hours and os.path.exists(cpath) and time.time() - os.path.getmtime(cpath) < ttl_hours * 3600:
        with open(cpath, "rb") as f:
            out = f.read()
    else:
        hdr = dict({"User-Agent": BROWSER_UA}, **(headers or {}))
        hdr.update(extra_headers or {})
        if form is not None:
            hdr["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=hdr, method="POST")
        try:
            resp = (opener or urllib.request.build_opener()).open(req, timeout=60)
            with resp:
                out = _read_response(resp)
        except urllib.error.HTTPError as e:
            raise InvestError("HTTP %s from %s" % (e.code, url))
        except (urllib.error.URLError, OSError) as e:
            raise InvestError("Network error for %s: %s" % (url, e))
        if ttl_hours:
            os.makedirs(cache_dir(), exist_ok=True)
            _write_bytes_atomic(cpath, out)
    record = os.environ.get("INVESTOR_RECORD")
    if record:
        os.makedirs(record, exist_ok=True)
        with open(os.path.join(record, key), "wb") as f:
            f.write(out)
    return out


# ---------------------------------------------------------------- results file

def result_path(slug):
    return os.path.join(data_dir(), "follow-the-money", "%s.json" % slug)


def save_section(slug, section, payload):
    path = result_path(slug)
    doc = _read_json(path) or {"name": slug}
    payload = dict(payload)
    payload["updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    payload["version"] = VERSION
    doc[section] = payload
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
    return path


def qty(x):
    if x is None:
        return "n/a"
    a = abs(x)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return "%.1f%s" % (x / div, suf)
    return "{:,.0f}".format(x)


ACRONYMS = {"ETF", "AI", "US", "USA", "UK", "ADR", "REIT", "NV", "SA", "AG", "LP", "LLC", "PLC", "II", "III", "IV",
            "SPDR", "MSCI", "IBM", "AMD", "CVS", "HP", "GE", "JD", "PDD", "ASML", "TSMC", "ARK", "AT&T", "S&P", "NYSE"}
SMALL = {"OF", "AND", "THE", "FOR", "IN", "ON", "AT", "TO"}


def nice_name(name):
    """'BANK OF AMERICA CORP' -> 'Bank of America Corp'. Acronyms (ETF, IBM), codes with digits (3M)
    and short vowel-less words (PNC, CSX) stay in capitals."""
    words = []
    for i, w in enumerate((name or "").split()):
        u = w.upper()
        if u.rstrip(".,") in ("LTD", "MFG", "SVC"):
            words.append(w.capitalize())
        elif u in ACRONYMS or any(ch.isdigit() for ch in w) or (len(w) <= 3 and w.isalpha() and not set(u) & set("AEIOUY")):
            words.append(u)
        elif i and u in SMALL:
            words.append(w.lower())
        else:
            words.append("-".join(part.capitalize() for part in w.split("-")))
    return " ".join(words)


def label(p):
    """'Apple Inc (AAPL)' style label for a 13F position."""
    tk = p.get("ticker")
    opt = (" %s options" % p["option"].lower()) if p.get("option") else ""
    return ("%s (%s)%s" % (nice_name(p["name"]), tk, opt)) if tk else ("%s%s" % (nice_name(p["name"]), opt))


# ---------------------------------------------------------------- bar chart (SVG)

def bar_chart(items, title="", sub="", inline=True, width=760, fmt=None, label_w=250, aria=""):
    """Horizontal bars. items: dicts with label, value (can be negative), cls ('s1','s2','s3','s4','bar'), tip.
    Returns SVG text, theme-aware (inline) or the dark standalone version for video."""
    fmt = fmt or (lambda v: money(v))
    n = max(len(items), 1)
    top = 72 if (title and not inline) else 10
    row = 32
    height = top + n * row + 14
    vals = [i["value"] for i in items] or [0]
    lo, hi = min(0, min(vals)), max(0, max(vals))
    span = (hi - lo) or 1
    x0, x1 = label_w, width - 96
    zero = x0 + (0 - lo) / span * (x1 - x0)
    parts = []
    if title and not inline:
        parts.append('<text class="title" x="24" y="36">%s</text>' % esc(title))
        if sub:
            parts.append('<text class="sub" x="24" y="58">%s</text>' % esc(sub))
    parts.append('<line class="base" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (zero, zero, top - 4, top + n * row))
    for i, it in enumerate(items):
        y = top + i * row
        a = zero + min(0, it["value"]) / span * (x1 - x0)
        w = abs(it["value"]) / span * (x1 - x0)
        lab = it["label"] if len(it["label"]) <= 32 else it["label"][:31] + "…"
        parts.append('<text class="lbl" x="%d" y="%d" text-anchor="end">%s</text>' % (x0 - 10, y + 19, esc(lab)))
        parts.append('<rect class="%s"%s x="%.1f" y="%d" width="%.1f" height="22" rx="4"/>'
                     % (it.get("cls", "s1"), tip(it["tip"]) if it.get("tip") else "", a, y + 4, max(w, 2.0)))
        tx = (a + w + 6) if it["value"] >= 0 else (zero + 6)  # a sale's figure sits right of the zero line
        parts.append('<text class="axis" x="%.1f" y="%d">%s</text>' % (tx, y + 19, esc(fmt(it["value"]))))
    return svg_wrap(width, height, "\n".join(parts), inline=inline, label=title or aria)


def write_chart(name, svg):
    return write_text(os.path.join(data_dir(), "charts", "%s.svg" % name), svg)


# ---------------------------------------------------------------- formatting

def money(x, decimals=1):
    if x is None:
        return "n/a"
    sign = "-" if x < 0 else ""
    a = abs(x)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= div:
            return "%s$%.*f%s" % (sign, decimals, a / div, suf)
    if a >= 1000:
        return "%s$%s" % (sign, "{:,.0f}".format(a))
    if decimals == 0 and a == int(a):
        return "%s$%d" % (sign, a)
    return "%s$%.2f" % (sign, a)


def pct(x, decimals=1, signed=False):
    if x is None:
        return "n/a"
    return ("%+.*f%%" if signed else "%.*f%%") % (decimals, x * 100)


def table(rows, headers=None, align=None):
    """Plain-text table. rows: list of lists of strings."""
    allrows = ([headers] if headers else []) + rows
    widths = [max(len(str(r[i])) for r in allrows) for i in range(len(allrows[0]))]
    align = align or ["<"] + [">"] * (len(widths) - 1)
    out = []
    for j, r in enumerate(allrows):
        out.append("  ".join(("{:%s%d}" % (align[i], widths[i])).format(str(c)) for i, c in enumerate(r)).rstrip())
        if headers and j == 0:
            out.append("  ".join("-" * w for w in widths))
    return "\n".join(out)


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


# ---------------------------------------------------------------- charts (SVG)
#
# Charts are drawn once, with class names instead of colours. A standalone .svg
# (for video) carries the dark style below; a chart inside an HTML report takes
# its colours from the page's light/dark tokens (REPORT_CSS). Text never wears a
# series colour: labels use ink tokens, a coloured key mark sits beside them.

SVG_STYLE = """<style>
  .bg{fill:#141413} .grid{stroke:#2c2c2a;stroke-width:1} .base{stroke:#4a4a46;stroke-width:1}
  .title{fill:#f0efec;font:600 22px system-ui,Segoe UI,Arial} .sub{fill:#c3c2b7;font:14px system-ui,Segoe UI,Arial}
  .axis{fill:#a3a29b;font:12px system-ui,Segoe UI,Arial} .lbl{fill:#f0efec;font:600 13px system-ui,Segoe UI,Arial}
  .note{fill:#a3a29b;font:11.5px system-ui,Segoe UI,Arial} .big{fill:#f0efec;font:700 26px system-ui,Segoe UI,Arial}
  .bar{fill:#4a4a46} .s1{fill:#3987e5} .s2{fill:#d95926} .s3{fill:#199e70} .s4{fill:#c98500} .mut{fill:#898781}
  .s1l{stroke:#3987e5;stroke-width:2.5;fill:none;stroke-linejoin:round;stroke-linecap:round}
  .s2l{stroke:#d95926;stroke-width:2.5;fill:none} .s4l{stroke:#c98500;stroke-width:2;fill:none;stroke-dasharray:8 6}
  .mutl{stroke:#898781;stroke-width:2;fill:none} .inkl{stroke:#f0efec;stroke-width:2;fill:none;stroke-linejoin:round}
  .refl{stroke:#898781;stroke-width:1.5;fill:none;stroke-dasharray:6 5}
  .wash1{fill:#3987e5;fill-opacity:.16} .wash2{fill:#3987e5;fill-opacity:.32}
  .zone{fill:#199e70} .ceil{fill:#e66767;fill-opacity:.24} .ring{stroke:#141413;stroke-width:2}
  .spag{stroke:#3987e5;stroke-opacity:.2;stroke-width:1;fill:none} .typl{stroke:#f0efec;stroke-width:3;fill:none}
  .todayl{stroke:#6a6a64;stroke-width:1;stroke-dasharray:3 4} .hit{fill:none}
  .box{fill:#3987e5} .boxl{stroke:#5a5a55;stroke-width:1;fill:none} .chokel{stroke:#c98500;stroke-width:4;fill:none}
  .good{fill:#0ca30c} .warn{fill:#fab219} .crit{fill:#d03b3b} .na{fill:#5a5a55} .badge{fill:#141413;font:700 14px system-ui,Segoe UI,Arial}
</style>"""


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def svg_wrap(width, height, body, inline=False, label=""):
    """A standalone dark SVG (inline=False) or a theme-aware chart for an HTML report."""
    if inline:
        return ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="%s" preserveAspectRatio="xMidYMid meet">\n'
                '%s\n</svg>' % (width, height, esc(label), body))
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">\n%s\n'
            '<rect class="bg" width="100%%" height="100%%"/>\n%s\n</svg>\n' % (width, height, width, height, SVG_STYLE, body))


def tip(text):
    """Attributes that give an SVG mark a hover / focus tooltip in the HTML report."""
    return ' data-tip="%s" tabindex="0"' % esc(text).replace("\n", "&#10;")


# ---------------------------------------------------------------- HTML reports
#
# Every skill writes investor/reports/<name>.html: one self-contained page (no
# scripts or files from elsewhere except two Google fonts, with system fallbacks).
# It is written as a page fragment that the Artifact publisher wraps; it also
# opens directly in any browser.

PAGE_CSS = """
/* Layout: one calm reading column. Header, a hero band with the one number that matters,
   then two or three sections, each led by a chart. Detail lives in hover tips and a folded table. */
:root {
  --bg: #f4f6f9; --surface: #ffffff; --surface-2: #eef2f7; --ink: #0e1726; --ink-2: #485468; --muted: #78849a;
  --line: #e2e7ef; --accent: #2457c5; --accent-soft: rgba(36,87,197,.09);
  --buy: #0f9d66; --buy-soft: rgba(15,157,102,.12); --sell: #d9433a; --sell-soft: rgba(217,67,58,.11);
  --flag: #e0661f; --flag-soft: rgba(224,102,31,.12); --other: #c5ccd8;
  --c1: #2a78d6; --c2: #eb6834; --c3: #1baf7a; --c4: #eda100; --c5: #e87ba4; --c6: #008300; --c7: #6250d6; --c8: #e34948;
  --shadow: 0 1px 2px rgba(14,23,38,.04), 0 8px 24px rgba(14,23,38,.06);
  --f-display: "Sora", "Segoe UI", system-ui, sans-serif;
  --f-body: "Inter", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  --f-data: "JetBrains Mono", ui-monospace, "Cascadia Mono", Consolas, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #0b0f16; --surface: #131a25; --surface-2: #1a2331; --ink: #eef2f8; --ink-2: #b6bfce; --muted: #8592a6;
  --line: #243044; --accent: #6b9bf2; --accent-soft: rgba(107,155,242,.14);
  --buy: #22c085; --buy-soft: rgba(34,192,133,.15); --sell: #f0675d; --sell-soft: rgba(240,103,93,.15);
  --flag: #f08a4b; --flag-soft: rgba(240,138,75,.16); --other: #3a4558;
  --c1: #3987e5; --c2: #d95926; --c3: #199e70; --c4: #c98500; --c5: #d55181; --c6: #0ca30c; --c7: #9085e9; --c8: #e66767;
  --shadow: 0 1px 2px rgba(0,0,0,.3), 0 8px 24px rgba(0,0,0,.25); color-scheme: dark; } }
:root[data-theme="dark"] {
  --bg: #0b0f16; --surface: #131a25; --surface-2: #1a2331; --ink: #eef2f8; --ink-2: #b6bfce; --muted: #8592a6;
  --line: #243044; --accent: #6b9bf2; --accent-soft: rgba(107,155,242,.14);
  --buy: #22c085; --buy-soft: rgba(34,192,133,.15); --sell: #f0675d; --sell-soft: rgba(240,103,93,.15);
  --flag: #f08a4b; --flag-soft: rgba(240,138,75,.16); --other: #3a4558;
  --c1: #3987e5; --c2: #d95926; --c3: #199e70; --c4: #c98500; --c5: #d55181; --c6: #0ca30c; --c7: #9085e9; --c8: #e66767;
  --shadow: 0 1px 2px rgba(0,0,0,.3), 0 8px 24px rgba(0,0,0,.25); color-scheme: dark; }
* { box-sizing: border-box; }
body { background: var(--bg); color: var(--ink); font: 15px/1.55 var(--f-body); margin: 0; -webkit-font-smoothing: antialiased; }
.wrap { max-width: 1040px; margin: 0 auto; padding-block: 32px 56px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: grid; gap: 40px; }
.top { display: grid; gap: 12px; }
.brand { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; font: 600 12px/1 var(--f-data);
  letter-spacing: .1em; text-transform: uppercase; color: var(--muted); }
.brand .bot { color: var(--accent); background: var(--accent-soft); padding: 6px 9px; border-radius: 999px; }
h1 { font: 700 clamp(30px, 5vw, 46px)/1.05 var(--f-display); margin: 0; letter-spacing: -.02em; text-wrap: balance; }
.sub { font-size: clamp(16px, 2vw, 19px); color: var(--ink-2); margin: 0; max-width: 60ch; text-wrap: pretty; }
.fine-banner { font-size: 12.5px; color: var(--muted); margin: 0; }
h2 { font: 650 22px/1.2 var(--f-display); margin: 0; letter-spacing: -.01em; text-wrap: balance; }
section { display: grid; gap: 16px; min-width: 0; }
section > * { min-width: 0; }
.sec-head { display: grid; gap: 4px; }
.sec-head .kicker { font: 600 11.5px var(--f-data); letter-spacing: .1em; text-transform: uppercase; color: var(--accent); }
.sec-head p { margin: 0; color: var(--ink-2); max-width: 66ch; }
.panel { background: var(--surface); border: 1px solid var(--line); border-radius: 18px; box-shadow: var(--shadow);
  padding: clamp(16px, 3vw, 26px); min-width: 0; }
/* hero */
.hero { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); gap: clamp(16px, 4vw, 40px); align-items: center; }
.hero .eyebrow { font: 600 12px var(--f-data); letter-spacing: .1em; text-transform: uppercase; color: var(--muted); }
.hero .big { font: 700 clamp(40px, 7vw, 68px)/1 var(--f-display); letter-spacing: -.03em; margin: 8px 0 10px; }
.hero .big small { font-size: .42em; font-weight: 600; color: var(--ink-2); letter-spacing: -.01em; }
.hero .what { color: var(--ink-2); font-size: 16px; max-width: 46ch; margin: 0; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; margin-top: 18px; }
.stat { background: var(--surface-2); border-radius: 12px; padding: 12px 14px; display: grid; gap: 2px; min-width: 0; }
.stat .k { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.stat .v { font: 650 19px/1.2 var(--f-display); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.stat .v.buy { color: var(--buy); } .stat .v.sell { color: var(--sell); } .stat .v.flag { color: var(--flag); }
/* donut */
.donut-wrap { display: grid; grid-template-columns: minmax(150px, 220px) minmax(0, 1fr); gap: 20px; align-items: center; }
.donut { width: 100%; max-width: 220px; height: auto; display: block; margin: 0 auto; }
.donut .c-big { font: 700 25px var(--f-display); fill: var(--ink); }
.donut .c-small { font: 500 11.5px var(--f-body); fill: var(--muted); }
.donut circle[data-tip] { cursor: default; transition: opacity .15s; }
.donut:hover circle[data-tip]:not(:hover) { opacity: .55; }
.legend { list-style: none; margin: 0; padding: 0; display: grid; gap: 7px; font-size: 14px; }
.legend li { display: grid; grid-template-columns: 12px minmax(0, 1fr) auto; gap: 10px; align-items: center; }
.legend i { width: 12px; height: 12px; border-radius: 4px; display: block; }
.legend span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.legend b { font-weight: 600; font-variant-numeric: tabular-nums; }
/* ranked rows */
.rows { display: grid; gap: 2px; }
.row { display: grid; grid-template-columns: 26px 64px minmax(0, 1.3fr) minmax(90px, 1.4fr) 112px; gap: 12px; align-items: center;
  padding: 10px 6px; border-radius: 10px; }
.row:hover { background: var(--surface-2); }
.row .rk { font: 600 12px var(--f-data); color: var(--muted); text-align: right; }
.row .nm { display: grid; min-width: 0; }
.row .nm b { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row .nm small { color: var(--muted); font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row .val { font: 600 14px var(--f-body); font-variant-numeric: tabular-nums; text-align: right; }
.row .val small { display: block; font-weight: 400; color: var(--muted); font-size: 12px; }
.track { height: 10px; background: var(--surface-2); border-radius: 999px; overflow: hidden; }
.track > i { display: block; height: 100%; border-radius: 999px; background: var(--accent); min-width: 3px; }
.track.range { position: relative; }
.track.range > i { position: absolute; top: 0; }
.tk { font: 600 12.5px var(--f-data); background: var(--ink); color: var(--bg); border-radius: 7px; padding: 5px 0;
  text-align: center; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tk.none { background: var(--other); color: var(--ink-2); font-weight: 500; }
.tag { display: inline-block; font: 650 10.5px/1 var(--f-body); letter-spacing: .06em; text-transform: uppercase;
  padding: 4px 7px; border-radius: 999px; white-space: nowrap; vertical-align: 1px; margin-left: 6px; }
.tag.buy, .tag.new, .tag.added { background: var(--buy-soft); color: var(--buy); }
.tag.sell, .tag.sold, .tag.trimmed { background: var(--sell-soft); color: var(--sell); }
.tag.flag { background: var(--flag-soft); color: var(--flag); }
.tag.muted { background: var(--surface-2); color: var(--muted); }
/* moves (change) tiles */
.moves { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.move { border-radius: 14px; padding: 14px 16px; display: grid; gap: 4px; min-width: 0; }
.move .k { font: 600 12px var(--f-data); letter-spacing: .08em; text-transform: uppercase; }
.move .v { font: 700 30px/1.05 var(--f-display); }
.move .s { font-size: 12.5px; color: var(--ink-2); overflow-wrap: anywhere; }
.move.buy { background: var(--buy-soft); } .move.buy .k, .move.buy .v { color: var(--buy); }
.move.sell { background: var(--sell-soft); } .move.sell .k, .move.sell .v { color: var(--sell); }
/* charts */
.chart { width: 100%; height: auto; display: block; overflow: visible; }
.chart .lbl { fill: var(--ink); font: 600 13px var(--f-body); }
.chart .lbl2 { fill: var(--muted); font: 12px var(--f-body); }
.chart .num { fill: var(--ink-2); font: 600 12.5px var(--f-body); font-variant-numeric: tabular-nums; }
.chart .zero { stroke: var(--line); stroke-width: 1.5; }
.chart .b-buy { fill: var(--buy); } .chart .b-sell { fill: var(--sell); } .chart .b-acc { fill: var(--accent); }
.chart .b-flag { fill: var(--flag); } .chart .b-mute { fill: var(--other); }
.chart [data-tip] { transition: opacity .15s; } .chart [data-tip]:hover { opacity: .8; }
.chart .head { fill: var(--muted); font: 600 11px var(--f-data); letter-spacing: .08em; }
/* people and committees */
.people { display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 12px; }
.person { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; padding: 14px; display: grid;
  grid-template-columns: 42px minmax(0, 1fr); gap: 4px 12px; align-content: start; }
.avatar { width: 42px; height: 42px; border-radius: 50%; display: grid; place-items: center; font: 700 14px var(--f-display);
  color: #fff; grid-row: span 2; }
.person b { font-weight: 650; line-height: 1.25; }
.person .firm { font-size: 12.5px; color: var(--muted); line-height: 1.3; }
.person p { grid-column: 1 / -1; margin: 6px 0 0; font-size: 13.5px; color: var(--ink-2); line-height: 1.45; }
.person .size { grid-column: 1 / -1; font: 600 12px var(--f-data); color: var(--ink-2); margin-top: 4px; }
.person.out { opacity: .55; }
.dots { display: flex; gap: 4px; flex-wrap: wrap; }
.dots i { width: 12px; height: 12px; border-radius: 50%; background: var(--surface-2); }
.dots i.on { background: var(--buy); } .dots i.off { background: var(--sell); } .dots i.own { background: var(--accent); }
.cmtes { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; }
.cmte { border: 1px solid var(--line); border-radius: 14px; padding: 14px 16px; display: grid; gap: 8px; background: var(--surface); }
.cmte.hit { border-color: var(--flag); box-shadow: inset 0 0 0 1px var(--flag); }
.cmte .top-row { display: flex; justify-content: space-between; gap: 10px; align-items: start; }
.cmte b { font-weight: 650; line-height: 1.3; }
.cmte p { margin: 0; font-size: 13.5px; color: var(--ink-2); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font-size: 12px; padding: 4px 9px; border-radius: 999px; background: var(--surface-2); color: var(--ink-2); }
.two { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }
.note { display: block; background: var(--accent-soft); border-radius: 12px;
  padding: 12px 14px; font-size: 14px; color: var(--ink-2); }
.note b { color: var(--ink); }
.good-to-know { margin: 0; padding-left: 18px; display: grid; gap: 6px; color: var(--ink-2); font-size: 14px; }
details.more { border-top: 1px solid var(--line); padding-top: 12px; }
details.more summary { cursor: pointer; font-weight: 600; color: var(--accent); }
details.more[open] summary { margin-bottom: 12px; }
.tbl { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 13.5px; }
th, td { padding: 8px 10px; text-align: right; border-bottom: 1px solid var(--line); white-space: nowrap; }
th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) { text-align: left; }
th { font: 600 11.5px var(--f-body); color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
td { font-variant-numeric: tabular-nums; }
footer.fine { font-size: 12.5px; color: var(--muted); border-top: 1px solid var(--line); padding-top: 16px; display: grid; gap: 10px; }
footer.fine ul { margin: 0; padding-left: 18px; display: grid; gap: 4px; }
a { color: var(--accent); text-underline-offset: 2px; overflow-wrap: anywhere; }
a:focus-visible, [tabindex]:focus-visible, summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.tip { position: fixed; z-index: 20; pointer-events: none; background: var(--ink); color: var(--bg);
  font: 13px/1.45 var(--f-body); padding: 8px 11px; border-radius: 9px; white-space: pre-line; max-width: 290px;
  box-shadow: 0 6px 20px rgba(0,0,0,.2); }
@media (max-width: 760px) {
  .hero, .two { grid-template-columns: 1fr; }
  .moves { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .row { grid-template-columns: 56px minmax(0, 1fr) 84px; }
  .row .rk { display: none; } .row .track { grid-column: 2 / -1; grid-row: 2; }
}
@media (max-width: 480px) { .donut-wrap { grid-template-columns: 1fr; } }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
"""

PAGE_JS = """
(function () {
  var t = document.createElement('div'); t.className = 'tip'; t.hidden = true; document.body.appendChild(t);
  function show(el, x, y) { t.textContent = el.getAttribute('data-tip'); t.hidden = false; place(x, y); }
  function place(x, y) { var w = t.offsetWidth, h = t.offsetHeight;
    t.style.left = Math.max(8, Math.min(x + 14, innerWidth - w - 8)) + 'px';
    t.style.top = Math.max(8, Math.min(y + 14, innerHeight - h - 8)) + 'px'; }
  document.addEventListener('pointerover', function (e) { var el = e.target.closest && e.target.closest('[data-tip]');
    if (el) show(el, e.clientX, e.clientY); else t.hidden = true; });
  document.addEventListener('pointermove', function (e) { if (!t.hidden) place(e.clientX, e.clientY); });
  document.addEventListener('focusin', function (e) { var el = e.target.closest && e.target.closest('[data-tip]');
    if (el) { var r = el.getBoundingClientRect(); show(el, r.right, r.top); } });
  document.addEventListener('focusout', function () { t.hidden = true; });
})();
"""

SERIES = ["--c1", "--c2", "--c3", "--c4", "--c5", "--c6", "--c7", "--c8"]


class Raw(str):
    """A string that is already HTML."""


def _h(x):
    return x if isinstance(x, Raw) else esc(x)


def page(bot, title, heading, sub, body, description="", sources=()):
    """A whole report page: header, body sections, then sources and the full disclaimer."""
    src = "".join("<li>%s</li>" % (('<a href="%s" target="_blank" rel="noopener">%s</a>' % (esc(u), esc(l))) if u else esc(l))
                  for l, u in dict.fromkeys(sources))
    return ('<meta charset="utf-8">\n<title>%s</title>\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
            '<meta name="claude:viewport-fit-sides" content="cover">\n'
            '<meta name="description" content="%s">\n'
            '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700'
            '&family=JetBrains+Mono:wght@500;600&family=Sora:wght@600;650;700&display=swap">\n'
            '<style>%s</style>\n<div class="wrap">\n'
            '<header class="top"><div class="brand"><span class="bot">%s</span><span>Follow the Money</span></div>'
            '<h1>%s</h1><p class="sub">%s</p>'
            '<p class="fine-banner">For education only, not financial advice. Based on public filings, which can be late or wrong.</p>'
            '</header>\n%s\n<footer class="fine">%s<span><b>Disclaimer:</b> %s</span>'
            '<span>Made with Follow the Money on %s.</span></footer>\n</div>\n<script>%s</script>\n'
            % (esc(title), esc(description), PAGE_CSS, esc(bot), esc(heading), _h(sub), body,
               ('<details class="more"><summary>Sources</summary><ul>%s</ul></details>' % src) if src else "",
               esc(REPORT_DISCLAIMER), today().strftime("%d %b %Y"), PAGE_JS))


def section(kicker, title, lede, *parts):
    return ('<section><div class="sec-head"><span class="kicker">%s</span><h2>%s</h2>%s</div>%s</section>'
            % (esc(kicker), esc(title), ("<p>%s</p>" % _h(lede)) if lede else "", "".join(parts)))


def panel(*parts):
    return '<div class="panel">%s</div>' % "".join(parts)


def hero(eyebrow, big, what, stats=(), side=""):
    """The opening band: one big number, one sentence, a few small stats, and a chart on the right."""
    st = "".join('<div class="stat"><span class="k">%s</span><span class="v %s">%s</span></div>'
                 % (esc(s[0]), s[2] if len(s) > 2 else "", esc(s[1])) for s in stats)
    return ('<div class="panel hero"><div><div class="eyebrow">%s</div><div class="big">%s</div><p class="what">%s</p>%s</div>'
            '<div>%s</div></div>' % (esc(eyebrow), _h(big), _h(what), ('<div class="stats">%s</div>' % st) if st else "", side))


def tk(ticker):
    return '<span class="tk%s">%s</span>' % ("" if ticker else " none", esc(ticker or "n/a"))


def tag(kind, text):
    return Raw('<span class="tag %s">%s</span>' % (esc(kind), esc(text)))


def donut(items, center_big, center_small, size=220):
    """items: (label, value, css var or None for 'other', tip). A ring with a 2px gap between slices."""
    total = sum(v for _, v, _, _ in items) or 1.0
    r, sw, c = 80.0, 30.0, 110.0
    circ = 2 * math.pi * r
    gap = 2.0 if len([i for i in items if i[1] > 0]) > 1 else 0.0
    off, parts = 0.0, []
    for label, v, var, tipt in items:
        if v <= 0:
            continue
        seg = v / total * circ
        parts.append('<circle cx="%s" cy="%s" r="%s" fill="none" stroke="var(%s)" stroke-width="%s" '
                     'stroke-dasharray="%.2f %.2f" stroke-dashoffset="%.2f" transform="rotate(-90 %s %s)"%s/>'
                     % (c, c, r, var or "--other", sw, max(seg - gap, 0.6), circ, -off, c, c, tip(tipt)))
        off += seg
    return ('<svg class="donut" viewBox="0 0 %d %d" role="img" aria-label="%s">'
            '<circle cx="%s" cy="%s" r="%s" fill="none" stroke="var(--surface-2)" stroke-width="%s"/>%s'
            '<text class="c-big" x="%s" y="%s" text-anchor="middle">%s</text>'
            '<text class="c-small" x="%s" y="%s" text-anchor="middle">%s</text></svg>'
            % (size, size, esc(center_small), c, c, r, sw, "".join(parts), c, c + 4, esc(center_big), c, c + 24, esc(center_small)))


def legend(items, fmt):
    """items: (label, value, css var or None). fmt(value) gives the right-hand number."""
    return '<ul class="legend">%s</ul>' % "".join(
        '<li><i style="background:var(%s)"></i><span>%s</span><b>%s</b></li>' % (var or "--other", esc(l), esc(fmt(v)))
        for l, v, var, *_ in items)


def donut_block(items, center_big, center_small, fmt):
    return '<div class="donut-wrap">%s%s</div>' % (donut(items, center_big, center_small), legend(items, fmt))


def top_slices(rows, n=7, label_other="Everything else"):
    """rows: (label, value, tip). The n biggest get a series colour, the rest fold into one grey slice."""
    rows = sorted(rows, key=lambda r: -r[1])
    out = [(l, v, SERIES[i], t) for i, (l, v, t) in enumerate(rows[:n])]
    rest = sum(r[1] for r in rows[n:])
    if rest > 0:
        out.append((label_other, rest, None, "%s\n%d more" % (label_other, len(rows) - n)))
    return out


def rank_rows(rows):
    """rows: dicts with rank, ticker, name, small, frac (0-1 bar length), val, val_small, tip, bar ('acc','buy','sell','flag'),
    lo/hi (fractions, for a range bar instead)."""
    out = []
    for r in rows:
        color = {"buy": "var(--buy)", "sell": "var(--sell)", "flag": "var(--flag)"}.get(r.get("bar"), "var(--accent)")
        if r.get("lo") is not None:
            bar = '<div class="track range"><i style="left:%.1f%%;width:%.1f%%;background:%s"></i></div>' % (
                r["lo"] * 100, max((r["hi"] - r["lo"]) * 100, 1.5), color)
        else:
            bar = '<div class="track"><i style="width:%.1f%%;background:%s"></i></div>' % (max(0.0, min(1.0, r.get("frac", 0))) * 100, color)
        out.append('<div class="row"%s><span class="rk">%s</span>%s<span class="nm"><b>%s%s</b>%s</span>%s'
                   '<span class="val">%s%s</span></div>' % (
                       tip(r["tip"]) if r.get("tip") else "", esc(r.get("rank", "")), tk(r.get("ticker")), esc(r["name"]),
                       r.get("tag", ""), ('<small>%s</small>' % esc(r["small"])) if r.get("small") else "", bar,
                       esc(r.get("val", "")), ('<small>%s</small>' % esc(r["val_small"])) if r.get("val_small") else ""))
    return '<div class="rows">%s</div>' % "".join(out)


def moves(tiles):
    """tiles: (kind 'buy'/'sell', label, big, small)."""
    return '<div class="moves">%s</div>' % "".join(
        '<div class="move %s"><span class="k">%s</span><span class="v">%s</span><span class="s">%s</span></div>'
        % (k, esc(l), esc(b), esc(s)) for k, l, b, s in tiles)


def diverging(items, fmt, width=640, label_w=150):
    """Bought (right, green) against sold (left, red). items: (label, sublabel, value, tip)."""
    if not items:
        return ""
    row, top = 34, 26
    h = top + len(items) * row + 6
    m = max(abs(v) for _, _, v, _ in items) or 1.0
    x0, x1 = label_w + 10, width - 10
    mid = (x0 + x1) / 2.0
    half = (x1 - x0) / 2.0 - 70
    parts = ['<text class="head" x="%.1f" y="12" text-anchor="end">SOLD</text>' % (mid - 8),
             '<text class="head" x="%.1f" y="12">BOUGHT</text>' % (mid + 8),
             '<line class="zero" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (mid, mid, top - 6, h - 2)]
    for i, (lab, sub, v, tipt) in enumerate(items):
        y = top + i * row
        w = max(abs(v) / m * half, 2.0)
        x = mid if v >= 0 else mid - w
        parts.append('<text class="lbl" x="%d" y="%d" text-anchor="end">%s</text>' % (label_w, y + 14, esc(lab)))
        if sub:
            parts.append('<text class="lbl2" x="%d" y="%d" text-anchor="end">%s</text>' % (label_w, y + 28, esc(sub[:28])))
        parts.append('<rect class="%s" x="%.1f" y="%d" width="%.1f" height="20" rx="5"%s/>'
                     % ("b-buy" if v >= 0 else "b-sell", x, y + 3, w, tip(tipt)))
        tx, anchor = ((x + w + 7), "start") if v >= 0 else ((x - 7), "end")
        parts.append('<text class="num" x="%.1f" y="%d" text-anchor="%s">%s</text>' % (tx, y + 17, anchor, esc(fmt(v))))
    return '<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Bought and sold">%s</svg>' % (width, h, "".join(parts))


def hbars(items, fmt, width=640, label_w=180):
    """Plain horizontal bars. items: (label, value, cls 'b-acc'/'b-flag'/'b-mute', tip)."""
    if not items:
        return ""
    row = 32
    h = len(items) * row + 4
    m = max(v for _, v, _, _ in items) or 1.0
    x0, x1 = label_w + 12, width - 60
    parts = []
    for i, (lab, v, cls, tipt) in enumerate(items):
        y = i * row
        w = max(v / m * (x1 - x0), 2.0)
        parts.append('<text class="lbl" x="%d" y="%d" text-anchor="end">%s</text>' % (label_w, y + 19, esc(lab[:30])))
        parts.append('<rect class="%s" x="%d" y="%d" width="%.1f" height="20" rx="5"%s/>' % (cls, x0, y + 5, w, tip(tipt)))
        parts.append('<text class="num" x="%.1f" y="%d">%s</text>' % (x0 + w + 7, y + 19, esc(fmt(v))))
    return '<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Bars">%s</svg>' % (width, h, "".join(parts))


def stat_row(stats):
    return '<div class="stats">%s</div>' % "".join(
        '<div class="stat"><span class="k">%s</span><span class="v %s">%s</span></div>' % (esc(s[0]), s[2] if len(s) > 2 else "", esc(s[1]))
        for s in stats)


def note(html_text):
    return '<div class="note">%s</div>' % html_text


def good_to_know(items):
    return '<ul class="good-to-know">%s</ul>' % "".join("<li>%s</li>" % esc(i) for i in items)


def table_details(summary, headers, rows):
    head = "".join("<th>%s</th>" % esc(h) for h in headers)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % _h(c) for c in r) for r in rows)
    return ('<details class="more"><summary>%s</summary><div class="tbl"><table><thead><tr>%s</tr></thead>'
            '<tbody>%s</tbody></table></div></details>' % (esc(summary), head, body))


def initials(name):
    w = [x for x in re.split(r"[\s\-]+", name) if x and x[0].isalpha()]
    return ((w[0][0] + w[-1][0]) if len(w) > 1 else (w[0][:2] if w else "?")).upper()


def write_report(name, html_text):
    """Saves investor/reports/<name>.html and returns the path."""
    return write_text(os.path.join(data_dir(), "reports", "%s.html" % name), html_text)



# ---------------------------------------------------------------- setup commands
#
#   python copykit.py save-contact "Your Name" you@mail.com   save the SEC contact once
#   python copykit.py agree-senate-terms                      the user agreed to the Senate site's terms
#   python copykit.py check                                   is everything ready?

def check():
    """A plain checklist of what the skills need. Returns (all_ok, lines)."""
    lines, ok = [], True

    def row(good, text, fix=None):
        lines.append("%s  %s" % ("OK " if good else "FIX", text))
        if not good and fix:
            lines.append("     " + fix)
        return good

    v = sys.version_info
    ok &= row(v >= (3, 8), "Python %d.%d.%d" % (v[0], v[1], v[2]),
              "Python 3.8 or newer is needed. Install the latest from python.org (Windows: tick 'Add python.exe to PATH').")
    cfg = load_config()
    ua = os.environ.get("SEC_USER_AGENT") or cfg.get("sec_user_agent", "")
    has_contact = bool(ua and "@" in ua and "example.com" not in ua)
    ok &= row(has_contact, "SEC contact %s" % ("saved (%s)" % ua.split()[-1] if has_contact else "not saved yet"),
              'Run: python copykit.py save-contact "Your Name" you@mail.com')
    if has_contact:
        try:
            fetch("https://data.sec.gov/submissions/CIK0001067983.json", "sec", ttl_hours=0)
            row(True, "SEC EDGAR reachable (13F filings)")
        except InvestError as e:
            ok &= row(False, "SEC EDGAR not reachable: %s" % e, "Check the internet connection, or a firewall or VPN blocking sec.gov.")
    try:
        legislators()
        row(True, "Congress member and committee list reachable")
    except InvestError as e:
        ok &= row(False, "Congress list not reachable: %s" % e, "Check the internet connection (unitedstates.github.io).")
    try:
        fetch(HOUSE + "financial-pdfs/%dFD.zip" % today().year, ttl_hours=6)
        row(True, "House trade reports reachable")
    except InvestError as e:
        ok &= row(False, "House Clerk not reachable: %s" % e, "Check the internet connection (disclosures-clerk.house.gov).")
    try:
        import pypdf  # noqa: F401
        row(True, "PDF reader (pypdf) installed, for House trade reports")
    except ImportError:
        ok &= row(False, "PDF reader (pypdf) not installed", "Run: python -m pip install pypdf  (needed to read House trade reports)")
    row(True, "Senate site terms %s" % ("agreed" if cfg.get("senate_terms_ok") else
                                       "not agreed yet (only needed for senators; Claude will ask first)"))
    try:
        os.makedirs(data_dir(), exist_ok=True)
        row(True, "Results will be saved in %s" % os.path.abspath(data_dir()))
    except OSError as e:
        ok &= row(False, "Cannot create %s: %s" % (data_dir(), e), "Run Claude from a folder you can write to.")
    return ok, lines


def _main(argv):
    setup_console()
    if len(argv) == 3 and argv[0] == "save-contact":
        try:
            print("Saved the SEC contact in %s. It is used in every folder." % save_contact(argv[1], argv[2]))
            return 0
        except InvestError as e:
            print(str(e), file=sys.stderr)
            return 2
    if argv[:1] == ["agree-senate-terms"]:
        print("Saved: you agreed to the Senate disclosure site's terms (%s)." % save_setting("senate_terms_ok", True))
        return 0
    if argv[:1] == ["check"]:
        good, lines = check()
        print("\n".join(lines))
        print("\nReady." if good else "\nFix the lines marked FIX, then run check again.")
        return 0 if good else 1
    print('usage: python copykit.py save-contact "Your Name" you@mail.com | agree-senate-terms | check', file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
