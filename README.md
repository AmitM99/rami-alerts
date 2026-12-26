# Rami Alerts

A Telegram bot that watches Israel Land Authority (RAMI) land tenders and sends each user only the ones that probably fit them, with the reason why.

> Unofficial project. Not affiliated with or endorsed by the Israel Land Authority. The tender booklet is the only binding source.

## Why

Alert services for land tenders typically filter by town and land use. Whether a tender is relevant to *you* also depends on who it is aimed at (reservists, people without a home, local residents and more), on your budget and on plot size. Rami Alerts takes that into account and explains every match.

## What it does

- Short button-based profile wizard in Hebrew
- Matches on region or town, land use, tender type, budget (minimum price plus development costs), plot size and population tags
- Explains each match, and says so when the source does not publish enough to decide
- Alerts on new tenders, postponed deadlines, booklet updates and price changes, plus a reminder before closing
- `/stop` deletes the user's data

## How it works

```
RAMI public endpoints ──► collect ──► SQLite ──► match (pure) ──► Telegram
                          (daily)     + change history
```

Python 3.12, [python-telegram-bot](https://python-telegram-bot.org), httpx, SQLite, pytest. No web server: the bot uses long polling.

## Engineering decisions

- **"Unknown" is not "open to everyone".** Most tenders carry no population tag. The matcher reports that instead of guessing, and it never states that someone is eligible.
- **Fewer requests.** Population tags come from one filtered search per population code, not from opening every tender. Detail pages are read for new and edited tenders, plus a rotating batch of the oldest ones to catch price changes.
- **Gentle on the source.** Requests are sequential with a 1.5 second pause.
- **A bad response closes nothing.** If a search returns less than half of the known tenders, the run is aborted.
- **Delivery is recorded after sending.** A failed send is retried on the next run.
- **Matching is a pure function** of profile, tender and time, so the rules are tested without network or database.

## Run it

```bash
uv venv && uv pip install -e '.[dev]'
cp .env.example .env    # add a token from @BotFather
.venv/bin/rami-alerts run
```

The first start collects all active tenders, which takes about 12 minutes. After that the bot collects once a day at 08:00 Israel time.

```bash
.venv/bin/pytest
```

Tests run on captured public responses and a stand-in for Telegram, with no network access.

## Limitations

- Land tenders only. "Dira BeHanaha" apartment lotteries are not covered: the official site's terms do not allow automated collection.
- The source endpoints are undocumented and may change.
- Check the source site's terms of use before running your own instance.
