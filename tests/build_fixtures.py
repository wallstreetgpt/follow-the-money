#!/usr/bin/env python3
"""Build the offline fixtures the tests read (tests/fixtures/offline/), from tests/fixtures/source/.

Real data:   the 13F XML files (Bank of America Q2/Q3 2024 and Kahn Brothers Q1 2022,
             trimmed copies of public SEC filings from the EdgarTools test set), SEC's
             company ticker list, and the @unitedstates committee data (a subset of members).
Made up:     the SEC "submissions" and index pages that point at those files, a small
             13F crowd for The Pollster, and the trade reports. Every trade report belongs
             to a FICTIONAL member of Congress (Jane Testmember, John Testsenator), so no
             invented trade is ever tied to a real person.

  python tests/build_fixtures.py
"""

import io
import json
import os
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "tests", "fixtures", "source")
OUT = os.path.join(ROOT, "tests", "fixtures", "offline")
sys.path.insert(0, os.path.join(ROOT, "core"))
import copykit as ck  # noqa: E402


def put(url, body):
    if isinstance(body, (dict, list)):
        body = json.dumps(body)
    if isinstance(body, str):
        body = body.encode("utf-8")
    with open(os.path.join(OUT, ck.url_key(url)), "wb") as f:
        f.write(body)


def put_key(key, body):
    with open(os.path.join(OUT, key), "wb") as f:
        f.write(json.dumps(body).encode() if not isinstance(body, bytes) else body)


def src(name):
    with open(os.path.join(SRC, name), "rb") as f:
        return f.read()


def submissions(cik, name, filings, sic="", sic_desc=""):
    recent = {"accessionNumber": [], "form": [], "filingDate": [], "reportDate": [], "primaryDocument": []}
    for accn, form, filed, period in filings:
        recent["accessionNumber"].append(accn)
        recent["form"].append(form)
        recent["filingDate"].append(filed)
        recent["reportDate"].append(period)
        recent["primaryDocument"].append("primary_doc.xml")
    put("https://data.sec.gov/submissions/CIK%010d.json" % cik,
        {"cik": str(cik), "name": name, "sic": sic, "sicDescription": sic_desc, "filings": {"recent": recent, "files": []}})


def filing(cik, accn, primary, table, table_name="infotable.xml"):
    base = ck.filing_index_url(cik, accn)
    put(base + "index.json", {"directory": {"item": [{"name": "primary_doc.xml"}, {"name": table_name},
                                                      {"name": accn + ".txt"}]}})
    put(base + "primary_doc.xml", primary)
    put(base + table_name, table)


def primary_xml(period_mmddyyyy, amendment=""):
    am = ("<isAmendment>true</isAmendment><amendmentInfo><amendmentType>%s</amendmentType></amendmentInfo>" % amendment) if amendment else ""
    return ('<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/thirteenffiler"><formData><coverPage>'
            '<reportCalendarOrQuarter>%s</reportCalendarOrQuarter>%s</coverPage><summaryPage>'
            '<isConfidentialOmitted>false</isConfidentialOmitted></summaryPage></formData></edgarSubmission>' % (period_mmddyyyy, am))


def info_xml(rows):
    items = "".join(
        "<infoTable><nameOfIssuer>%s</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>%s</cusip><value>%d</value>"
        "<shrsOrPrnAmt><sshPrnamt>%d</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>%s"
        "<investmentDiscretion>SOLE</investmentDiscretion></infoTable>"
        % (n, c, v, s, ("<putCall>%s</putCall>" % o) if o else "") for n, c, v, s, o in rows)
    return ('<?xml version="1.0"?><informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">'
            "%s</informationTable>" % items)


def pdf(lines):
    """A tiny valid PDF with one line of text per entry (enough for pypdf to read)."""
    content = "BT /F1 9 Tf 40 800 Td 11 TL " + " ".join(
        "(%s) '" % l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 1200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            "<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(("%d 0 obj\n%s\nendobj\n" % (i, o)).encode("latin-1"))
    xref = out.tell()
    out.write(("xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)).encode())
    for off in offsets:
        out.write(("%010d 00000 n \n" % off).encode())
    out.write(("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)).encode())
    return out.getvalue()


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)

    # SEC ticker list (real) and industry codes for the companies the fictional members trade
    put("https://www.sec.gov/files/company_tickers.json", src("company_tickers.json"))
    for cik, name, sic, desc in [(936468, "LOCKHEED MARTIN CORP", "3760", "GUIDED MISSILES & SPACE VEHICLES & PARTS"),
                                 (1045810, "NVIDIA CORP", "3674", "SEMICONDUCTORS & RELATED DEVICES"),
                                 (789019, "MICROSOFT CORP", "7372", "SERVICES-PREPACKAGED SOFTWARE"),
                                 (19617, "JPMORGAN CHASE & CO", "6021", "NATIONAL COMMERCIAL BANKS"),
                                 (34088, "EXXON MOBIL CORP", "2911", "PETROLEUM REFINING"),
                                 (21344, "COCA COLA CO", "2080", "BEVERAGES")]:
        submissions(cik, name, [], sic, desc)

    # X-Ray changes: Bank of America's real Q2 and Q3 2024 13F tables (trimmed), under its real CIK
    submissions(70858, "BANK OF AMERICA CORP /DE/",
                [("0000070858-24-000900", "13F-HR", "2024-11-14", "2024-09-30"),
                 ("0000070858-24-000600", "13F-HR", "2024-08-14", "2024-06-30")], "6021", "NATIONAL COMMERCIAL BANKS")
    filing(70858, "0000070858-24-000900", src("primary-q3-2024.xml"), src("infotable-q3-2024.xml"))
    filing(70858, "0000070858-24-000600", src("primary-q2-2024.xml"), src("infotable-q2-2024.xml"))

    # Pollster crowd: 3 presets with small made-up tables (real CUSIPs), Q2 and Q3 2026
    AAPL, UNH, OXY, KO = ("APPLE INC", "037833100"), ("UNITEDHEALTH GROUP INC", "91324P102"), ("OCCIDENTAL PETE CORP", "674599105"), ("COCA COLA CO", "191216100")
    AMZN, GOOGL, META, NVDA = ("AMAZON COM INC", "023135106"), ("ALPHABET INC", "02079K305"), ("META PLATFORMS INC", "30303M102"), ("NVIDIA CORPORATION", "67066G104")
    crowd = {
        1067983: ("BERKSHIRE HATHAWAY INC", [  # Q2 then Q3
            [(AAPL, 60e9, 300e6), (KO, 28e9, 400e6), (OXY, 13e9, 255e6)],
            [(AAPL, 55e9, 250e6), (KO, 29e9, 400e6), (OXY, 14e9, 265e6), (UNH, 1.6e9, 5e6)]]),
        1649339: ("Scion Asset Management, LLC", [
            [(GOOGL, 20e6, 110e3), (META, 15e6, 25e3), (KO, 5e6, 70e3)],
            [(UNH, 30e6, 95e3), (GOOGL, 25e6, 130e3), (NVDA, 10e6, 50e3)]]),
        2026053: ("PERSHING SQUARE INC.", [
            [(GOOGL, 2e9, 11e6), (AMZN, 1e9, 5e6)],
            [(GOOGL, 2.6e9, 14e6), (AMZN, 1.4e9, 6.5e6), (UNH, 1.2e9, 3.8e6)]]),
    }
    for cik, (name, (q2, q3)) in crowd.items():
        a2, a3 = "%010d-26-000200" % cik, "%010d-26-000300" % cik
        submissions(cik, name, [(a3, "13F-HR", "2026-11-14", "2026-09-30"), (a2, "13F-HR", "2026-08-14", "2026-06-30")])
        filing(cik, a2, primary_xml("06-30-2026"), info_xml([(n, c, v, s, "") for (n, c), v, s in q2]))
        filing(cik, a3, primary_xml("09-30-2026"), info_xml([(n, c, v, s, "") for (n, c), v, s in q3]))
    # Berkshire also sends a NEW HOLDINGS amendment for Q3 (a position kept secret at first)
    am = "0001067983-26-000350"
    sub = json.loads(open(os.path.join(OUT, ck.url_key("https://data.sec.gov/submissions/CIK0001067983.json"))).read())
    r = sub["filings"]["recent"]
    for k, v in (("accessionNumber", am), ("form", "13F-HR/A"), ("filingDate", "2026-11-20"), ("reportDate", "2026-09-30"),
                 ("primaryDocument", "primary_doc.xml")):
        r[k].insert(0, v)
    put("https://data.sec.gov/submissions/CIK0001067983.json", sub)
    filing(1067983, am, primary_xml("09-30-2026", "NEW HOLDINGS"), info_xml([("CHUBB LIMITED", "H1467J104", int(6.7e9), int(27e6), "")]))

    # Congress: real committees, a real subset of members, plus two fictional members
    leg = json.loads(src("legislators-current.json"))
    leg.append({"id": {"bioguide": "T000001"}, "name": {"first": "Jane", "last": "Testmember", "official_full": "Jane Testmember"},
                "terms": [{"type": "rep", "start": "2025-01-03", "end": "2027-01-03", "state": "ZZ", "district": 3, "party": "Independent"}]})
    leg.append({"id": {"bioguide": "T000002"}, "name": {"first": "John", "last": "Testsenator", "official_full": "John Testsenator"},
                "terms": [{"type": "sen", "start": "2025-01-03", "end": "2031-01-03", "state": "ZZ", "party": "Independent"}]})
    mem = json.loads(src("committee-membership-current.json"))
    mem.setdefault("HSAS", []).append({"name": "Jane Testmember", "party": "minority", "rank": 99, "bioguide": "T000001"})
    mem.setdefault("HSAS28", []).append({"name": "Jane Testmember", "party": "minority", "rank": 99, "bioguide": "T000001"})
    mem.setdefault("HSBA", []).append({"name": "Jane Testmember", "party": "minority", "rank": 99, "bioguide": "T000001"})
    mem.setdefault("SSAS", []).append({"name": "John Testsenator", "party": "minority", "rank": 99, "bioguide": "T000002"})
    put(ck.LEGISLATORS + "legislators-current.json", leg)
    put(ck.LEGISLATORS + "committees-current.json", json.loads(src("committees-current.json")))
    put(ck.LEGISLATORS + "committee-membership-current.json", mem)

    # House: yearly indexes and one electronic PTR for the fictional Jane Testmember
    def index_zip(year, members):
        xml = "<FinancialDisclosure>%s</FinancialDisclosure>" % "".join(
            "<Member><Prefix>Hon.</Prefix><Last>%s</Last><First>%s</First><Suffix></Suffix><FilingType>%s</FilingType>"
            "<StateDst>%s</StateDst><Year>%d</Year><FilingDate>%s</FilingDate><DocID>%s</DocID></Member>" % m for m in members)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("%dFD.xml" % year, xml)
        return buf.getvalue()

    put(ck.HOUSE + "financial-pdfs/2025FD.zip", index_zip(2025, [("Testmember", "Jane", "P", "ZZ03", 2025, "3/1/2025", "20099001")]))
    put(ck.HOUSE + "financial-pdfs/2026FD.zip", index_zip(2026, [
        ("Testmember", "Jane", "P", "ZZ03", 2026, "10/20/2026", "20099010"),
        ("Testmember", "Jane", "A", "ZZ03", 2026, "5/15/2026", "10099011"),   # annual report: not a PTR
        ("Pelosi", "Nancy", "P", "CA11", 2026, "7/1/2026", "20099020")]))      # real name, never fetched in tests
    ptr_lines = [
        "Clerk of the House of Representatives * Legislative Resource Center * B81 Cannon Building * Washington, DC 20515",
        "P T R", "Name: Hon. Jane Testmember", "Status: Member", "State/District: ZZ03",
        "ID Owner Asset Transaction Type Date Notification Date Amount Cap. Gains > $200?",
        "SP Lockheed Martin Corporation - Common Stock (LMT) [ST]", "P 09/15/2026 09/20/2026 $15,001 - $50,000",
        "F S: New",
        "SP NVIDIA Corporation - Common Stock (NVDA) [OP]", "P 09/22/2026 09/22/2026 $250,001 -", "$500,000",
        "F S: New", "D: Purchased 20 call options with a strike price of $120 and an expiration date of 1/15/2027.",
        "JPMorgan Chase & Co. - Common Stock (JPM) [ST]", "S (partial) 10/01/2026 10/02/2026 $1,001 - $15,000",
        "F S: New",
        "JT Coca-Cola Company (The) Common Stock (KO) [ST]", "S 10/05/2026 10/06/2026 $1,001 - $15,000",
        "F S: New",
        "US Treasury Bill [GS]", "P 10/07/2026 10/07/2026 $100,001 - $250,000",
        "F S: New",
        "* For the complete list of asset type abbreviations, please visit https://fd.house.gov/reference/asset-type-codes.aspx.",
        "I P O: No",
    ]
    put(ck.HOUSE + "ptr-pdfs/2026/20099010.pdf", pdf(ptr_lines))

    # Senate: one electronic PTR and one paper filing for the fictional John Testsenator
    fields = {"start": "0", "length": "100", "report_types": "[11]", "filer_types": "[]",
              "submitted_start_date": "11/26/2025 00:00:00", "submitted_end_date": "", "candidate_state": "",
              "senator_state": "", "office_id": "", "first_name": "", "last_name": "Testsenator"}
    import urllib.parse
    key = ck.url_key(ck.SENATE + "/search/report/data/?" + urllib.parse.urlencode(sorted(fields.items())))
    put_key(key, {"data": [
        ["John", "Testsenator", "Testsenator, John (Senator)", '<a href="/search/view/ptr/aaaa-1111/" target="_blank">Periodic Transaction Report for 10/30/2026</a>', "10/30/2026"],
        ["John", "Testsenator", "Testsenator, John (Senator)", '<a href="/search/view/paper/bbbb-2222/" target="_blank">Periodic Transaction Report (paper)</a>', "08/02/2026"],
        ["Mary", "Testsenator", "Testsenator, Mary (Senator)", '<a href="/search/view/ptr/cccc-3333/" target="_blank">Periodic Transaction Report</a>', "09/01/2026"]]})
    put(ck.SENATE + "/search/view/ptr/aaaa-1111/", """<html><body><table class="table">
<thead><tr><th>#</th><th>Transaction Date</th><th>Owner</th><th>Ticker</th><th>Asset Name</th><th>Asset Type</th><th>Type</th><th>Amount</th><th>Comment</th></tr></thead>
<tbody>
<tr><td>1</td><td>10/14/2026</td><td>Self</td><td><a href="https://finance.yahoo.com/quote/LMT">LMT</a></td><td>Lockheed Martin Corporation</td><td>Stock</td><td>Purchase</td><td>$50,001 - $100,000</td><td>--</td></tr>
<tr><td>2</td><td>10/15/2026</td><td>Spouse</td><td><a href="https://finance.yahoo.com/quote/XOM">XOM</a></td><td>Exxon Mobil Corporation</td><td>Stock</td><td>Sale (Full)</td><td>$15,001 - $50,000</td><td>--</td></tr>
<tr><td>3</td><td>10/16/2026</td><td>Self</td><td>--</td><td>Vanguard Total Bond Market ETF</td><td>Other Securities</td><td>Purchase</td><td>$1,001 - $15,000</td><td>--</td></tr>
</tbody></table></body></html>""")

    # Kahn Brothers Q1 2022: real, namespaced, filed before 2023 but already in dollars
    shutil.copy(os.path.join(SRC, "kahn-2022q1-infotable.xml"), os.path.join(OUT, "kahn-2022q1-infotable.xml"))
    print("wrote %d fixtures to %s" % (len(os.listdir(OUT)), OUT))


if __name__ == "__main__":
    main()
