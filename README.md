# Follow the Money

Three bots for Claude Code that show what famous investors and US politicians
do with their money. The X-Ray shows what someone owns and what they changed,
The Pollster shows which stocks a crowd of famous investors agree on, and The
Matchmaker finds the famous investor who invests most like you.

Plain Python, no API keys. They read free public filings (SEC 13F reports and
the disclosures members of Congress must file) and show the source of every
number.

> Educational use only, not financial advice. Read the [disclaimer](#disclaimer).

| bot | the question | how it answers |
| --- | --- | --- |
| **The X-Ray** `/the-x-ray` | What do they own, and what did they change? | Pick a big investor (Buffett, Burry, Ackman, Cathie Wood...) or a politician (Nancy Pelosi or any member of Congress). For an investor: everything in their latest 13F, then what they bought and sold since the quarter before. For a politician: what they owned in their latest yearly report, then every trade they reported since. |
| **The Pollster** `/the-pollster` | What is the smart money agreeing on? | 15 famous stock pickers, polled like a vote: which stocks several of them bought, sold or own this quarter, and who. |
| **The Matchmaker** `/the-matchmaker` | Which legend invests like me? | Type your stocks. It finds the famous investor whose portfolio overlaps most with yours, shows the stocks they own that you don't, and who else owns each of yours. |

**The X-Ray shows what they own → The Pollster shows what they agree on → The
Matchmaker shows which of them is most like you.** Every answer comes with a
visual page: charts, rankings and sources, in light and dark, readable on a
phone.

## Quick start

You need **Claude Code**: the Code tab in the Claude desktop app, or Claude
Code in a terminal. The skills run small Python scripts on your computer that
read free public data.

1. **Install.** Paste this into Claude Code:
   > Install the skills from https://github.com/wallstreetgpt/follow-the-money

   Claude downloads them, installs them and starts a two-minute setup.
2. **Set up.** Claude checks Python and the data sources, asks once for a name
   and email (the SEC asks every program that reads its filings for one; if you
   already set up Investor Skills, it is already saved), and offers the free
   PDF reader for House reports.
3. **Ask.** For example:
   - *"X-ray"*: Claude asks whether you want a big investor or a politician, and who.
   - *"What does Nancy Pelosi own?"*
   - *"What are the big investors all buying?"*
   - *"Which famous investor invests like me?"*

## How to use it

Plain English is enough, or the slash commands:

```
/the-x-ray                     Claude asks: big investor or politician? Then who.
/the-x-ray Berkshire
/the-x-ray Nancy Pelosi
/the-pollster
/the-pollster --who "Berkshire,Pabrai,Pershing,Coatue"
/the-matchmaker                Claude asks for your stocks
/the-matchmaker "AAPL, NVDA, MSFT"
```

**Famous investors built in:** Warren Buffett, Michael Burry, Bill Ackman, Ray
Dalio, Stanley Druckenmiller, David Tepper, Seth Klarman, Li Lu, Dan Loeb,
David Einhorn, Mohnish Pabrai, Chuck Akre, Carl Icahn, Tiger Global, Coatue,
Lone Pine, Viking, Cathie Wood, the Gates Foundation and Leopold
Aschenbrenner. Any other fund that files a 13F works by name or CIK number.
Any sitting member of Congress works by name.

**What comes back:** a short answer in chat and a visual page, which Claude
publishes as a private artifact link where it can (otherwise it is saved in
`investor/reports/` and opens in any browser).

## For Claude: installing from this page

If a user asks you to install the skills from this repository, do it for
them. Explain each step in plain words; most users are not programmers.

1. **Download** the repository into a temporary folder:
   ```bash
   git clone --depth 1 https://github.com/wallstreetgpt/follow-the-money.git "<temp folder>/follow-the-money"
   ```
   If `git` is not available, download
   https://github.com/wallstreetgpt/follow-the-money/archive/refs/heads/main.zip
   and unzip it instead.
2. **Install** with the included script (standard library only; it copies the
   four folders in `skills/` into `~/.claude/skills/`, and running it again
   updates them):
   ```bash
   python "<temp folder>/follow-the-money/install.py"
   ```
   Use `python3` on macOS and Linux. If Python is missing, the
   `follow-the-money-setup` skill's instructions (in
   `skills/follow-the-money-setup/SKILL.md`) explain how to install it; ask the
   user before installing anything.
3. **Start the `follow-the-money-setup` skill right away.** It checks Python
   and the data sources, saves the SEC contact the user gives, offers the free
   PDF reader for House reports, and ends by introducing the three bots and
   asking what the user wants to see. If the new skills are not listed yet,
   read `~/.claude/skills/follow-the-money-setup/SKILL.md` and follow it, or
   ask the user to start a new Claude Code session and say *"set up follow the
   money"*.

## Example: Nancy Pelosi, November 2026

*"X-ray Nancy Pelosi"* reads her 2025 yearly report and every trade she filed
since:

- **What she owns:** about $249 million (her report gives ranges: $86 million
  to $412 million), 54% of it in stocks. Most of it is her husband Paul
  Pelosi's. Her biggest positions are $5 million to $25 million each in 8 tech
  giants, including Alphabet, Amazon, Apple, Broadcom, Microsoft and Nvidia.
- **What she changed:** 18 trades in 2026, 16 of them buys (5 of those call
  options), including $3 million to $12 million in Bloom Energy shares and
  call options in July.

The page shows it as a ring chart of what she owns, her biggest holdings as
bars, and a bought-versus-sold chart of every trade.

## Other ways to install

- **As a plugin:** in Claude Code, type
  `/plugin marketplace add wallstreetgpt/follow-the-money`, then
  `/plugin install follow-the-money@follow-the-money`. The commands then carry
  a prefix, e.g. `/follow-the-money:the-x-ray`.
- **By hand:** download this repository (the green **Code** button, then
  **Download ZIP**), unzip it, and copy each folder in `skills/` into
  `~/.claude/skills/`. Each folder is self-contained.

**Needs:** Python 3.8 or newer, the free `pypdf` package for House reports
(setup offers to install it), and an internet connection to sec.gov,
house.gov and yahoo.com.

## If something goes wrong

- **"Python was not found", or Windows opens the Microsoft Store:** Python
  isn't installed. Say *"set up follow the money"* and Claude explains how to
  install it. On Windows, tick "Add python.exe to PATH", then restart Claude.
- **"SEC EDGAR needs a name and contact email":** run the setup, or tell
  Claude your name and email and it saves them.
- **"needs pypdf":** House reports are PDFs. Let Claude install the free reader
  (`python -m pip install pypdf`).
- **A senator asks you to agree to terms:** the Senate's disclosure site asks
  every visitor to agree not to use the reports unlawfully or commercially.
  Claude asks you before agreeing.
- **"Not reachable" or network errors:** a firewall, VPN or work network may
  block sec.gov, house.gov or yahoo.com.
- **The skills don't show up:** start a new Claude Code session.
- **Where is the report?** In `investor/reports/`. Open the `.html` file in
  any browser.

## Where the data comes from

| data | source | how fresh |
| --- | --- | --- |
| Big investors' holdings | SEC EDGAR Form 13F, with amendments | Up to 45 days after each quarter: mid February, May, August, November |
| Names to tickers | SEC's company ticker list, then OpenFIGI's free lookup | Cached |
| Politicians' holdings | House yearly financial disclosures (filed each May) | Once a year |
| Politicians' trades | House and Senate trade reports | Up to 45 days after each trade |
| Members of Congress | [@unitedstates/congress-legislators](https://github.com/unitedstates/congress-legislators) | Updated as members change |

## The method, and why it is built this way

- **13F amendments are applied**, so positions a fund kept secret at first are
  added to the right quarter. Values a fund reported in thousands of dollars
  are fixed.
- **Changes** compare share counts between the last two 13Fs: new, added,
  trimmed, sold out. Dollars moved = shares changed times the quarter-end
  price. Stock splits are spotted and not counted as buys. A filing that is
  more than a quarter old is flagged at the top of the page.
- **Options are labelled.** A put is a bet that the stock falls, a call a bet
  that it rises; the page says which.
- **Politicians** report holdings and trades as value ranges, so the pages use
  the middle of each range. What belongs to a spouse is labelled. Shares given
  to charity are shown as gifts, not sales. Senators show trades only for now.
- **The Pollster** counts one vote per company (class A and class C shares are
  one vote) and leaves options out, since a put and a call are opposite bets.
- **The Matchmaker** overlap = for each stock, the smaller of your share and
  theirs, added up. 100% is an identical portfolio.

## Known limits

- A 13F shows long US-listed stock positions on one day, up to 45 days late.
  Cash, bonds, short sales and foreign shares are missing.
- Politicians can report trades up to 45 days late, so by the time a trade is
  public the price has often moved.
- Copying anyone means buying at today's price, not theirs.
- House reports are PDFs. Scanned paper filings cannot be read; the page says so.

## Disclaimer

This content is for educational purposes only and should not be considered
financial advice. Nothing here is a recommendation to buy or sell any
security. I am not a licensed financial advisor. All investing carries risk
including total loss of capital, and past performance does not predict future
results. AI tools can make mistakes. Filings can be late, incomplete or wrong.
To the fullest extent permitted by law I accept no liability for any loss
arising from your use of this content. Your decisions are your own. Speak to a
licensed professional before investing.

## Terms of use

© 2026 WallStreetGPT. All rights reserved. You may install and use these
skills for your own research. Please don't redistribute, resell or publish
modified versions.

## Tests

```
python tests/build_fixtures.py
python -m unittest discover tests
```

The tests run offline on real public SEC filings and made-up trade reports for
two fictional members of Congress, so no invented trade is ever tied to a real
person. After editing `core/copykit.py`, run `python tools/sync_core.py` to
copy it into every skill folder.

## Layout

```
install.py               copies the skills into ~/.claude/skills
.claude-plugin/          plugin manifest
core/copykit.py          shared core: 13F, Congress data, report pages
hooks/                   welcome shown after a plugin install, until setup is done
skills/<name>/SKILL.md   instructions Claude reads
skills/<name>/*.py       the tool, plus its own copy of copykit.py
tests/                   unittest suite and fixtures
tools/sync_core.py       copies core/copykit.py into every skill folder
```
