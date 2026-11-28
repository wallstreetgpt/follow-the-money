"""Offline tests for the Follow the Money core and the three bots.

  python tests/build_fixtures.py      # once, or after editing build_fixtures.py
  python -m unittest discover tests
"""

import os
import subprocess
import sys
import unittest

from _helpers import FIXTURES, ROOT, Offline, ck, load, run

xray = load("the-x-ray", "x_ray")
pollster = load("the-pollster", "pollster")
matchmaker = load("the-matchmaker", "matchmaker")


class HousePdfLayouts(unittest.TestCase):
    """Layouts met in real House PDFs (late 2026), rebuilt with made-up rows for a fictional member."""
    HEAD = ("Name: Hon. Jane Testmember\nID Owner Asset Transaction\nType\nDate Notification\nDate\nAmount Cap.\n"
            "Gains >\n$200?\n")
    PAGE = "Filing ID #20099999\nID Owner Asset Transaction\nType\nDate Notification\nDate\nAmount Cap.\nGains >\n$200?\n"

    def parse(self, body):
        return ck.parse_house_ptr(self.HEAD + body + "* For the complete list of asset type abbreviations\n"
                                  "I V D\nTest Family Trust (100% Interest)\nD: Family Trust\nI P O\n")

    def test_hidden_nulls_and_descriptions(self):
        rows, warn = self.parse("SP Apple Inc. - Common Stock (AAPL)\n[ST]\nS (partial) 12/24/202512/24/2025$1,001 -\n$15,000\n"
                                "F\x00\x00 S\x00: New\nD\x00\x00: Contribution of 100 shares to Donor-Advised Fund.\n"
                                "SP Walt Disney Company (DIS) [ST] S 12/30/202512/30/2025$1,001 - $15,000\n"
                                "F S: New\nD: Sold 100 shares.\n")
        self.assertEqual(warn, [])
        self.assertEqual([r["note"] for r in rows], ["Contribution of 100 shares to Donor-Advised Fund.", "Sold 100 shares."])
        self.assertTrue(ck.GIFT_RE.search(rows[0]["note"]))
        self.assertFalse(ck.GIFT_RE.search(rows[1]["note"]))

    def test_rows_cut_by_a_page_break(self):
        rows, warn = self.parse(
            "SP Tempus AI, Inc. - Class A CommonP 01/16/202601/16/2026$50,001 -\n" + self.PAGE +
            "Stock (TEM) [ST] $100,000\nF S: New\n"
            "Seagate Technology Holdings PLC -S (partial) 10/06/202510/07/2025$15,001 - $50,000\n" + self.PAGE +
            "Ordinary Shares (STX) [ST]\nF S: New\nS O: Test Family Trust\n"
            "JT Example Fund\nS 09/23/202610/02/2026$15,001 -\n$50,000\n" + self.PAGE +
            "Common Shares of Beneficial Interest\n(EXF) [ST]\nF S: New\n")
        self.assertEqual(warn, [])
        self.assertEqual([(r["ticker"], r["type"], r["low"], r["high"]) for r in rows],
                         [("TEM", "buy", 50001, 100000), ("STX", "sell (partial)", 15001, 50000), ("EXF", "sell", 15001, 50000)])
        self.assertEqual(rows[1]["asset"], "Seagate Technology Holdings PLC - Ordinary Shares (STX)")

    def test_own_trade_after_labels_keeps_its_name(self):
        rows, _ = self.parse(
            "JT Intel Corporation - Common Stock\n(INTC) [ST]\nS (partial) 11/09/202611/19/2026 $15,001 -\n$50,000\n"
            "F S: New\nS O: Test Family Trust\nEaton Corporation, PLC Ordinary\nShares (ETN) [ST]\n"
            "S (partial) 11/10/202611/19/2026 $15,001 -\n$50,000\nF S: New\nD: Exercised 50 call options with an expiration date of\n"
            "1/16/26.\nRockwell Automation, Inc. Common\nStock (ROK) [ST]\nS 11/17/202611/19/2026 $50,001 -\n$100,000\n"
            "F S: New\nS O: Test Family Trust\n")
        self.assertEqual([(r["ticker"], r["owner"]) for r in rows], [("INTC", "joint"), ("ETN", "self"), ("ROK", "self")])
        self.assertEqual(rows[1]["asset"], "Eaton Corporation, PLC Ordinary Shares (ETN)")
        self.assertEqual(rows[1]["note"], "Exercised 50 call options with an expiration date of 1/16/26.")
        self.assertEqual(rows[2]["note"], "")  # the Investment Vehicle Details after the table are not a description

    def test_amended_ids_and_exact_amounts(self):
        rows, warn = self.parse("2000152815SP Bitcoin (CRYPTO:BTC) [CT] P 12/18/202512/18/2025 $50,001 -\n$100,000\n"
                                "F S: Amended\nSP Example Media - Class A\nCommon Stock (EXM) [ST]\nE 01/02/202601/02/2026$15.00\n"
                                "F S: New\n")
        self.assertEqual(warn, [])
        self.assertEqual([(r["asset"], r["owner"]) for r in rows][0], ("Bitcoin (CRYPTO:BTC)", "spouse"))
        self.assertEqual((rows[1]["type"], rows[1]["low"], rows[1]["high"]), ("exchange", 15.0, 15.0))


class HouseYearlyReport(unittest.TestCase):
    """The yearly report layout (Schedule A), rebuilt with made-up assets for a fictional member."""

    def test_assets_groups_and_page_breaks(self):
        text = ("Name: Hon. Jane Testmember\nS A: A \"U\" I\nAsset Owner Value of Asset Income Type(s) Income Tx. >\n$1,000?\n"
                "Example Vineyard [RP] JT $5,000,001 -\n$25,000,000\nGrape Sales $100,001 -\n$1,000,000\nL: Napa, CA, US\n"
                "Apple Inc. (AAPL) [ST] SP $1,000,001 -\n$5,000,000\nDividends $15,001 - $50,000\n"
                "Old Fund [MF] SP None Capital Loss $1,001 - $2,500\n"
                "Example Leasing LLC [OL] SP $100,001 - None\nFiling ID #10099999\n"
                "Asset Owner Value of Asset Income Type(s) Income Tx. >\n$1,000?\n$250,000\nD: Leasing company.\n"
                "Brokerage Account \u21d2\nMicrosoft Corporation (MSFT) [ST]\n$15,001 - $50,000Tax-Deferred\n"
                "Checking Account [BA] $1,001 - $15,000None\nS B: T\n")
        assets, warn = ck.parse_house_annual(text)
        self.assertEqual(warn, [])
        self.assertEqual([a["name"] for a in assets],
                         ["Example Vineyard", "Apple Inc. (AAPL)", "Example Leasing LLC", "Microsoft Corporation (MSFT)", "Checking Account"])
        self.assertEqual([a["group"] for a in assets], ["Real estate", "Stocks", "Private investments", "Stocks", "Cash"])
        self.assertEqual((assets[2]["low"], assets[2]["high"]), (100001, 250000))
        self.assertEqual(assets[1]["owner"], "spouse")
        self.assertEqual(ck.mid(1000001, 5000000), 3000000.5)


class PollsterGroups(unittest.TestCase):
    def test_share_classes_are_one_vote(self):
        r = lambda c, cls, st, flow: dict(cusip=c, cls=cls, status=st, flow=flow, value_now=10.0, name="ALPHABET INC", option="")
        g = pollster.by_company([r("02079K305", "CAP STK CL A", "added", 50.0), r("02079K107", "CAP STK CL C", "trimmed", -20.0),
                                 r("464287200", "CORE S&P500 ETF", "new", 5.0), r("464287655", "RUSSELL 2000 ETF", "new", 5.0)])
        self.assertEqual(len(g), 3)  # Alphabet once; two different iShares funds stay apart
        self.assertEqual(next(x for x in g if x["group"] == "02079K")["status"], "added")


class Core13F(unittest.TestCase):
    def test_real_table_dollars_and_options_kept_apart(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "source", "infotable-q3-2024.xml"), "rb") as f:
            rows = ck.parse_infotable(f.read(), "2024-11-14")
        pos = ck.combine(rows)
        self.assertIn("88579Y101", pos)            # 3M shares
        self.assertIn("88579Y101|Put", pos)        # 3M puts, separate
        self.assertGreater(pos["88579Y101"]["value"] / pos["88579Y101"]["shares"], 50)  # a real share price

    def test_old_filing_already_in_dollars_is_not_scaled(self):
        with open(os.path.join(FIXTURES, "kahn-2022q1-infotable.xml"), "rb") as f:
            rows = ck.parse_infotable(f.read(), "2022-05-02")  # namespaced, before 2023
        alcon = next(r for r in rows if r["cusip"] == "H01301128")
        self.assertAlmostEqual(alcon["value"] / alcon["shares"], 80.0, delta=1)

    def test_pre_2023_thousands_are_scaled(self):
        xml = ('<informationTable xmlns="x"><infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><cusip>037833100</cusip>'
               '<value>1500</value><shrsOrPrnAmt><sshPrnamt>10000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType>'
               '</shrsOrPrnAmt></infoTable></informationTable>')
        self.assertEqual(ck.parse_infotable(xml, "2022-02-14")[0]["value"], 1500000)
        # since 2023 values are whole dollars; a filer still sending thousands gives itself away
        # with a share price under $1, so it is scaled up
        self.assertEqual(ck.parse_infotable(xml, "2023-02-14")[0]["value"], 1500000)
        self.assertEqual(ck.parse_infotable(xml.replace("<value>1500<", "<value>1500000<"), "2023-02-14")[0]["value"], 1500000)

    def test_changes_and_split_detection(self):
        def pf(rows):
            p = list(ck.combine([dict(name=n, cls="COM", cusip=c, value=v, shares=s, kind="SH", option="") for n, c, v, s in rows]).values())
            tot = sum(x["value"] for x in p)
            for x in p:
                x["weight"] = x["value"] / tot
            return {"positions": p}
        prev = pf([("A", "A1", 100, 10), ("B", "B1", 100, 10), ("C", "C1", 100, 10), ("S", "S1", 100, 10)])
        cur = pf([("A", "A1", 150, 15), ("B", "B1", 50, 5), ("D", "D1", 80, 8), ("S", "S1", 105, 40)])
        st = {r["cusip"]: r["status"] for r in ck.changes(cur, prev)}
        self.assertEqual(st, {"A1": "added", "B1": "trimmed", "C1": "sold", "D1": "new", "S1": "same"})

    def test_names(self):
        self.assertEqual(ck.nice_name("CHUBB LTD"), "Chubb Ltd")
        self.assertEqual(ck.nice_name("LOUISIANA-PACIFIC CORP"), "Louisiana-Pacific Corp")
        self.assertEqual(ck.company_name("Core Scientific, Inc./tx"), "CORE SCIENTIFIC, INC")
        self.assertEqual(ck.company_name("AMAZON COM INC"), "AMAZON.COM INC")
        self.assertEqual(ck.nice_name("BANK OF AMERICA CORP"), "Bank of America Corp")
        self.assertEqual(ck.nice_name("3M CO"), "3M Co")
        self.assertEqual(ck.manager_name("BANK OF AMERICA CORP /DE/"), "Bank of America Corp")
        self.assertEqual(ck._name_key("OCCIDENTAL PETE CORP"), ck._name_key("Occidental Petroleum Corp"))
        self.assertEqual(ck.quarter_label("2026-09-30"), "Q3 2026")


class CoreCongress(unittest.TestCase):
    def test_house_ptr_text(self):
        text = ("ID Owner Asset Transaction Type Date Notification Date Amount Cap. Gains > $200? "
                "SP Alphabet Inc. - Class A Common Stock (GOOGL) [OP] P 01/14/2026 01/14/2026 $250,001 - $500,000 "
                "F S: New D: Purchased 50 call options with a strike price of $150 and an expiration date of 1/15/2027. "
                "SP Apple Inc. - Common Stock (AAPL) [ST] S (partial) 01/20/2026 01/21/2026 $1,000,001 - $5,000,000 F S: New "
                "Some Fund LP [OT] E 02/01/2026 02/02/2026 Over $50,000,000")
        trades, warn = ck.parse_house_ptr(text)
        self.assertEqual([t["ticker"] for t in trades], ["GOOGL", "AAPL", ""])
        self.assertEqual(trades[0]["owner"], "spouse")
        self.assertIn("call options", trades[0]["note"])
        self.assertEqual(trades[1]["type"], "sell (partial)")
        self.assertEqual((trades[1]["low"], trades[1]["high"]), (1000001, 5000000))
        self.assertEqual(trades[2]["asset"], "Some Fund LP")
        self.assertEqual(trades[2]["high"], None)
        self.assertEqual(warn, [])

    def test_amounts(self):
        self.assertEqual(ck.amount_range("$1,001 - $15,000"), (1001, 15000))
        self.assertEqual(ck.amount_range("Over $50,000,000"), (50000000, None))

    def test_members_and_committees(self):
        with Offline():
            p = ck.find_member("Speaker Nancy Pelosi")
            self.assertEqual((p["chamber"], p["state"], p["district"]), ("house", "CA", 11))
            self.assertEqual(ck.member_committees(p["bioguide"]), [])
            j = ck.find_member("Rep. Jane Testmember")
            ids = [c["id"] for c in ck.member_committees(j["bioguide"])]
            self.assertEqual(ids, ["HSAS", "HSBA"])
            with self.assertRaises(ck.InvestError):
                ck.find_member("Not A Real Person")

    def test_industries(self):
        self.assertEqual(ck.industries_for_sic("3760"), ["defense"])
        self.assertEqual(ck.industries_for_sic("6021"), ["finance"])
        with Offline():
            self.assertIn("defense", ck.ticker_industry("LMT")[2])
            self.assertEqual(ck.ticker_industry("NVDA")[2], ["tech"])


class Bots(unittest.TestCase):
    def test_x_ray_investor_with_amendment(self):
        with Offline() as o:
            code, out = run(xray.main, ["Buffett"])
            self.assertEqual(code, 0, out)
            res = o.section("berkshire", "x_ray")
            tickers = [p["ticker"] for p in res["positions"]]
            self.assertEqual(tickers[0], "AAPL")
            self.assertIn("CB", tickers)  # from the NEW HOLDINGS amendment
            self.assertAlmostEqual(sum(p["weight"] for p in res["positions"]), 1.0, places=6)
            html = o.report("berkshire-x-ray")
            self.assertIn("What Warren Buffett owns", html)
            self.assertIn('class="donut"', html)
            self.assertIn("What they changed", html)

    def test_x_ray_politician(self):
        with Offline() as o:
            code, out = run(xray.main, ["Jane Testmember"])
            self.assertEqual(code, 0, out)
            s = o.section("jane-testmember", "x_ray")["summary"]
            self.assertEqual((s["count"], s["buys"], s["sells"], s["spouse"]), (5, 3, 2, 2))
            self.assertIn("What they changed", o.report("jane-testmember-x-ray"))

    def test_x_ray_changes_real_filings(self):
        with Offline() as o:
            code, out = run(xray.main, ["70858"])
            self.assertEqual(code, 0, out)
            res = o.section("bank-of-america-corp", "x_ray")
            self.assertEqual(res["counts"], {"new": 2, "added": 3, "trimmed": 1, "sold": 0})
            self.assertIn("Added", out)
            self.assertIn("(MMM)", out)

    def test_pollster(self):
        with Offline() as o:
            code, out = run(pollster.main, ["--who", "Berkshire,Burry,Ackman"])
            self.assertEqual(code, 0, out)
            res = o.section("crowd-2026-09-30", "pollster")
            top = res["most_bought"][0]
            self.assertEqual((top["ticker"], len(top["buyers"]), top["new"]), ("UNH", 3, 3))
            self.assertIn("Who is in the poll", o.report("crowd-2026-09-30-pollster"))

    def test_senate_paper_and_tables(self):
        with Offline():
            m = ck.find_member("John Testsenator")
            trades, filings, warnings = ck.member_trades(m)
            self.assertTrue(any(t["ticker"] == "LMT" for t in trades))
            self.assertTrue(any("filed on paper" in w for w in warnings))

    def test_matchmaker_holdings(self):
        h = matchmaker.parse_holdings("AAPL 30%, msft 20%, GOOG, BRK.B $500")
        self.assertEqual(set(h), {"AAPL", "MSFT", "GOOGL", "BRK-B"})
        self.assertAlmostEqual(sum(h.values()), 1.0)
        self.assertGreater(h["AAPL"], h["MSFT"])
        eq = matchmaker.parse_holdings("AAPL MSFT NVDA")
        self.assertEqual(sorted(round(v, 3) for v in eq.values()), [0.333, 0.333, 0.333])

    def test_close_on(self):
        series = (["2026-01-02", "2026-01-05", "2026-01-06"], [100.0, 110.0, 121.0])
        self.assertEqual(ck.close_on(series, "2026-01-03"), (110.0, "2026-01-05"))
        self.assertEqual(ck.close_on(series, "2026-02-01"), (None, None))

    def test_cores_in_sync(self):
        res = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "sync_core.py"), "--check"], stdout=subprocess.PIPE)
        self.assertEqual(res.returncode, 0, res.stdout)


if __name__ == "__main__":
    unittest.main()
