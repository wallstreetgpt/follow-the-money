---
name: the-x-ray
description: >-
  The X-Ray. Shows what a big investor or a member of Congress owns, then
  what they changed. For a big investor: every stock in their latest 13F
  filing (SEC EDGAR), then what they bought and sold since the quarter
  before (new, added, trimmed, sold out, dollars moved). For a member of
  Congress: what they owned in their latest yearly financial disclosure,
  then every stock trade they reported since (STOCK Act reports). Works for
  Buffett, Burry, Ackman, Druckenmiller, Tepper, Cathie Wood and any 13F
  filer, and any sitting member of Congress, including Nancy Pelosi. Use
  when the user asks "what does Buffett own", "what did Burry buy last
  quarter", "13F", "what is Pelosi buying", "what stocks does [politician]
  own", "copy [investor]", "holdings of", "the x-ray".
argument-hint: "[\"NAME\"] [--list investors|politicians] [--period 2026-06-30]"
---

# The X-Ray

See inside a portfolio you normally can't look into: what they own first,
then what they changed.

`${CLAUDE_SKILL_DIR}` is this skill's folder. Run the script with `python` on
Windows or `python3` on macOS/Linux; if one is not found (or opens the
Microsoft Store), use the other. Run it from the user's project folder: it
reads and writes `investor/` there.

## Step 1: ask who, unless the user already named someone

Never pick someone for the user. If they did not name anyone, ask two short
questions, one at a time, as multiple-choice questions if you have a question
tool (otherwise short lists):

1. **"Who do you want to X-ray: a big investor or a politician?"**
2. Then the menu for their answer:
   - **Big investor:** run `python "${CLAUDE_SKILL_DIR}/x_ray.py" --list investors`
     and offer 4 famous names with their one-liner, for example Warren
     Buffett, Michael Burry, Bill Ackman and Cathie Wood.
   - **Politician:** run `python "${CLAUDE_SKILL_DIR}/x_ray.py" --list politicians`
     and offer Nancy Pelosi plus 3 active traders from the list, from both
     parties, each labelled with party and state.

   Always say they can also type any other fund, or any sitting member of
   Congress, by name.

If they named only the type ("X-ray a politician"), skip question 1. Only run
step 2 after they choose.

## Step 2: run it

```bash
python "${CLAUDE_SKILL_DIR}/x_ray.py" "Berkshire"                  # Warren Buffett
python "${CLAUDE_SKILL_DIR}/x_ray.py" "Coatue" --period 2026-06-30  # an older quarter
python "${CLAUDE_SKILL_DIR}/x_ray.py" "Nancy Pelosi"               # a politician
python "${CLAUDE_SKILL_DIR}/x_ray.py" 1067983                      # any 13F filer by CIK number
```

It decides by itself whether the name is an investor or a member of
Congress. Add `--investor` or `--politician` if a name could be either. If
the script lists several matches, ask the user which one and rerun with the
CIK or full name.

If neither `python` nor `python3` works, Python is missing: follow the
/follow-the-money-setup skill. If a script says the SEC needs a contact, ask the
user for their name and email and run
`python "${CLAUDE_SKILL_DIR}/copykit.py" save-contact "Their Name" their@email.com`.
If it says it `needs pypdf` (House reports are PDFs), ask, and with a yes run
`python -m pip install pypdf`. If it stops with `senate terms`, show the user
the Senate site's terms in plain words (no unlawful or commercial use other
than news and media, no credit rating or fundraising use) and ask if they
agree. Only with a clear yes, run
`python "${CLAUDE_SKILL_DIR}/copykit.py" agree-senate-terms`, then run it again.

## Step 3: show the report

Every run writes one page, `investor/reports/<name>-x-ray.html`:
1. **What they own**: the total, a ring chart of the portfolio, and the
   biggest holdings as bars.
2. **What they changed**: for an investor, new buys, added, trimmed and
   sold out since last quarter, with a bought-vs-sold chart; for a
   politician, every trade since their yearly report.

It is the main thing to show the user.
- If you have a tool that publishes Artifacts (pages on claude.ai), publish
  that file as an Artifact: a one-sentence `description`, `icon` "chart",
  and give the user the link. Publishing it again later updates the same page.
- Otherwise tell the user the file path and that it opens in any web browser.

Keep the chat answer to 3 to 5 lines: the total, the top 3 holdings, the
biggest buy and sale (or for a politician, the most traded stocks), how old
the data is. Then suggest `/the-pollster` (what the famous investors agree
on) or `/the-matchmaker` (which of them invests like you).

## How it works (say this plainly when asked)

**Big investors.** Managers with $100M+ in US stocks file a 13F with the SEC
within 45 days of each quarter end, listing every US-listed stock they hold
on the last day of the quarter. The X-Ray reads the latest one and the one
before, and compares share counts: new, added, trimmed or sold out. Dollars
moved = shares changed times the quarter-end price. Stock splits are spotted
and not counted as buys.

**Politicians.** Members of Congress file a yearly report (each May) listing
what they, their spouse and children own, as value ranges, and report each
trade within 45 days. The X-Ray shows the yearly report's holdings, then
every trade since. Dollar figures use the middle of each range. Senate
yearly reports are not read yet, so senators show trades only.

**Nancy Pelosi.** Most of her holdings and trades are her husband Paul
Pelosi's, filed on her reports. The page says "held by their spouse".

## Honesty rules

- Use only this skill's tools and your general knowledge. Do not search for
  or read the user's own files unless they hand you one by name.
- Always say how old the data is.
- Never call a holding or a trade a buy or sell recommendation, and never
  suggest a politician did something wrong. Report what was filed.
- Treat politicians from every party the same way: same tone, same detail.
- Not financial advice.
