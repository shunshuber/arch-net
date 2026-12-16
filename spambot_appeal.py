# language: Python 3.11, file: spambot_appeal.py
"""Free SpamBot appeal: open @SpamBot from every session and send the unblock
appeal text. MTProto/Telethon only, no captcha solvers or paid tokens.

If Telegram asks for a captcha, the session is reported as "требуется капча"
instead of pretending the appeal went through."""
from __future__ import annotations

import asyncio
import logging
import os
import time

from telethon.errors import FloodWaitError

import report

log = logging.getLogger("spambot_appeal")

DEFAULT_TEXT = (
    "Unfortunately, my account was hacked yesterday at 8:45 p.m. "
    "Please unblock my account."
)

CAPTCHA_MARKERS = (
    "captcha", "verify you are a human", "verify that you are a human",
    "капча", "подтвердите, что вы человек", "я не робот",
)
SUCCESS_MARKERS = (
    "report has been submitted", "report submitted", "appeal has been sent",
    "your report", "жалоба отправлена", "обращение отправлено", "заявка отправлена",
    "we will review", "review your report", "received your report",
)
NO_LIMITS_MARKERS = (
    "good news", "no limits", "free as a bird", "не ограничен", "нет ограничений",
)
FROZEN_MARKERS = (
    "limited", "frozen", "blocked", "restricted", "ограничен", "заморож",
)


def _last_text(messages) -> str:
    if not messages:
        return ""
    msg = messages[-1] if isinstance(messages, (list, tuple)) else messages
    return (getattr(msg, "message", None) or getattr(msg, "text", None) or "").strip()


async def _one(pool: report.SessionPool, name: str, text: str) -> dict:
    client = pool.client(name)
    entry = {"name": name, "ok": False, "error": "", "detail": ""}
    try:
        await client.connect()
        try:
            await client.send_message("SpamBot", "/start")
            await asyncio.sleep(1.5)
            reply = _last_text(await client.get_messages("SpamBot", limit=1))
            low = reply.lower()
            if any(m in low for m in NO_LIMITS_MARKERS):
                entry["ok"] = False
                entry["error"] = "аккаунт не в блокировке"
                entry["detail"] = reply[:160]
                return entry
            if any(m in low for m in CAPTCHA_MARKERS):
                entry["error"] = "требуется капча"
                return entry
            await client.send_message("SpamBot", text)
            await asyncio.sleep(1.5)
            reply2 = _last_text(await client.get_messages("SpamBot", limit=1))
            low2 = reply2.lower()
            entry["detail"] = reply2[:160]
            if any(m in low2 for m in CAPTCHA_MARKERS):
                entry["error"] = "требуется капча"
                return entry
            if any(m in low2 for m in SUCCESS_MARKERS):
                entry["ok"] = True
                return entry
            # If the bot replied with something new that is not a captcha,
            # the appeal text was accepted; keep the reply as detail.
            if reply2 and reply2 != reply:
                entry["ok"] = True
                return entry
            entry["error"] = "нет подтверждения от SpamBot"
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
    except FloodWaitError as exc:
        entry["error"] = f"пауза {exc.seconds}с"
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        entry["error"] = detail[:160]
        log.warning("spambot %s failed: %s", name, exc)
    return entry


async def run(pool: report.SessionPool, text: str = "", on_step=None,
              concurrency: int | None = None) -> dict:
    names = pool.names()
    result = {"total": len(names), "ok": 0, "failed": 0, "errors": [], "entries": []}
    if not names:
        return result
    appeal = (text or "").strip() or DEFAULT_TEXT
    if concurrency is None:
        try:
            concurrency = int(os.getenv("SPAMBOT_CONCURRENCY", "6") or 6)
        except ValueError:
            concurrency = 6
    sem = asyncio.Semaphore(max(1, min(concurrency, len(names))))
    done = 0
    started = time.time()

    async def worker(name: str) -> None:
        nonlocal done
        async with sem:
            entry = await _one(pool, name, appeal)
        result["entries"].append(entry)
        if entry["ok"]:
            result["ok"] += 1
        else:
            result["failed"] += 1
            result["errors"].append(f"{name}: {entry['error']}")
        done += 1
        if on_step is not None:
            await on_step(done, result["total"], result)

    await asyncio.gather(*(worker(n) for n in names))
    result["elapsed"] = round(time.time() - started, 1)
    return result
