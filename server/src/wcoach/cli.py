"""Command line: run the service, or print a pairing link without Telegram."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from wcoach import config


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wcoach")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run", help="run the writing coach service")
    run_p.add_argument("--mock", action="store_true", help="use canned model replies (no API calls)")
    sub.add_parser("pair-link", help="print a one-time pairing link for the tablet")
    args = parser.parse_args(argv)

    setup_logging()
    try:
        s = config.load()
    except config.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.cmd == "run":
        from wcoach.app import run
        try:
            asyncio.run(run(s, mock=args.mock))
        except KeyboardInterrupt:
            pass
        return 0
    if args.cmd == "pair-link":
        from wcoach.auth import Auth
        from wcoach.store import Store
        from wcoach.writing import utcnow
        store = Store(s.data_dir / "wcoach.db")
        code = Auth(store, s.ipad_ips).new_pair_code(utcnow())
        print(f"{s.server_url.rstrip('/')}/pair?code={code}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
