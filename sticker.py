#!/usr/bin/env python3
"""sticker.py — Send Telegram stickers from CLI / hooks / AI agents.

Why this exists
---------------
Official Telegram MCP servers / SDKs typically expose reply/react/edit_message
but not sendSticker. This tiny CLI fills the gap with the raw Bot API and
keeps the whole pipeline (token resolution, pack data, cache) explicit and
hackable.

Why two ID types matter
-----------------------
Telegram stickers have two identifiers:

- ``file_unique_id`` — STABLE per sticker. Never rotates. Safe to store.
- ``file_id``        — REQUIRED by /sendSticker. Rotates over time.

If you only store ``file_id``, your stickers eventually stop working. This
script stores ``file_unique_id`` (in ``sticker_packs.json``) and resolves to
``file_id`` at send-time via ``getStickerSet``, cached in
``sticker_cache.json``. On send failure (likely rotation) it refreshes the
cache once and retries.

Configuration
-------------
Bot token resolution is pluggable. In order:

1. ``TELEGRAM_BOT_TOKEN`` env var (simplest).
2. ``token_source`` block in ``sticker_packs.json`` — runs an arbitrary
   shell command and uses its stdout as the token. Lets you plug in any
   secret manager (Bitwarden, 1Password, AWS Secrets Manager, gopass,
   macOS Keychain, custom script, …) without baking knowledge of any one
   of them into the script.

See ``sticker_packs.example.json`` for ``token_source`` examples.

Usage
-----
    python sticker.py send <chat_id> <tag> [--pack <name>]
    python sticker.py list [--pack <name>]
    python sticker.py refresh [--pack <name>]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKS_PATH = ROOT / "sticker_packs.json"
CACHE_PATH = ROOT / "sticker_cache.json"
API = "https://api.telegram.org/bot{token}/{method}"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def load_token() -> str:
    """Resolve the bot token from env var or a configured ``token_source``."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return token

    # Fall back to token_source defined in sticker_packs.json
    try:
        packs = load_packs()
    except SystemExit:
        packs = None
    src = (packs or {}).get("token_source")
    if src:
        return _resolve_token_source(src)

    raise SystemExit(
        "Bot token not resolved.\n"
        "Either:\n"
        "  1. Export TELEGRAM_BOT_TOKEN env var, or\n"
        "  2. Add a `token_source` block to sticker_packs.json "
        "(see sticker_packs.example.json / README)."
    )


def _resolve_token_source(src: dict) -> str:
    """Run a configured token source. Supported types: ``command``, ``env``."""
    kind = src.get("type", "")

    if kind == "env":
        name = src.get("name", "TELEGRAM_BOT_TOKEN")
        token = os.environ.get(name, "").strip()
        if not token:
            raise SystemExit(f"token_source env var '{name}' is empty")
        return token

    if kind == "command":
        cmd = src.get("command", "")
        if not cmd:
            raise SystemExit("token_source.command is empty")
        try:
            r = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=15,
            )
        except subprocess.TimeoutExpired:
            raise SystemExit(f"token_source command timed out: {cmd[:80]}")
        if r.returncode != 0:
            raise SystemExit(
                f"token_source command failed (exit {r.returncode}): "
                f"{(r.stderr or '').strip()[:200]}"
            )
        token = (r.stdout or "").strip()
        if not token:
            raise SystemExit("token_source command returned empty stdout")
        return token

    raise SystemExit(f"unknown token_source.type: {kind!r}")


def load_packs() -> dict:
    if not PACKS_PATH.exists():
        raise SystemExit(
            f"{PACKS_PATH.name} not found.\n"
            f"Copy sticker_packs.example.json -> {PACKS_PATH.name} "
            "and fill in your pack data."
        )
    return json.loads(PACKS_PATH.read_text(encoding="utf-8"))


def pick_pack(packs: dict, name: str | None) -> tuple[str, dict]:
    key = name or packs.get("default_pack")
    if not key or key not in packs.get("packs", {}):
        available = list(packs.get("packs", {}).keys())
        raise SystemExit(f"Pack '{key}' not found. Available: {available}")
    return key, packs["packs"][key]


def resolve_tag(pack: dict, tag: str) -> str | None:
    """tag -> file_unique_id, falling back via ``fallback`` aliases."""
    tags = pack.get("tags", {})
    if tag in tags:
        return tags[tag]
    alt = pack.get("fallback", {}).get(tag)
    if alt and alt in tags:
        return tags[alt]
    return None


# ---------------------------------------------------------------------------
# Cache (file_unique_id -> file_id) per pack
# ---------------------------------------------------------------------------

def load_cache() -> dict:
    if CACHE_PATH.exists():
        try:
            return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_cache(cache: dict) -> None:
    CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Telegram Bot API
# ---------------------------------------------------------------------------

def api_get(method: str, params: dict | None = None) -> dict:
    url = API.format(token=load_token(), method=method)
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read())


def api_post(method: str, data: dict) -> dict:
    url = API.format(token=load_token(), method=method)
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def refresh_pack(pack_short_name: str) -> dict:
    """Pull the whole pack via getStickerSet, rebuild the local map."""
    r = api_get("getStickerSet", {"name": pack_short_name})
    if not r.get("ok"):
        raise SystemExit(f"getStickerSet failed: {r}")
    cache = load_cache()
    cache[pack_short_name] = {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "stickers": {
            s["file_unique_id"]: s["file_id"] for s in r["result"]["stickers"]
        },
    }
    save_cache(cache)
    return cache[pack_short_name]


def file_id_for(pack_short_name: str, file_unique_id: str) -> str | None:
    cache = load_cache()
    entry = cache.get(pack_short_name, {}).get("stickers", {}).get(file_unique_id)
    if entry:
        return entry
    entry = refresh_pack(pack_short_name)
    return entry["stickers"].get(file_unique_id)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_send(args: argparse.Namespace) -> None:
    packs = load_packs()
    pack_key, pack = pick_pack(packs, args.pack)
    pack_short_name = pack["pack_name"]

    unique_id = resolve_tag(pack, args.tag)
    if not unique_id:
        print(json.dumps({
            "error": f"unknown tag '{args.tag}' in pack '{pack_key}'",
            "available_tags": sorted(pack.get("tags", {}).keys()),
        }, ensure_ascii=False))
        sys.exit(2)

    file_id = file_id_for(pack_short_name, unique_id)
    if not file_id:
        print(json.dumps({"error": f"file_id not resolved for {unique_id}"},
                         ensure_ascii=False))
        sys.exit(3)

    try:
        r = api_post("sendSticker", {"chat_id": args.chat_id, "sticker": file_id})
    except urllib.error.HTTPError:
        # file_id may have rotated — refresh once and retry
        refresh_pack(pack_short_name)
        file_id = file_id_for(pack_short_name, unique_id)
        if not file_id:
            print(json.dumps({"error": "refresh failed too"},
                             ensure_ascii=False))
            sys.exit(3)
        r = api_post("sendSticker", {"chat_id": args.chat_id, "sticker": file_id})

    if r.get("ok"):
        print(json.dumps({
            "ok": True,
            "pack": pack_key,
            "tag": args.tag,
            "chat_id": args.chat_id,
            "message_id": r["result"].get("message_id"),
        }, ensure_ascii=False))
    else:
        print(json.dumps({"ok": False, "result": r}, ensure_ascii=False))
        sys.exit(4)


def cmd_list(args: argparse.Namespace) -> None:
    packs = load_packs()
    pack_key, pack = pick_pack(packs, args.pack)
    print(json.dumps({
        "pack": pack_key,
        "pack_short_name": pack["pack_name"],
        "tags": sorted(pack.get("tags", {}).keys()),
        "fallback": pack.get("fallback", {}),
    }, ensure_ascii=False, indent=2))


def cmd_refresh(args: argparse.Namespace) -> None:
    packs = load_packs()
    pack_key, pack = pick_pack(packs, args.pack)
    entry = refresh_pack(pack["pack_name"])
    print(json.dumps({
        "ok": True,
        "pack": pack_key,
        "count": len(entry["stickers"]),
        "fetched_at": entry["fetched_at"],
    }, ensure_ascii=False))


def cmd_inspect(args: argparse.Namespace) -> None:
    """One-shot getStickerSet for a pack short_name.

    Useful when you've just created a pack and want to enumerate its
    file_unique_id values to build sticker_packs.json — no config required
    beyond a resolvable token.
    """
    r = api_get("getStickerSet", {"name": args.pack_short_name})
    if not r.get("ok"):
        raise SystemExit(f"getStickerSet failed: {r}")
    out = [
        {
            "i": i + 1,
            "emoji": s.get("emoji", ""),
            "file_unique_id": s["file_unique_id"],
        }
        for i, s in enumerate(r["result"]["stickers"])
    ]
    print(json.dumps({
        "pack_short_name": args.pack_short_name,
        "count": len(out),
        "stickers": out,
    }, ensure_ascii=False, indent=2))


def main() -> None:
    p = argparse.ArgumentParser(
        prog="sticker",
        description="Send Telegram stickers from CLI / hooks / AI agents.",
    )
    sub = p.add_subparsers(dest="action", required=True)

    p_send = sub.add_parser("send", help="Send a sticker by tag")
    p_send.add_argument("chat_id")
    p_send.add_argument("tag")
    p_send.add_argument("--pack",
                        help="Pack key from sticker_packs.json (default: default_pack)")
    p_send.set_defaults(func=cmd_send)

    p_list = sub.add_parser("list", help="List available tags for a pack")
    p_list.add_argument("--pack")
    p_list.set_defaults(func=cmd_list)

    p_refresh = sub.add_parser("refresh", help="Refresh getStickerSet cache for a pack")
    p_refresh.add_argument("--pack")
    p_refresh.set_defaults(func=cmd_refresh)

    p_inspect = sub.add_parser(
        "inspect",
        help="List file_unique_ids for a pack by short_name (no config required)",
    )
    p_inspect.add_argument("pack_short_name")
    p_inspect.set_defaults(func=cmd_inspect)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
