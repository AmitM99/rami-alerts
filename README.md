# Rami Alerts

**A Hebrew Telegram bot that sends each user only the Israeli state land tenders that probably fit them, and says why.**

![Python](https://img.shields.io/badge/Python_3.12-3776ab?logo=python&logoColor=white)
![Telegram](https://img.shields.io/badge/python--telegram--bot-26a5e4?logo=telegram&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003b57?logo=sqlite&logoColor=white)
![pytest](https://img.shields.io/badge/pytest-0a9edc?logo=pytest&logoColor=white)

![Rami Alerts: profile wizard, a matched tender and past lottery odds](assets/screens.png)

<sub>Screenshots use a made-up test profile.</sub>

<sub>Unofficial project, not affiliated with the Israel Land Authority or the Ministry of Construction and Housing. The tender booklet is the only binding source.</sub>

## Why I built it

Alert services for land tenders usually filter by town and land use. Whether a tender is relevant to *you* also depends on
who it is aimed at (reservists, people without a home, local residents and more), on your budget and on the plot size.
I wanted alerts that take that into account and explain each match, as a free and open source bot.

## What it does

- **Profile wizard** in Hebrew, with buttons: your situation, home town, areas, land use, tender types, budget and plot size.
- **Explained matches.** Every card lists why it matched, and says so when the source does not publish enough to decide.
- **Status at a glance.** Open for offers or not yet open, and whether the tender booklet is published.
- **Filtered lists.** `/list` offers ready-made views with counts: open now, closing within 14 days, with or without a booklet, published in the last 30 days.
- **Alerts you control.** Sent once per chosen time, with reminders counted in calendar days. New tenders, registration opening, booklet publication, date and price changes, and closing reminders 14, 7, 3 or 1 days ahead. `/alerts` picks which ones, the delivery hour (08:00, 13:00 or 19:00) and a saved filter.
- **Apartments (opt-in).** "Dira BeHanaha" apartments offered without a lottery, lottery news headlines, and `/odds <town>` with the history of past lotteries.
- **`/stop`** deletes the user's data.

## Architecture

```
RAMI tender endpoints ─┐
data.gov.il datasets ──┼─▶ collect ─▶ SQLite ─▶ match (pure) ─▶ notify ─▶ Telegram
news RSS feeds ────────┘   (daily)    + change history
```

| Decision | Why |
|---|---|
| "Unknown" is not "open to everyone" | Most tenders carry no population tag. The matcher reports that instead of guessing, and never states that someone is eligible. |
| Population tags from filtered searches | One search per population code, instead of opening every tender. Detail pages are read for new and edited tenders, plus a rotating batch to catch price changes. |
| Gentle on the source | Sequential requests with a 1.5 second pause and retries with backoff. |
| A bad response closes nothing | If a search returns far fewer tenders than expected, or the population tags vanish, the run is aborted. |
| Delivery is recorded after sending | A failed send is retried on the next run. One broken profile cannot block other users. |
| Untrusted input everywhere | Source text is HTML-escaped, only web links are kept, and button data from the client is validated against what the keyboards can send. |
| No scraping where it is forbidden | The lottery registration site does not allow automated collection, so the bot uses open datasets and headlines, and links users to the official site. |
| Public bot, hostile traffic assumed | Per-chat rate limit, short back-off so one chat cannot hold up the daily run, capped and cleaned feed text, the token stripped from every log line, deleted profiles overwritten on disk. |
| Pure matching function | Profile, tender and time in, verdict out. The rules are tested without a network or a database. |

## Tech stack

Python 3.12 · python-telegram-bot (long polling, no web server) · httpx · SQLite · pytest · GitHub Actions for tests

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env    # add a token from @BotFather
rami-alerts run
```

The first start collects all active tenders, which takes about 12 minutes. After that the bot collects once a day at 08:00 Israel time and delivers at each user's chosen hour.

```bash
pytest    # runs on captured public responses and a stand-in for Telegram, no network
```

## Project structure

```
src/rami_alerts/
  rami.py      client and parsers for the tender endpoints
  extras.py    open datasets and news feeds for apartments
  collect.py   daily run and change detection
  db.py        SQLite storage
  match.py     pure matching rules
  notify.py    what each user should receive
  bot.py       Telegram commands, wizard and daily job
  messages.py  message templates     texts.py  wizard texts
tests/         tests and captured fixtures
```

## Data sources

- **Land tenders:** [Israel Land Authority tenders site](https://apps.land.gov.il/MichrazimSite/). The endpoints behind it are undocumented and may change.
- **Apartments and lottery history:** Ministry of Construction and Housing on [data.gov.il](https://data.gov.il/dataset/mechir-lamishtaken). The history dataset currently ends in January 2025.
- **News:** headlines from the real estate RSS feeds of Globes, ynet and Maariv.

Check each source's terms of use before running your own instance.

## Limitations

- Open "Dira BeHanaha" lotteries are not listed: the official site does not allow automated collection.
- Population tags describe priority or allocation. Eligibility is set by the tender booklet.
