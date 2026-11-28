---
name: the-pollster
description: >-
  The Pollster, the Crowd Vote. Reads the latest 13F filings of a crowd of
  well-known stock pickers (Buffett, Burry, Ackman, Druckenmiller, Tepper,
  Klarman, Li Lu, Loeb, Einhorn, Tiger Global, Coatue, Lone Pine, Viking,
  Icahn, Aschenbrenner by default, or any list) and counts which stocks
  several of them bought, sold or own in the same quarter, with who voted
  for each. Use when the user asks "what is the smart money buying", "what
  are hedge funds buying", "most bought stocks by big investors", "crowded
  trades", "consensus picks", "which stocks do famous investors agree on",
  or "what did [list of investors] all buy".
argument-hint: "[--who \"A,B,C\"] [--add \"X,Y\"] [--period 2026-09-30]"
---

# The Pollster: what the big investors agreed on

Each investor gets one vote per stock: did they open or add to it this
quarter (a buy vote), or trim or sell it (a sell vote)?

`${CLAUDE_SKILL_DIR}` is this skill's folder. Run the script with `python` on
Windows or `python3` on macOS/Linux; if one is not found, use the other. Run
it from the user's project folder: it reads and writes `investor/` there.

```bash
python "${CLAUDE_SKILL_DIR}/pollster.py"                                   # the default crowd of 15, latest quarter
python "${CLAUDE_SKILL_DIR}/pollster.py" --list                            # who is in the default crowd
python "${CLAUDE_SKILL_DIR}/pollster.py" --who "Berkshire,Pabrai,Pershing,Coatue,Duquesne"
python "${CLAUDE_SKILL_DIR}/pollster.py" --add "ARK,Bridgewater"           # default crowd plus more
python "${CLAUDE_SKILL_DIR}/pollster.py" --period 2026-06-30
```

The first run reads about 2 filings per investor and takes a minute or two;
later runs use the cache. Some investors file near the 45-day deadline, so
the quarter used is the latest one most of the crowd has filed; anyone who
has not filed yet is listed as left out.

If Python is missing, follow the /follow-the-money-setup skill. If a script says
the SEC needs a contact, ask the user for their name and email and run
`python "${CLAUDE_SKILL_DIR}/copykit.py" save-contact "Their Name" their@email.com`.

## How it works (say this plainly when asked)

1. For each investor, it compares their latest 13F with the one before
   (the same rules as /the-x-ray).
2. **Most bought**: stocks 2 or more of them opened or added to, ranked by
   how many, then by how many were brand-new positions, then dollars.
3. **Most sold**: stocks 2 or more of them trimmed or sold out.
4. **Most widely owned**: stocks the most of them held at quarter end.
5. Options are left out: a put and a call are opposite bets.

Index-like giants (Vanguard, BlackRock) are not in the default crowd: they own
almost everything, so they would vote for every stock.

## What to tell the user

Lead with the most-bought stock and who bought it, then the top 3 to 5 of
each list with the vote count ("4 of 15") and names, who was left out, and
who was left out. Suggest `/the-x-ray NAME` for any one investor's holdings
and full set of moves.

## Show the report

Every run writes `investor/reports/crowd-<quarter>-pollster.html`: the
most-bought stock with a face for each investor who bought it, "Who is in the
poll" (each investor with a one-line description, fund size and top holding),
then the most bought, most sold and most widely owned stocks, with one dot per
investor. It is the main thing to show the user.

- If you have a tool that publishes Artifacts, publish that file as an
  Artifact: a one-sentence `description`, `icon` "chart", and give the user
  the link.
- Otherwise tell the user the file path and that it opens in any web browser.

A dark chart image for videos is saved as `investor/charts/crowd-<quarter>-pollster.svg`.

## Honesty rules

- Use only this skill's tools and your general knowledge. Do not read the
  user's own files unless they hand you one by name.
- A vote counts the same for a tiny position and a huge one. Mention the
  dollar size when it matters.
- A crowd agreeing is a starting point for research, not a signal to buy.
- Always say which quarter and how old the filings are. Not financial advice.
