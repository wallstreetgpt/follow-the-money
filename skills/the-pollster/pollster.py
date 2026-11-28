#!/usr/bin/env python3
"""The Pollster: which stocks a crowd of well-known investors bought (or sold) in the same quarter.

  python pollster.py                                   # the default crowd of 15 stock pickers, latest quarter
  python pollster.py --who "Berkshire,Pabrai,Pershing,Coatue"
  python pollster.py --add "ARK,Bridgewater"           # the default crowd plus more
  python pollster.py --period 2026-06-30
  python pollster.py --list                            # show the default crowd
"""

import argparse
import collections
import re
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import copykit as ck  # noqa: E402


def short_who(m):
    return (m.get("who") or ck.nice_name(m["name"])).replace(" (founder)", "")

SHARE_CLASS = re.compile(r"\b(?:CL|CLASS|SER|SERIES)\.?\s*[A-Z]\b")


def by_company(rows):
    """One row per company for one investor: share classes of the same company
    (Alphabet class A and class C) are one vote, judged by the net dollars moved.
    Options are left out, since an option can be a bet either way."""
    out = {}
    for r in rows:
        if r["option"]:
            continue
        cls = (r.get("cls") or "").upper()
        group = r["cusip"][:6] if SHARE_CLASS.search(cls) else r["cusip"]
        g = out.get(group)
        if not g:
            out[group] = dict(r, group=group, _top=r["value_now"])
            continue
        g["flow"] += r["flow"]
        g["value_now"] += r["value_now"]
        if r["value_now"] > g["_top"]:  # name and ticker follow the bigger class
            g["_top"], g["cusip"], g["name"] = r["value_now"], r["cusip"], r["name"]
        sts = {g["status"], r["status"]}
        if len(sts) > 1:  # e.g. bought more class A, sold some class C: the net decides
            g["status"] = "added" if g["flow"] > 0 else ("trimmed" if g["flow"] < 0 else "same")
    return list(out.values())


def poll(names, period=None, top=10, min_votes=2, write=True):
    managers, skipped = [], []
    for n in names:
        try:
            m = ck.find_manager(n)
            f = ck.thirteenf_filings(m["cik"])
            if not f:
                raise ck.InvestError("no 13F filings")
            managers.append((m, f))
        except ck.InvestError as e:
            skipped.append((n, str(e).splitlines()[0]))
    if not managers:
        raise ck.InvestError("None of the investors could be found on SEC EDGAR.")
    if not period:
        latest = collections.Counter(ck.periods_of(f)[0] for _, f in managers if ck.periods_of(f))
        period = latest.most_common(1)[0][0]
    q = ck.quarter_label(period)

    votes = {}
    crowd = []
    for m, f in managers:
        periods = ck.periods_of(f)
        if period not in periods:
            skipped.append((m["name"], "has not filed for %s yet, latest is %s" % (q, ck.quarter_label(periods[0]) if periods else "none")))
            continue
        older = [p for p in periods if p < period]
        try:
            cur = ck.portfolio(m["cik"], period, f)
            prev = ck.portfolio(m["cik"], older[0], f) if older else None
        except ck.InvestError as e:
            skipped.append((m["name"], str(e).splitlines()[0]))
            continue
        rows = ck.changes(cur, prev) if prev else [
            dict(key=p["key"], status="same", name=p["name"], cusip=p["cusip"], option=p["option"], flow=0.0,
                 value_now=p["value"], value_before=0.0, weight_now=p["weight"], shares_now=p["shares"]) for p in cur["positions"]]
        top_pos = cur["positions"][0] if cur["positions"] else None
        if top_pos:
            ck.map_tickers([top_pos], figi_budget=1)
        crowd.append({"manager": m, "filed": cur["filed"], "positions": len(cur["positions"]), "total": cur["total"],
                      "top": ck.nice_name(top_pos["name"]) if top_pos else "", "top_weight": top_pos["weight"] if top_pos else 0,
                      "new": sum(r["status"] == "new" for r in rows), "sold": sum(r["status"] == "sold" for r in rows),
                      "compared": bool(prev), "sources": cur["sources"]})
        for r in by_company(rows):
            v = votes.setdefault(r["group"], {"cusip": r["cusip"], "name": r["name"], "ticker": "", "buyers": [], "sellers": [],
                                              "owners": [], "new": 0, "soldout": 0, "flow_in": 0.0, "flow_out": 0.0,
                                              "value": 0.0})
            who = short_who(m)
            if r["status"] in ("new", "added"):
                v["buyers"].append(who)
                v["new"] += r["status"] == "new"
                v["flow_in"] += max(r["flow"], 0)
            elif r["status"] in ("trimmed", "sold"):
                v["sellers"].append(who)
                v["soldout"] += r["status"] == "sold"
                v["flow_out"] += min(r["flow"], 0)
            if r["status"] != "sold":
                v["owners"].append(who)
                v["value"] += r["value_now"]
    if not crowd:
        raise ck.InvestError("No investor in the crowd has filed a 13F for %s." % q)

    n = len(crowd)
    bought = sorted([v for v in votes.values() if len(v["buyers"]) >= min_votes],
                    key=lambda v: (-len(v["buyers"]), -v["new"], -v["flow_in"]))
    sold = sorted([v for v in votes.values() if len(v["sellers"]) >= min_votes],
                  key=lambda v: (-len(v["sellers"]), -v["soldout"], v["flow_out"]))
    owned = sorted([v for v in votes.values() if len(v["owners"]) >= min_votes], key=lambda v: (-len(v["owners"]), -v["value"]))
    to_map = {v["cusip"]: v for v in bought[:40] + sold[:40] + owned[:40]}
    pos = [{"cusip": c, "name": v["name"], "option": ""} for c, v in to_map.items()]
    ck.map_tickers(pos)
    for p in pos:
        to_map[p["cusip"]]["ticker"], to_map[p["cusip"]]["name"] = p["ticker"], p["name"]

    print("THE POLLSTER: %d investors, %s" % (n, q))
    if bought:
        b = bought[0]
        print("Most bought: %s, by %d of %d (%s)." % (nm(b), len(b["buyers"]), n, ", ".join(b["buyers"])))
    print()
    for title, rows, key in (("MOST BOUGHT (new or added)", bought, "buyers"), ("MOST SOLD (trimmed or sold out)", sold, "sellers"),
                             ("MOST WIDELY OWNED", owned, "owners")):
        print(title)
        if rows:
            print(ck.table([[nm(v)[:40], "%d of %d" % (len(v[key]), n), ", ".join(v[key])[:70]] for v in rows[:top]],
                           ["Stock", "Investors", "Who"]))
        else:
            print("  No stock had %d or more investors." % min_votes)
        print()
    for name, why in skipped:
        print("Left out: %s (%s)" % (name, why))
    print("Check: each 13F is a snapshot of the last day of the quarter, filed up to 45 days later. Options are not counted.")

    result = {"period": period, "quarter": q, "crowd": crowd, "skipped": skipped, "most_bought": bought[:50],
              "most_sold": sold[:50], "most_owned": owned[:50]}
    if write:
        slug = "crowd-%s" % period
        ck.save_section(slug, "pollster", result)
        if bought:
            ck.write_chart("crowd-%s-pollster" % period, ck.bar_chart(
                [{"label": nm(v), "value": len(v["buyers"]), "cls": "s3"} for v in bought[:12]],
                "What the big investors bought in %s" % q, "Number of investors (out of %d) who bought or added" % n,
                inline=False, fmt=lambda x: "%d" % x))
        path = ck.write_report("crowd-%s-pollster" % period, page(q, n, crowd, skipped, bought, sold, owned, top))
        print("\nReport: %s" % path)
    return result


def nm(v):
    return ("%s (%s)" % (ck.nice_name(v["name"]), v["ticker"])) if v.get("ticker") else ck.nice_name(v["name"])


def vote_rows(rows, key, n, kind, crowd_names):
    """One row per stock: a dot for each investor in the crowd, filled for those who voted."""
    out = []
    for i, v in enumerate(rows):
        on = set(v[key])
        dots = "".join('<i class="%s" title="%s"></i>' % (kind if w in on else "", ck.esc(w)) for w in crowd_names)
        if key == "buyers":
            note, how = "about %s in" % ck.money(v["flow_in"], 0), "%d new, %d added more" % (v["new"], len(on) - v["new"])
        elif key == "sellers":
            note, how = "about %s out" % ck.money(-v["flow_out"], 0), "%d sold out, %d sold some" % (v["soldout"], len(on) - v["soldout"])
        else:
            note, how = "%s held" % ck.money(v["value"], 0), "worth %s between them" % ck.money(v["value"])
        out.append('<div class="row"%s><span class="rk">%d</span>%s<span class="nm"><b>%s</b><small>%s</small></span>'
                   '<div class="dots">%s</div><span class="val">%d of %d<small>%s</small></span></div>' % (
                       ck.tip(nm(v) + "\n" + how + "\n" + ", ".join(v[key])), i + 1, ck.tk(v.get("ticker")),
                       ck.esc(ck.nice_name(v["name"])), ck.esc(", ".join(v[key])), dots, len(on), n, ck.esc(note)))
    return '<div class="rows">%s</div>' % "".join(out)


def page(q, n, crowd, skipped, bought, sold, owned, top):
    names = [short_who(c["manager"]) for c in crowd]
    head = ""
    if bought:
        b = bought[0]
        buyers = set(b["buyers"])
        faces = "".join('<span class="avatar" style="background:var(%s)"%s>%s</span>' % (
            "--buy" if w in buyers else "--other", ck.tip(w + (": bought" if w in buyers else ": did not buy")), ck.esc(ck.initials(w)))
            for w in names)
        side = ('<div style="display:grid;gap:10px"><div class="eyebrow" style="font:600 12px var(--f-data);letter-spacing:.1em;'
                'text-transform:uppercase;color:var(--muted)">Who bought %s</div><div style="display:flex;flex-wrap:wrap;gap:8px">%s</div></div>'
                % (ck.esc(b.get("ticker") or ck.nice_name(b["name"])), faces))
        stats = [("Investors", str(n)), ("Bought by 2+", str(len(bought)))]
        if sold:
            stats.append(("Most sold", sold[0].get("ticker") or ck.nice_name(sold[0]["name"])[:10], "sell"))
        if owned:
            stats.append(("Most owned", owned[0].get("ticker") or ck.nice_name(owned[0]["name"])[:10]))
        head = ck.hero("Most bought in %s" % q, b.get("ticker") or ck.nice_name(b["name"])[:14],
                       "%s was bought by %d of the %d investors, more than any other stock."
                       % (ck.nice_name(b["name"]), len(buyers), n), stats, side)
    people = "".join(
        '<div class="person"><span class="avatar" style="background:var(--accent)">%s</span><b>%s</b><span class="firm">%s</span>'
        '<p>%s</p><span class="size">%s in %d stocks · top: %s</span></div>' % (
            ck.esc(ck.initials(short_who(c["manager"]))), ck.esc(short_who(c["manager"])), ck.esc(c["manager"]["name"]),
            ck.esc(ck.BIOS.get(c["manager"].get("slug"), "")), ck.money(c["total"]), c["positions"], ck.esc(c["top"][:28]))
        for c in crowd)
    s0 = ck.section("The crowd", "Who is in the poll",
                    "%d well-known stock pickers, each with a 13F filing for %s. Giant index-like funds are left out, "
                    "since they own everything." % (n, q), '<div class="people">%s</div>' % people)
    sb = ck.section("What they bought", "Most bought in %s" % q,
                    "Stocks that 2 or more of them bought for the first time or added to. Each dot is one investor.",
                    ck.panel(vote_rows(bought[:top], "buyers", n, "on", names))) if bought else ""
    ss = ck.section("What they sold", "Most sold in %s" % q, "Stocks that 2 or more of them sold some or all of.",
                    ck.panel(vote_rows(sold[:top], "sellers", n, "off", names))) if sold else ""
    so = ck.section("What they all own", "Most widely held", "Stocks the most of them owned at the end of %s." % q,
                    ck.panel(vote_rows(owned[:top], "owners", n, "own", names))) if owned else ""
    tips = ["Each vote comes from a 13F: a snapshot of the last day of %s, filed up to 45 days later." % q,
            "A tiny new position counts the same as a huge one. Hover a row to see who, and check the dollar amounts.",
            "A crowd buying the same stock can be a signal, or everyone chasing the same trend. Treat it as a starting point."]
    tips += ["Left out: %s (%s)." % (name, why) for name, why in skipped]
    know = ck.section("Good to know", "How the vote works", None, ck.good_to_know(tips))
    return ck.page("The Pollster", "The Pollster: %s" % q, "What the smart money agreed on in %s" % q,
                   "The latest 13F filings of %d famous investors, counted like a vote: which stocks several of them bought, "
                   "sold or own." % n, head + s0 + sb + ss + so + know, description="Crowd 13F vote for %s" % q,
                   sources=[("%s: %s" % (c["manager"]["name"], lab), url) for c in crowd for lab, url in c["sources"]])


def main(argv=None):
    ck.setup_console()
    ap = argparse.ArgumentParser(description="The Pollster: what a crowd of big investors bought in the same quarter.")
    ap.add_argument("--who", help="comma-separated investors to poll instead of the default crowd")
    ap.add_argument("--add", help="comma-separated investors to add to the default crowd")
    ap.add_argument("--period", help="quarter end, e.g. 2026-06-30 (default: the latest most of them have filed)")
    ap.add_argument("--top", type=int, default=8, help="stocks per list (default 8)")
    ap.add_argument("--min", type=int, default=2, help="investors needed to make a list (default 2)")
    ap.add_argument("--list", action="store_true", help="show the default crowd and exit")
    ap.add_argument("--no-write", action="store_true", help="print only, save nothing")
    a = ap.parse_args(argv)
    if a.list:
        for slug in ck.CROWD:
            p = ck.PRESETS[slug]
            print("%-24s %s (%s): %s" % (slug, p["name"], p["who"], ck.BIOS.get(slug, "")))
        return 0
    names = [x.strip() for x in a.who.split(",")] if a.who else list(ck.CROWD)
    if a.add:
        names += [x.strip() for x in a.add.split(",") if x.strip()]
    try:
        poll([x for x in names if x], a.period, a.top, a.min, not a.no_write)
    except ck.InvestError as e:
        print("Error: %s" % e, file=sys.stderr)
        return 2
    print("\n" + ck.DISCLAIMER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
