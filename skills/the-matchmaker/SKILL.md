---
name: the-matchmaker
description: >-
  The Matchmaker. Which famous investor invests most like you? Compares the
  user's stocks with the latest 13F portfolios of 17 famous investors
  (Buffett, Ackman, Druckenmiller, Tepper, Cathie Wood and more) and Nancy
  Pelosi's yearly report, and ranks them by overlap: the share of money
  that sits in the same stocks. Shows the closest match, a side-by-side of
  you and them, and who else owns each of your stocks. Use when the user
  asks "which investor am I like", "who invests like me", "compare my
  portfolio to Buffett", "who else owns my stocks", "find my investing
  twin", "the matchmaker".
argument-hint: "\"AAPL 30%, MSFT 20%, NVDA\" | --example"
---

# The Matchmaker

Your portfolio, matched to the legend who invests most like you.

`${CLAUDE_SKILL_DIR}` is this skill's folder. Run the script with `python` on
Windows or `python3` on macOS/Linux; if one is not found, use the other. Run it
from the user's project folder: it reads and writes `investor/` there.

## Step 1: ask for their stocks

If the user has not given their stocks, ask for them in one short message:
tickers, and if they like, how much of each (percentages or dollar amounts;
without amounts every stock counts the same). For example
"AAPL 30%, MSFT 20%, NVDA 20%, TSLA, KO". Say they can also try an example
portfolio. Never read the user's files to find their holdings unless they
hand you one by name. Only run step 2 after they answer.

## Step 2: run it

```bash
python "${CLAUDE_SKILL_DIR}/matchmaker.py" "AAPL 30%, MSFT 20%, NVDA 20%, TSLA 15%, KO 15%"
python "${CLAUDE_SKILL_DIR}/matchmaker.py" "AAPL 5000, NVDA 2500, COST 1000"
python "${CLAUDE_SKILL_DIR}/matchmaker.py" --example
```

The first run reads 17 investors' latest 13F filings and Pelosi's yearly
report: a minute or two. Later runs use the cache.

If Python is missing, follow the /follow-the-money-setup skill. If a script says
the SEC needs a contact, ask the user for their name and email and run
`python "${CLAUDE_SKILL_DIR}/copykit.py" save-contact "Their Name" their@email.com`.

## Step 3: show the report

The page, `investor/reports/matchmaker.html`, has: the closest match with an
overlap ring, every match ranked, a side-by-side of the user and their match,
and who else owns each of their stocks. It is the main thing to show.

- If you have a tool that publishes Artifacts, publish that file as an
  Artifact: a one-sentence `description`, `icon` "people", and give the user
  the link. Their holdings are on the page, so tell them the link is private
  until they share it.
- Otherwise tell the user the file path and that it opens in any web browser.

Keep the chat answer to 3 lines: their match and overlap, the runner-up, and
the stock most of the legends share with them. Then suggest
`/the-x-ray NAME` to see everything their match owns.

## How it works (say this plainly when asked)

Overlap = for each stock, the smaller of your share and their share, added
up. 100% means identical portfolios; 0% means no stocks in common. Investors'
holdings come from their latest 13F (US-listed stocks only, up to 45 days
late); Pelosi's from her yearly report (value ranges, middle of each range).

## Honesty rules

- A match shows similar taste. It is not advice to buy what they own.
- Keep the user's holdings private: do not repeat them anywhere else.
- Use only this skill's tools and your general knowledge. Not financial advice.
