#!/usr/bin/env python3
"""The X-Ray: what a big investor or a member of Congress owns, and what they changed.

  python x_ray.py --list                          # who you can look up (famous investors, active politicians)
  python x_ray.py "Berkshire"                     # 13F: holdings, then what changed since the quarter before
  python x_ray.py "Coatue" --period 2026-06-30    # an older quarter
  python x_ray.py "Nancy Pelosi"                  # yearly report holdings, then trades since
  python x_ray.py "Some Fund LP" --investor       # force a 13F lookup when a name could be either
"""

import argparse
import datetime
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import copykit as ck  # noqa: E402

STATUS_WORD = {"new": "New", "added": "Added", "trimmed": "Trimmed", "sold": "Sold out"}


# ---------------------------------------------------------------- big investors

def investor(query, period=None, top=10, write=True):
    m = ck.find_manager(query)
    filings = ck.thirteenf_filings(m["cik"])
    periods = ck.periods_of(filings)
    cur = ck.portfolio(m["cik"], period, filings)
    older = [p for p in periods if p < cur["period"]]
    prev = ck.portfolio(m["cik"], older[0], filings) if older else None
    rows = ck.changes(cur, prev) if prev else []
    moved = {r["key"] for r in rows if r["status"] != "same"}
    ck.map_tickers(cur["positions"][:60] + [p for p in (prev["positions"] if prev else []) if p["key"] in moved][:80]
                   + [p for p in cur["positions"] if p["key"] in moved][:80])
    known = {p["key"]: p for p in cur["positions"] + (prev["positions"] if prev else []) if p.get("ticker")}
    for r in rows:
        if r["key"] in known:
            r["ticker"], r["name"] = known[r["key"]]["ticker"], known[r["key"]]["name"]
    status = {r["key"]: r for r in rows}
    groups = {k: [r for r in rows if r["status"] == k] for k in STATUS_WORD}
    pos = cur["positions"]
    q = ck.quarter_label(cur["period"])
    qp = ck.quarter_label(prev["period"]) if prev else ""
    who = m.get("who") or m["name"]

    print("THE X-RAY: %s%s" % (m["name"], (" (%s)" % m["who"]) if m.get("who") else ""))
    print("Owns %s across %d stocks at the end of %s (filed %s)." % (ck.money(cur["total"]), len(pos), q, cur["filed"]))
    if (ck.days_between(cur["period"], ck.today().isoformat()) or 0) > 140:
        print("Check: this is an old filing. No newer 13F has been filed since %s, so say so first." % q)
    print()
    print(ck.table([[str(i + 1), ck.label(p)[:44], ck.pct(p["weight"]), ck.money(p["value"]),
                     STATUS_WORD.get(status.get(p["key"], {}).get("status"), "")] for i, p in enumerate(pos[:top])],
                   ["#", "Holding", "Share", "Value", "vs %s" % qp if prev else ""]))
    if prev:
        print("\nWHAT CHANGED vs %s: %d new, %d added to, %d trimmed, %d sold out." % (
            qp, len(groups["new"]), len(groups["added"]), len(groups["trimmed"]), len(groups["sold"])))
        for r in sorted([r for r in rows if r["flow"]], key=lambda r: -abs(r["flow"]))[:8]:
            print("  %-9s %-40s %s" % (STATUS_WORD[r["status"]] if r["status"] in STATUS_WORD else "", name_of(r)[:40],
                                      ("+" if r["flow"] > 0 else "-") + ck.money(abs(r["flow"]))))
    for n in cur["notes"]:
        print("Check: " + n)

    result = {"kind": "investor", "manager": m, "period": cur["period"], "quarter": q, "filed": cur["filed"],
              "total": cur["total"], "count": len(pos), "notes": cur["notes"], "previous": prev["period"] if prev else None,
              "positions": [{k: p.get(k) for k in ("name", "ticker", "cusip", "cls", "option", "value", "shares", "weight")}
                            for p in pos],
              "counts": {k: len(v) for k, v in groups.items()}, "changes": rows,
              "sources": cur["sources"] + (prev["sources"] if prev else [])}
    if write:
        slug = m["slug"]
        ck.save_section(slug, "x_ray", result)
        ck.write_chart("%s-x-ray" % slug, ck.bar_chart(
            [{"label": ck.label(p), "value": p["weight"], "cls": "s1"} for p in pos[:12]],
            "What %s owns" % who, "Share of the portfolio, %s 13F" % q, inline=False, fmt=lambda v: ck.pct(v)))
        path = ck.write_report("%s-x-ray" % slug, investor_page(m, cur, prev, rows, groups, status, q, qp, top))
        print("\nReport: %s" % path)
    return result


def name_of(r):
    nm = ck.nice_name(r["name"])
    opt = (" %s options" % r["option"].lower()) if r.get("option") else ""
    return ("%s (%s)%s" % (nm, r["ticker"], opt)) if r.get("ticker") else nm + opt


def investor_page(m, cur, prev, rows, groups, status, q, qp, top):
    who = m.get("who") or m["name"]
    pos = cur["positions"]
    big = pos[0] if pos else None
    top10 = sum(p["weight"] for p in pos[:10])
    slices = ck.top_slices([(p.get("ticker") or ck.nice_name(p["name"])[:18], p["value"],
                             "%s\n%s of the portfolio\n%s" % (ck.label(p), ck.pct(p["weight"]), ck.money(p["value"])))
                            for p in pos], n=7, label_other="Other %d" % max(len(pos) - 7, 0))
    side = ck.donut_block(slices, str(len(pos)), "stocks", lambda v: ck.pct(v / cur["total"] if cur["total"] else 0, 0))
    stats = [("Stocks", str(len(pos))), ("In top 10", ck.pct(top10, 0))]
    if prev:
        stats += [("New buys", str(len(groups["new"])), "buy"), ("Sold out", str(len(groups["sold"])), "sell")]
    what = "spread across %d stocks at the end of %s." % (len(pos), q)
    if big:
        kind = {"Put": " put options (a bet that the stock falls)", "Call": " call options (a bet that the stock rises)"}.get(big.get("option"), "")
        what += " Biggest bet: %s%s, at %s of the portfolio." % (ck.nice_name(big["name"]), kind, ck.pct(big["weight"], 0))
    head = ck.hero("%s · 13F for %s" % (who, q), ck.money(cur["total"]), what, stats, side)
    age = ck.days_between(cur["period"], ck.today().isoformat()) or 0
    if age > 140:  # a quarter plus the 45-day filing window has passed with no newer 13F
        head = ck.note("<b>This is an old filing.</b> %s's latest 13F is for %s, filed %s. No newer one has been filed, "
                       "so these holdings may have changed a lot since." % (ck.esc(who), q, cur["filed"])) + head

    # 1. holdings
    mx = pos[0]["weight"] if pos else 1
    names = [ck.nice_name(p["name"]) for p in pos[:top]]
    hold_rows = []
    for i, p in enumerate(pos[:top]):
        st = status.get(p["key"], {}).get("status")
        t = ck.tag({"new": "new", "added": "added", "trimmed": "trimmed"}.get(st, ""), STATUS_WORD.get(st, "")) if st in ("new", "added", "trimmed") else ""
        r = status.get(p["key"])
        tipt = "%s\n%s of the portfolio, %s\n%s shares" % (ck.label(p), ck.pct(p["weight"]), ck.money(p["value"]), ck.qty(p["shares"]))
        if r and r["status"] in ("added", "trimmed"):
            tipt += "\n%s shares vs %s" % (ck.pct(r["change"], 0, signed=True), qp)
        cls = re.search(r"\bCL(?:ASS)?\s*([A-Z])\b", (p.get("cls") or "").upper())
        same = names.count(names[i]) > 1 and cls
        hold_rows.append({"rank": i + 1, "ticker": p.get("ticker"), "name": names[i] + (" (Class %s)" % cls.group(1) if same else "") + (
            " (%s options)" % p["option"].lower() if p.get("option") else ""), "tag": t,
            "small": "%s shares" % ck.qty(p["shares"]), "frac": p["weight"] / mx if mx else 0,
            "val": ck.pct(p["weight"]), "val_small": ck.money(p["value"]), "tip": tipt})
    s1 = ck.section("What they own", "%s's biggest positions" % who,
                    "Each bar is that stock's share of the whole portfolio at the end of %s. Hover for details." % q,
                    ck.panel(ck.rank_rows(hold_rows)))

    # 2. changes
    s2 = ""
    if prev:
        def total(g, key):
            return ck.money(sum(abs(r[key]) for r in groups[g]))
        tiles = ck.moves([("buy", "New buys", str(len(groups["new"])), "about %s" % total("new", "flow") if groups["new"] else "none"),
                          ("buy", "Added to", str(len(groups["added"])), "about %s" % total("added", "flow") if groups["added"] else "none"),
                          ("sell", "Trimmed", str(len(groups["trimmed"])), "about %s" % total("trimmed", "flow") if groups["trimmed"] else "none"),
                          ("sell", "Sold out", str(len(groups["sold"])), "about %s" % total("sold", "flow") if groups["sold"] else "none")])
        bigmoves = sorted([r for r in rows if r["flow"]], key=lambda r: -abs(r["flow"]))[:12]
        items = []
        for r in bigmoves:
            sub = {"new": "new position", "sold": "sold everything"}.get(r["status"]) or (
                "%s shares" % ck.pct(r["change"], 0, signed=True))
            items.append(((r.get("ticker") or ck.nice_name(r["name"])[:20]) + (" opt" if r.get("option") else ""), sub, r["flow"],
                          "%s\n%s about %s\n%s to %s shares" % (name_of(r), "Bought" if r["flow"] > 0 else "Sold",
                                                                 ck.money(abs(r["flow"])), ck.qty(r["shares_before"]), ck.qty(r["shares_now"]))))
        chart = ck.diverging(items, lambda v: ("+" if v > 0 else "-") + ck.money(abs(v)))
        lede = ("Compared with %s. Green bars are money put in, red bars money taken out "
                "(shares changed, times the price at the end of the quarter)." % qp)
        table = ck.table_details("See every change (%d)" % len([r for r in rows if r["status"] != "same"]),
                                 ["Stock", "Change", "Shares before", "Shares now", "Approx. $"],
                                 [[name_of(r), ck.tag(r["status"], STATUS_WORD[r["status"]]), ck.qty(r["shares_before"]),
                                   ck.qty(r["shares_now"]), ("+" if r["flow"] > 0 else "-") + ck.money(abs(r["flow"]))]
                                  for r in sorted(rows, key=lambda r: -abs(r["flow"])) if r["status"] != "same"])
        s2 = ck.section("What they changed", "Bought and sold in %s" % q, lede,
                        tiles, ck.panel(chart or ck.note("No changes this quarter."), table))
    know = ck.section("Good to know", "Before you copy", None, ck.good_to_know([
        "A 13F is a snapshot of the last day of the quarter, filed up to 45 days later. This one came out %s days after %s ended."
        % (ck.days_between(cur["period"], cur["filed"]), q),
        "It only shows US-listed stocks they own. Cash, bonds, short bets and foreign shares are left out.",
        "Copying means buying at today's price, not the price they paid."] + cur["notes"]))
    return ck.page("The X-Ray", "X-Ray: %s" % who, "What %s owns" % who,
                   "%s's latest 13F filing with the SEC: every stock they hold, and what they bought and sold%s."
                   % (m["name"], (" since " + qp) if prev else ""),
                   head + s1 + s2 + know, description="Holdings and changes of %s, %s" % (m["name"], q),
                   sources=list(cur["sources"]) + list(prev["sources"] if prev else []))


# ---------------------------------------------------------------- politicians

def politician(query, days=365, top=10, write=True, member=None):
    member = member or ck.find_member(query)
    party = (member["party"] or "")[:1]
    title = "%s (%s-%s)" % (member["name"], party, member["state"])
    chamber = "Senate" if member["chamber"] == "senate" else "House"
    hold = ck.house_holdings(member) if member["chamber"] == "house" else None
    assets = hold["assets"] if hold else []
    if assets:
        since = datetime.date(hold["year"] + 1, 1, 1)
        days = max((ck.today() - since).days, 1)
    else:
        since = ck.today() - datetime.timedelta(days=days)
    trades, filings, warnings = ck.member_trades(member, days)
    groups = trade_groups(trades)
    buys = [t for t in trades if t["type"] == "buy"]
    sells = [t for t in trades if t["type"].startswith("sell")]
    gifts = [t for t in trades if t["type"] == "gift"]
    opt_buys = [t for t in buys if t["asset_type"] in ("OP", "Stock Option")]
    lo = sum(a["low"] or 0 for a in assets)
    hi = sum(a["high"] or (a["low"] or 0) for a in assets)
    est = sum(ck.mid(a["low"], a["high"]) for a in assets)

    print("THE X-RAY: %s, %s" % (title, chamber))
    if assets:
        stocks = sorted([a for a in assets if a["group"] == "Stocks"], key=lambda a: -ck.mid(a["low"], a["high"]))
        print("Owned about %s (between %s and %s) at the end of %d, from %d assets in their yearly report."
              % (ck.money(est), ck.money(lo, 0), ck.money(hi, 0), hold["year"], len(assets)))
        print(ck.table([[a["ticker"] or ck.short_asset(a["name"])[:20], ck.range_text(a["low"], a["high"]), a["owner"]]
                        for a in stocks[:top]], ["Stock", "Value", "Owner"]))
    elif hold:
        print(hold["warnings"][0] if hold["warnings"] else "No assets found in the yearly report.")
    else:
        print("No yearly report could be read for %s (Senate yearly reports are not supported yet)." % member["name"])
    print("\nTRADES SINCE %s: %d (%s, %s%s) from %d report(s)." % (
        since.isoformat(), len(trades), ck.plural(len(buys), "buy"), ck.plural(len(sells), "sell"),
        (", " + ck.plural(len(gifts), "gift")) if gifts else "", len(filings)))
    for g in groups[:12]:
        print("  %-8s %s, %s" % (g["label"], ck.plural(g["buys"], "buy"), ck.plural(g["sells"], "sell")))
    for w in warnings + (hold["warnings"] if hold and assets else []):
        print("Check: " + w)

    result = {"kind": "politician", "member": member, "since": since.isoformat(), "holdings": hold, "trades": trades,
              "filings": filings, "warnings": warnings,
              "summary": {"assets": len(assets), "estimate": est, "low": lo, "high": hi, "count": len(trades),
                          "buys": len(buys), "sells": len(sells), "gifts": len(gifts), "option_buys": len(opt_buys),
                          "spouse": sum(1 for t in trades if t["owner"] == "spouse")}}
    if write:
        slug = ck.slugify(member["name"])
        ck.save_section(slug, "x_ray", result)
        items = [{"label": g["label"], "value": g["net"], "cls": "s3" if g["net"] >= 0 else "s2"} for g in groups[:12]]
        if items:
            ck.write_chart("%s-x-ray" % slug, ck.bar_chart(items, "What %s traded" % member["name"],
                                                           "Bought minus sold, middle of each reported range", inline=False))
        path = ck.write_report("%s-x-ray" % slug, politician_page(member, title, chamber, hold, assets, since, trades,
                                                                  filings, warnings, groups, buys, sells, gifts, opt_buys,
                                                                  est, lo, hi, top))
        print("\nReport: %s" % path)
    return result


def trade_groups(trades):
    by = {}
    for t in trades:
        k = t["ticker"] or ck.short_asset(t["asset"])[:30]
        g = by.setdefault(k, {"label": t["ticker"] or ck.short_asset(t["asset"])[:16], "ticker": t["ticker"],
                              "name": ck.short_asset(t["asset"]), "buys": 0, "sells": 0, "gifts": 0, "options": 0,
                              "net": 0.0, "last": ""})
        if t["type"] == "buy":
            g["buys"] += 1
            g["net"] += ck.mid(t["low"], t["high"])
            g["options"] += t["asset_type"] in ("OP", "Stock Option")
        elif t["type"].startswith("sell"):
            g["sells"] += 1
            g["net"] -= ck.mid(t["low"], t["high"])
        elif t["type"] == "gift":
            g["gifts"] += 1
        g["last"] = max(g["last"], t["date"])
    return sorted(by.values(), key=lambda g: -abs(g["net"]))


def politician_page(member, title, chamber, hold, assets, since, trades, filings, warnings, groups, buys, sells, gifts,
                    opt_buys, est, lo, hi, top):
    name = member["name"]
    spouse = sum(1 for a in assets if a["owner"] == "spouse")
    traded = {g["ticker"]: g for g in groups if g["ticker"]}
    sources = []
    if hold:
        sources.append(("Yearly financial disclosure for %d (House Clerk)" % hold["year"], hold["filing"]["url"]))
    sources += [("Trade report filed %s" % f["filed"], f["url"]) for f in filings]
    sources.append(("Congress member data: @unitedstates/congress-legislators", "https://github.com/unitedstates/congress-legislators"))

    # hero
    if assets:
        byg = {}
        for a in assets:
            byg[a["group"]] = byg.get(a["group"], 0.0) + ck.mid(a["low"], a["high"])
        slices = [(g, v, ck.SERIES[i] if i < 8 else None, "%s\nabout %s (%s of the total)" % (g, ck.money(v), ck.pct(v / est if est else 0, 0)))
                  for i, (g, v) in enumerate(sorted(byg.items(), key=lambda kv: -kv[1])) if v > 0]
        side = ck.donut_block(slices, ck.money(est, 0), "estimated", lambda v: ck.pct(v / est if est else 0, 0))
        stocks = sorted([a for a in assets if a["group"] == "Stocks"], key=lambda a: -ck.mid(a["low"], a["high"]))
        what = ("is roughly what they owned at the end of %d, from the value ranges in their yearly report "
                "(somewhere between %s and %s)." % (hold["year"], ck.money(lo, 0), ck.money(hi, 0)))
        stats = [("Assets listed", str(len(assets))), ("In stocks", ck.pct(byg.get("Stocks", 0) / est if est else 0, 0)),
                 ("Trades since", str(len(trades))), ("Held by spouse", "%d of %d" % (spouse, len(assets)))]
        head = ck.hero("%s · %s · yearly report for %d" % (chamber, title, hold["year"]), "~" + ck.money(est), what, stats, side)
    else:
        stocks = []
        tg = trade_groups(trades)[:7]
        slices = [(g["label"], abs(g["net"]), ck.SERIES[i], g["name"]) for i, g in enumerate(tg) if g["net"]]
        side = ck.donut_block(slices, str(len(trades)), "trades", lambda v: ck.money(v)) if slices else ""
        head = ck.hero("%s · %s" % (chamber, title), str(len(trades)) + Raw_small(" trades"),
                       "reported since %s." % since.strftime("%d %b %Y"),
                       [("Buys", str(len(buys)), "buy"), ("Sells", str(len(sells)), "sell"), ("Reports", str(len(filings)))], side)

    # 1. holdings
    if assets:
        mx = max((ck.mid(a["low"], a["high"]) for a in stocks), default=1) or 1
        rows = []
        for i, a in enumerate(stocks[:top]):
            g = traded.get(a["ticker"])
            t = ""
            if g and g["net"] > 0:
                t = ck.tag("buy", "Bought more since")
            elif g and g["net"] < 0:
                t = ck.tag("sell", "Sold some since")
            nm = ck.short_asset(a["name"])
            rows.append({"rank": i + 1, "ticker": a["ticker"], "name": nm, "tag": t,
                         "small": "held by %s" % {"self": "them", "joint": "them jointly"}.get(a["owner"], "their " + a["owner"]),
                         "frac": ck.mid(a["low"], a["high"]) / mx, "val": ck.range_text(a["low"], a["high"]).replace(" to ", "–"),
                         "tip": "%s\nWorth %s at the end of %d\nHeld by: %s" % (nm, ck.range_text(a["low"], a["high"]), hold["year"], a["owner"])})
        s1 = ck.section("What they own", "Their biggest stock holdings",
                        "From the yearly report for %d. The law only asks for value ranges, so each bar uses the middle of the range."
                        % hold["year"], ck.panel(ck.rank_rows(rows) if rows else ck.note("No individual stocks in this report.")))
    else:
        why = (hold["warnings"][0] if hold and hold["warnings"] else
               "Senate yearly reports are not supported yet." if member["chamber"] == "senate" else "No yearly report was found.")
        s1 = ck.section("What they own", "Holdings", None, ck.note("<b>No holdings list for %s.</b> %s The trades below still show what they bought and sold." % (ck.esc(name), ck.esc(why))))

    # 2. trades since
    if trades:
        def rng(ts):
            return ck.money(sum(ck.mid(t["low"], t["high"]) for t in ts))
        tiles = ck.moves([("buy", "Buys", str(len(buys)), "about %s" % rng(buys) if buys else "none"),
                          ("buy", "Of which options", str(len(opt_buys)), "call options, a bet the price rises" if opt_buys else "none"),
                          ("sell", "Sells", str(len(sells)), "about %s" % rng(sells) if sells else "none"),
                          ("sell", "Gifts", str(len(gifts)), "shares given away, e.g. to charity" if gifts else "none")])
        items = [(g["label"], "%s, %s" % (ck.plural(g["buys"], "buy"), ck.plural(g["sells"], "sell")), g["net"],
                  "%s\n%s, %s%s\nlast trade %s" % (g["name"], ck.plural(g["buys"], "buy"), ck.plural(g["sells"], "sell"),
                                                   ("\n%d were call options" % g["options"]) if g["options"] else "", g["last"]))
                 for g in groups if g["net"]][:12]
        chart = ck.diverging(items, lambda v: ("+" if v > 0 else "-") + ck.money(abs(v)))
        table = ck.table_details("See every trade (%d)" % len(trades), ["Date", "Stock", "Type", "Amount", "Owner"],
                                 [[t["date"], (t["ticker"] + " · " if t["ticker"] else "") + ck.short_asset(t["asset"])[:40],
                                   ck.tag({"buy": "buy", "gift": "muted", "exchange": "muted"}.get(t["type"], "sell"),
                                          t["type"] + (" (options)" if t["asset_type"] == "OP" else "")),
                                   t["amount"], t["owner"]] for t in trades])
        s2 = ck.section("What they changed", "Trades since %s" % since.strftime("%d %b %Y"),
                        "Every stock trade they reported since then. Bars show money in (green) and out (red), "
                        "using the middle of each reported range.", tiles, ck.panel(chart or ck.note("No buys or sells."), table))
    else:
        s2 = ck.section("What they changed", "Trades since %s" % since.strftime("%d %b %Y"), None,
                        ck.note("No readable stock trades since then." + (" " + warnings[0] if warnings else "")))
    tips = ["Members of Congress report values and trades as ranges (for example $1,001 to $15,000), so every dollar figure here is an estimate.",
            "Trades can be reported up to 45 days late, so the newest ones may be missing."]
    if spouse or any(t["owner"] == "spouse" for t in trades):
        tips.append("The law also covers a spouse's holdings and trades, and many of these belong to the spouse.")
    tips += warnings[:2] + (hold["warnings"][:1] if hold and assets else [])
    know = ck.section("Good to know", "Read before you copy", None, ck.good_to_know(tips))
    return ck.page("The X-Ray", "X-Ray: %s" % name, "What %s owns" % name,
                   "%s, %s. What they owned at their last yearly report, and every trade they reported since." % (title, chamber),
                   head + s1 + s2 + know, description="Holdings and trades reported by %s" % name, sources=sources)


def Raw_small(text):
    return ck.Raw("<small>%s</small>" % ck.esc(text))


# ---------------------------------------------------------------- the menu

def menu(which="both"):
    if which in ("both", "investors"):
        print("BIG INVESTORS (13F filings, updated every quarter)")
        for slug, p in ck.PRESETS.items():
            print("  %-24s %s: %s" % (p["who"].replace(" (founder)", ""), p["name"], ck.BIOS.get(slug, "")))
        if which == "investors":
            print("\nAny other fund that files a 13F works by name or CIK number.")
            return
        print()
    print("MEMBERS OF CONGRESS (yearly report plus trades). Nancy Pelosi, and the most active traders this year:")
    for r in sorted(ck.suggest_members(), key=lambda r: r["member"]["name"] != "Nancy Pelosi"):
        mm = r["member"]
        cm = "; ".join(c["name"].replace("House Committee on ", "").replace("the ", "") for c in r["committees"]) or "no committee seats"
        print("  %s (%s-%s): %d trade reports in 12 months. Committees: %s" % (mm["name"], mm["party"][:1], mm["state"], r["reports"], cm))
    print("\nAny other 13F filer works by firm name or CIK; any sitting member of Congress works by name.")


# ---------------------------------------------------------------- entry point

def main(argv=None):
    ck.setup_console()
    ap = argparse.ArgumentParser(description="The X-Ray: what a big investor or a member of Congress owns, and what they changed.")
    ap.add_argument("name", nargs="*", help="investor, fund, CIK number, or member of Congress")
    ap.add_argument("--list", nargs="?", const="both", choices=["both", "investors", "politicians"],
                    help="show who you can look up: investors, politicians, or both")
    ap.add_argument("--period", help="13F quarter end, e.g. 2026-06-30 (default: latest)")
    ap.add_argument("--days", type=int, default=365, help="politicians with no yearly report: how far back to look")
    ap.add_argument("--top", type=int, default=10, help="how many holdings to show (default 10)")
    who = ap.add_mutually_exclusive_group()
    who.add_argument("--investor", action="store_true", help="look up a 13F filer")
    who.add_argument("--politician", action="store_true", help="look up a member of Congress")
    ap.add_argument("--no-write", action="store_true", help="print only, save nothing")
    a = ap.parse_args(argv)
    try:
        if a.list or not a.name:
            menu(a.list or "both")
            return 0
        query = " ".join(a.name)
        if a.politician:
            politician(query, a.days, a.top, not a.no_write)
        elif a.investor or ck.preset_for(query)[1] or a.period:
            investor(query, a.period, a.top, not a.no_write)
        else:
            member = ck.find_member(query, required=False)
            if member:
                politician(query, a.days, a.top, not a.no_write, member=member)
            else:
                investor(query, a.period, a.top, not a.no_write)
    except ck.InvestError as e:
        print("Error: %s" % e, file=sys.stderr)
        return 2
    print("\n" + ck.DISCLAIMER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
