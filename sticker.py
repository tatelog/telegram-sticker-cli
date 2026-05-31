#!/usr/bin/env python3
"""Print file_unique_id list of a Telegram sticker pack.

Usage:
    export TELEGRAM_BOT_TOKEN=<bot token from BotFather>
    python sticker.py <pack_short_name>

`<pack_short_name>` is the last part of the pack URL:
    https://t.me/addstickers/<short_name>
"""
import json
import os
import sys
import urllib.request


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python sticker.py <pack_short_name>")

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("set TELEGRAM_BOT_TOKEN env var first")

    name = sys.argv[1]
    url = f"https://api.telegram.org/bot{token}/getStickerSet?name={name}"
    data = json.loads(urllib.request.urlopen(url, timeout=20).read())

    if not data.get("ok"):
        sys.exit(f"getStickerSet failed: {data}")

    for i, s in enumerate(data["result"]["stickers"], 1):
        print(f"{i:3d}  {s.get('emoji', ''):2}  {s['file_unique_id']}")


if __name__ == "__main__":
    main()
