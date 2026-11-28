#!/usr/bin/env python3
"""The Matchmaker: which famous investor invests most like you?

Compares your stocks with the latest 13F filings of famous investors and with Nancy Pelosi's
yearly report, and ranks them by overlap: the share of your money and theirs that sits in the
same stocks (100% = identical portfolios).

  python matchmaker.py "AAPL 30%, MSFT 20%, NVDA 20%, TSLA 15%, KO 15%"
  python matchmaker.py "AAPL 5000, NVDA 2500, COST 1000"    # dollar amounts work too
  python matchmaker.py "AAPL MSFT NVDA GOOGL AMZN"          # no amounts: equal weights
  python matchmaker.py --example                            # a clearly labelled example portfolio
"""

import argparse
import concurrent.futures
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import copykit as ck  # noqa: E402

LEGENDS = list(ck.CROWD) + ["ark", "gates"]
POLITICIANS = ["Nancy Pelosi"]
EXAMPLE = "AAPL 25%, MSFT 20%, NVDA 20%, AMZN 15%, TSLA 10%, KO 10%"
SAME = {"GOOG": "GOOGL", "BRK-A": "BRK-B", "BRK.B": "BRK-B", "BRK.A": "BRK-B", "FOX": "FOXA", "NWS": "NWSA"}


def norm(t):
    t = t.strip().upper().replace(".", "-")
    return SAME.get(t, t)


def parse_holdings(text):
    """'AAPL 30%, MSFT 2000, NVDA' -> {ticker: weight} summing to 1. Missing amounts get an equal share."""
    items = []
    for part in re.split(r"[,;\n]+|\s{2,}", text.strip()):
        for m in re.finditer(r"([A-Za-z][A-Za-z.\-]{0,6})\s*[:=]?\s*\$?\s*([\d,.]+\s*[kKmM]?)?\s*%?", part):
            tk, amt = m.group(1), (m.group(2) or "").replace(",", "").strip()
            if not tk:
                continue
            val = None
            if amt:
                mult = {"k": 1e3, "m": 1e6}.get(amt[-1].lower(), 1)
                try:
                    val = float(amt.rstrip("kKmM")) * mult
                except ValueError:
                    val = None
            items.append((norm(tk), val))
    if not items:
        raise ck.InvestError("Give some stock tickers, e.g. \"AAPL 30%, MSFT 20%, NVDA\".")
    known = [v for _, v in items if v]
    fill = (sum(known) / len(known)) if known else 1.0
    w = {}
    for tk, v in items:
        w[tk] = w.get(tk, 0) + (v or fill)
    tot = sum(w.values())
    return {k: v / tot for k, v in w.items()}


def legend_book(slug):
    """{ticker: weight} for a preset investor's latest 13F (shares only, top 60 holdings named)."""
    m = ck.find_manager(slug)
    pf = ck.portfolio(m["cik"])
    pos = [p for p in pf["positions"] if not p["option"]]
    ck.map_tickers(pos[:60])
    book = {}
    for p in pos:
        if p.get("ticker"):
            book[norm(p["ticker"])] = book.get(norm(p["ticker"]), 0) + p["value"]
    tot = sum(book.values()) or 1.0
    return {"slug": slug, "who": ck.PRESETS[slug]["who"].replace(" (founder)", ""), "firm": m["name"],
            "bio": ck.BIOS.get(slug, ""), "kind": "investor", "as_of": ck.quarter_label(pf["period"]) + " 13F",
            "total": pf["total"], "book": {k: v / tot for k, v in book.items()},
            "names": {norm(p["ticker"]): ck.nice_name(p["name"]) for p in pos if p.get("ticker")}}


def politician_book(name):
    m = ck.find_member(name)
    h = ck.house_holdings(m) if m["chamber"] == "house" else None
    if not h or not h["assets"]:
        raise ck.InvestError("no readable yearly report")
    book, names = {}, {}
    for a in h["assets"]:
        if a["group"] == "Stocks" and a["ticker"]:
            t = norm(a["ticker"])
            book[t] = book.get(t, 0) + ck.mid(a["low"], a["high"])
            names[t] = ck.short_asset(a["name"])
    tot = sum(book.values()) or 1.0
    return {"slug": ck.slugify(m["name"]), "who": m["name"], "firm": "Member of Congress (%s-%s)" % ((m["party"] or "?")[:1], m["state"]),
            "bio": "Her yearly report lists her and her husband's stocks as value ranges; this uses the middle of each range."
            if m["name"] == "Nancy Pelosi" else "From their yearly financial report, middle of each value range.",
            "kind": "politician", "as_of": "%d yearly report" % h["year"], "total": tot,
            "book": {k: v / tot for k, v in book.items()}, "names": names}


def match(holdings_text, write=True, workers=6, example=False):
    mine = parse_holdings(holdings_text)
    books, skipped = [], []

    def load(item):
        kind, key = item
        try:
            return (legend_book(key) if kind == "i" else politician_book(key)), None
        except ck.InvestError as e:
            return None, (key, str(e).splitlines()[0])
    with concurrent.futures.ThreadPoolExecutor(workers) as ex:
        for b, err in ex.map(load, [("i", s) for s in LEGENDS] + [("p", n) for n in POLITICIANS]):
            if b:
                books.append(b)
            else:
                skipped.append(err)
    if not books:
        raise ck.InvestError("None of the famous portfolios could be loaded.")
    for b in books:
        shared = sorted(set(mine) & set(b["book"]), key=lambda t: -min(mine[t], b["book"][t]))
        b["shared"] = shared
        b["overlap"] = sum(min(mine[t], b["book"][t]) for t in shared)
        b["covered"] = sum(mine[t] for t in shared)  # how much of your money is in stocks they own
    books.sort(key=lambda b: (-b["overlap"], -b["covered"]))
    owners = {t: [b["who"] for b in books if t in b["book"]] for t in mine}
    best = books[0]

    print("THE MATCHMAKER: %d stocks compared with %d famous portfolios" % (len(mine), len(books)))
    print("Your closest match: %s (%s), %s overlap. Shared stocks: %s" % (
        best["who"], best["firm"], ck.pct(best["overlap"], 0), ", ".join(best["shared"]) or "none"))
    print()
    print(ck.table([[str(i + 1), b["who"], ck.pct(b["overlap"], 0), ", ".join(b["shared"][:6])] for i, b in enumerate(books[:10])],
                   ["#", "Investor", "Overlap", "Shared stocks"]))
    print("\nYOUR STOCKS: who else owns them")
    for t, w in sorted(mine.items(), key=lambda kv: -kv[1]):
        print("  %-6s %5s  owned by %d of %d" % (t, ck.pct(w, 0), len(owners[t]), len(books)))
    for k, why in skipped:
        print("Left out: %s (%s)" % (k, why))
    result = {"holdings": mine, "example": example, "matches": [{k: b[k] for k in ("slug", "who", "firm", "kind", "as_of", "overlap",
                                                                                  "covered", "shared")} for b in books],
              "skipped": skipped}
    if write:
        ck.save_section("matchmaker", "matchmaker", result)
        ck.write_chart("matchmaker", ck.bar_chart(
            [{"label": b["who"], "value": b["overlap"], "cls": "s1"} for b in books[:10]],
            "Which legend invests like you?", "Overlap with your portfolio", inline=False, fmt=lambda v: ck.pct(v, 0)))
        path = ck.write_report("matchmaker", page(mine, books, owners, skipped, example))
        print("\nReport: %s" % path)
    return result


def paired(rows, width=640, label_w=90):
    """Two bars per stock: you (blue) and your match (green), on one scale."""
    if not rows:
        return ""
    row = 40
    h = 22 + len(rows) * row
    m = max(max(a, b) for _, a, b, _ in rows) or 1
    x0, x1 = label_w + 10, width - 60
    parts = ['<rect x="%d" y="2" width="10" height="10" rx="3" class="b-acc"/><text class="lbl2" x="%d" y="11">You</text>' % (x0, x0 + 15),
             '<rect x="%d" y="2" width="10" height="10" rx="3" class="b-buy"/><text class="lbl2" x="%d" y="11">Your match</text>' % (x0 + 60, x0 + 75)]
    for i, (lab, a, b, tipt) in enumerate(rows):
        y = 22 + i * row
        parts.append('<text class="lbl" x="%d" y="%d" text-anchor="end">%s</text>' % (label_w, y + 20, ck.esc(lab)))
        for j, (v, cls) in enumerate(((a, "b-acc"), (b, "b-buy"))):
            w = max(v / m * (x1 - x0), 2.0 if v else 0)
            yy = y + 4 + j * 15
            if w:
                parts.append('<rect class="%s" x="%d" y="%d" width="%.1f" height="12" rx="4"%s/>' % (cls, x0, yy, w, ck.tip(tipt)))
            parts.append('<text class="num" x="%.1f" y="%d">%s</text>' % (x0 + w + 6, yy + 10, ck.pct(v, 0) if v else "none"))
    return '<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="You and your match">%s</svg>' % (width, h, "".join(parts))


def page(mine, books, owners, skipped, example):
    best = books[0]
    n = len(books)
    ring = ck.donut([("Same stocks", best["overlap"], "--accent", "%s of your portfolios match" % ck.pct(best["overlap"], 0)),
                     ("Different", 1 - best["overlap"], None, "the rest is different")], ck.pct(best["overlap"], 0), "overlap")
    second = books[1] if n > 1 else None
    stats = [("Your stocks", str(len(mine))), ("Compared", str(n)), ("Shared", "%d stocks" % len(best["shared"]))]
    if second:
        stats.append(("Runner-up", second["who"].split()[-1]))
    head = ck.hero("Your closest match", best["who"],
                   "Your portfolio overlaps %s with %s's. You both own %s." % (
                       ck.pct(best["overlap"], 0), best["who"], ", ".join(best["shared"][:5]) or "no stocks in common"),
                   stats, '<div style="max-width:240px;margin:0 auto">%s</div>' % ring)
    sample = ck.note("<b>Example portfolio.</b> This page uses a made-up portfolio to show how The Matchmaker works. "
                     "Give it your own stocks to find your match.") if example else ""
    # 1. matches
    mx = best["overlap"] or 1
    rows = [{"rank": i + 1, "ticker": ck.initials(b["who"]), "name": b["who"],
             "small": ("shares " + ", ".join(b["shared"][:5])) if b["shared"] else "no stocks in common",
             "frac": b["overlap"] / mx, "val": ck.pct(b["overlap"], 0), "val_small": b["as_of"],
             "tip": "%s (%s)\n%s\nOverlap with you: %s\nShared: %s" % (b["who"], b["firm"], b["bio"], ck.pct(b["overlap"], 0),
                                                                    ", ".join(b["shared"]) or "none")}
            for i, b in enumerate(books[:12])]
    s1 = ck.section("Your matches", "Who invests most like you",
                    "Overlap is the share of your money and theirs that sits in the same stocks. 100% would be identical "
                    "portfolios. Hover a name to see who they are.", ck.panel(ck.rank_rows(rows)))
    # 2. side by side
    keys = sorted(set(mine) | set(list(best["book"])[:0]), key=lambda t: -mine.get(t, 0))
    top_theirs = [t for t, _ in sorted(best["book"].items(), key=lambda kv: -kv[1])[:4] if t not in mine]
    pr = [(t, mine.get(t, 0), best["book"].get(t, 0), "%s\nYou: %s\n%s: %s" % (best["names"].get(t, t), ck.pct(mine.get(t, 0), 0),
                                                                               best["who"], ck.pct(best["book"].get(t, 0), 1)))
          for t in keys + top_theirs]
    s2 = ck.section("Side by side", "You vs %s" % best["who"],
                    "Your stocks, plus their biggest holdings you don't own, as a share of each portfolio.",
                    ck.panel(paired(pr)))
    # 3. who else owns your stocks
    my_rows = []
    for i, (t, w) in enumerate(sorted(mine.items(), key=lambda kv: -kv[1])):
        o = owners.get(t, [])
        my_rows.append({"rank": i + 1, "ticker": t, "name": next((b["names"][t] for b in books if t in b["names"]), t),
                        "small": (", ".join(o[:4]) + (" and %d more" % (len(o) - 4) if len(o) > 4 else "")) if o else "none of them own it",
                        "frac": len(o) / float(n), "val": "%d of %d" % (len(o), n), "val_small": "%s of yours" % ck.pct(w, 0),
                        "tip": "%s\nOwned by: %s" % (t, ", ".join(o) or "none of them")})
    s3 = ck.section("Your stocks", "Who else owns them",
                    "How many of the %d famous portfolios hold each of your stocks." % n, ck.panel(ck.rank_rows(my_rows)))
    tips = ["Investors' holdings come from their latest 13F filing (up to 45 days late); Nancy Pelosi's from her yearly report.",
            "A 13F only lists US-listed stocks, so cash, bonds and foreign shares are left out on their side.",
            "A match shows similar taste, nothing more. It is not a reason to buy what they own."]
    tips += ["Left out: %s (%s)." % (k, why) for k, why in skipped]
    know = ck.section("Good to know", "How matching works", None, ck.good_to_know(tips))
    return ck.page("The Matchmaker", "The Matchmaker", "Which legend invests like you?",
                   "Your stocks compared with the portfolios of %d famous investors and politicians." % n,
                   sample + head + s1 + s2 + s3 + know, description="Portfolio match against famous investors",
                   sources=[("SEC EDGAR 13F filings", "https://www.sec.gov/edgar/search/"),
                            ("House Clerk financial disclosures", ck.HOUSE + "financial-pdfs/")])


def main(argv=None):
    ck.setup_console()
    ap = argparse.ArgumentParser(description="The Matchmaker: which famous investor invests most like you?")
    ap.add_argument("holdings", nargs="*", help='your stocks, e.g. "AAPL 30%, MSFT 20%, NVDA"')
    ap.add_argument("--example", action="store_true", help="use a labelled example portfolio")
    ap.add_argument("--no-write", action="store_true", help="print only, save nothing")
    a = ap.parse_args(argv)
    if not a.holdings and not a.example:
        print("Give your stocks, for example:  python matchmaker.py \"AAPL 30%, MSFT 20%, NVDA\"  (or --example)")
        return 2
    try:
        match(EXAMPLE if a.example else " ".join(a.holdings), not a.no_write, example=a.example)
    except ck.InvestError as e:
        print("Error: %s" % e, file=sys.stderr)
        return 2
    print("\n" + ck.DISCLAIMER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
