"""Command line entry point: `rami-alerts run` or `rami-alerts collect`."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path


def load_env(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.strip().partition("=")
        if separator and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class HideToken(logging.Formatter):
    """Removes the bot token from every log line, including tracebacks from the library."""

    def __init__(self, token: str):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.token = token

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace(self.token, "<token>")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="rami-alerts", description=__doc__)
    parser.add_argument("command", choices=("run", "collect"))
    args = parser.parse_args(argv)

    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        level=logging.INFO)
    # httpx logs full request URLs at INFO, and Telegram URLs contain the bot token.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    load_env()
    db_path = Path(os.environ.get("RAMI_DB", "rami_alerts.db"))

    if args.command == "collect":
        from .bot import refresh

        refresh(db_path)
        return
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        parser.error("TELEGRAM_BOT_TOKEN is not set (see .env.example)")
    for handler in logging.getLogger().handlers:
        handler.setFormatter(HideToken(token))
    from telegram.error import InvalidToken

    from .bot import build_app

    try:
        build_app(token, db_path).run_polling()
    except InvalidToken:
        # The library's message contains the token, so do not let it reach the logs.
        raise SystemExit("Telegram rejected TELEGRAM_BOT_TOKEN") from None


if __name__ == "__main__":
    main()
