# language: Python 3.11, file: dm_support.py
"""Free DM method: send an appeal / complaint text to a Telegram peer from every
session in the pool (default @Telegram support account). Telethon, no proxies,
no paid services."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time

from telethon.errors import FloodWaitError

import report

log = logging.getLogger("dm_support")

DEFAULT_TARGET = "@Telegram"
DEFAULT_TEXT = (
    "Hello, Telegram Support team. My channel has been subjected to restrictions "
    "by mistake, even though it contains no inappropriate content. I kindly ask "
    "you to review it and lift the restrictions. Thank you for your assistance."
)


async def _one(pool: report.SessionPool, name: str, index: int, peer_ref: str,
               variants: list[str], default_text: str) -> dict:
    client = pool.client(name)
    text = variants[index % len(variants)] if variants else default_text
    entry = {"name": name, "ok": False, "error": ""}
    try:
        await client.connect()
        try:
            peer = await report._peer(client, peer_ref)
            await client.send_message(peer, text)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
        entry["ok"] = True
    except FloodWaitError as exc:
        entry["error"] = f"пауза {exc.seconds}с"
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        entry["error"] = detail[:160]
        log.warning("dm %s failed: %s", name, exc)
    return entry


async def run(pool: report.SessionPool, target: str = DEFAULT_TARGET,
              text: str = "", on_step=None, concurrency: int | None = None) -> dict:
    names = pool.names()
    result = {"total": len(names), "ok": 0, "failed": 0, "errors": [], "entries": []}
    if not names:
        return result
    peer_ref = report.normalise(target or DEFAULT_TARGET) or "telegram"
    raw = (text or "").strip()
    variants = [c.strip()[:3900] for c in re.split(r"\n\s*-{3,}\s*\n", raw) if c.strip()]
    default_text = DEFAULT_TEXT
    if concurrency is None:
        try:
            concurrency = int(os.getenv("REPORT_CONCURRENCY", "16") or 16)
        except ValueError:
            concurrency = 16
    sem = asyncio.Semaphore(max(1, min(concurrency, len(names))))
    done = 0
    started = time.time()

    async def worker(index: int, name: str) -> None:
        nonlocal done
        async with sem:
            entry = await _one(pool, name, index, peer_ref, variants, default_text)
        result["entries"].append(entry)
        if entry["ok"]:
            result["ok"] += 1
        else:
            result["failed"] += 1
            result["errors"].append(f"{name}: {entry['error']}")
        done += 1
        if on_step is not None:
            await on_step(done, result["total"], result)

    await asyncio.gather(*(worker(i, n) for i, n in enumerate(names)))
    result["elapsed"] = round(time.time() - started, 1)
    return result
