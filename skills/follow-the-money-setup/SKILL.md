---
name: follow-the-money-setup
description: >-
  Follow the Money setup and first steps. Checks that Python, the free PDF
  reader and the data sources (SEC EDGAR, the House Clerk, the Congress
  committee list) are ready, saves the SEC contact the user must give once
  (shared with Investor Skills, so it may already be saved), and shows what
  to try first. Use when the user has just installed Follow the Money,
  says "set up follow the money", "get started", "how do I use this", "it
  doesn't work", "python not found", or when another Follow the Money skill
  reports a missing SEC contact, Python or pypdf.
---

# Follow the Money setup

`${CLAUDE_SKILL_DIR}` is this skill's folder. Go through the steps in order,
talking to the user in plain words. Most people using this are not
programmers: explain what a step does before running it, and never install
anything without their yes.

## 1. Python

Run `python --version`, and if that fails, `python3 --version`. Use whichever
works for every later step. Python 3.8 or newer is needed.

If neither works, or Windows opens the Microsoft Store instead, Python is
missing. Offer the right install:

- **Windows:** `winget install --id Python.Python.3.12 -e` (ask first), or
  python.org with "Add python.exe to PATH" ticked. Then restart Claude.
- **macOS:** `xcode-select --install`, or the installer from python.org.
- **Linux:** the package manager, e.g. `sudo apt install python3`.

## 2. The checklist

```bash
python "${CLAUDE_SKILL_DIR}/setup.py"
```

It prints OK or FIX for: Python, the SEC contact, SEC EDGAR, the Congress
committee list, the House Clerk, the PDF reader, the Senate terms, and where
results are saved.

## 3. The SEC contact (once)

If the contact line says FIX, explain: the SEC asks every program that reads
its filings to identify itself with a name and email. It is sent only to
sec.gov and saved on this computer. If they already set up Investor Skills,
it is already saved. Otherwise ask for their name and email, then run:

```bash
python "${CLAUDE_SKILL_DIR}/copykit.py" save-contact "Their Name" their@email.com
```

## 4. The PDF reader (for House members)

House trade reports are PDFs. If that line says FIX, explain it is a small,
free Python package, and with their yes run `python -m pip install pypdf`.

## 5. The Senate terms (only when needed)

Do not ask now. The first time they look up a senator, the script stops and
prints the Senate site's terms; then ask if they agree.

## 6. Show them how to use it

End setup with this guide, in your own friendly words, kept short:

**Where to work.** Open Claude in one folder for investing and keep using
it: results are saved in an `investor/` folder there.

**Just ask.** Plain English is enough:

| what you want | say something like | who answers |
|---|---|---|
| What someone owns and what they changed | "X-ray Buffett", "What did Ackman buy last quarter?", "What does Nancy Pelosi own?" | The X-Ray |
| What the crowd agrees on | "What are the big investors all buying?" | The Pollster |
| Your investing match | "Which famous investor invests like me?" | The Matchmaker |

Slash commands work too: `/the-x-ray`, `/the-pollster`, `/the-matchmaker`. Installed as a plugin they carry a prefix, e.g.
`/follow-the-money:the-x-ray`.

**What comes back.** A short answer in chat, plus a visual report page with
charts and sources (published as a link where Claude can publish
pages, otherwise an HTML file in `investor/reports/`), and a dark chart image
for videos in `investor/charts/`.

**Good to know:** 13F filings come out up to 45 days after each quarter (mid
February, May, August and November); politicians report trades up to 45 days
late, as dollar ranges. Everything is research, not financial advice.

Then ask what they want to see first, as a short multiple-choice question if you have a question tool:
an X-Ray of a big investor, an X-Ray of a politician, what the big investors are all buying (The Pollster),
or which legend invests like them (The Matchmaker). Then follow that bot's skill.

## Honesty rules

- Use only this skill's tools and your general knowledge. Do not read the
  user's own files.
- Never install software or agree to a website's terms without the user's yes.
- These are research tools, not financial advice.
