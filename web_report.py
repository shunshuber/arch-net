"""Web reporting method via telegram.org/support.

Uses free proxies (scraped by proxies.py) only for this method.
"""
from __future__ import annotations

import asyncio
import logging
import random
import string
import time
from typing import Awaitable, Callable

import aiohttp

import proxies

log = logging.getLogger("web_report")

SUPPORT_URL = "https://telegram.org/support"
DEFAULT_ATTEMPTS = 40
MAX_ATTEMPTS = 300
CONCURRENCY = 25
REQUEST_TIMEOUT = 15

CODES = [
    "495", "499", "812", "900", "901", "902", "903", "904", "905", "906", "908", "909",
    "910", "911", "912", "913", "914", "915", "916", "917", "918", "919", "920", "921",
    "922", "923", "924", "925", "926", "927", "928", "929", "930", "931", "932", "933",
    "934", "936", "937", "938", "939", "941", "950", "951", "952", "953", "954", "955",
    "958", "960", "961",
]
NAMES = [
    "alex", "ivan", "dima", "sergey", "mikhail", "andrey", "pavel", "nikolay", "roman",
    "maksim", "artem", "kirill", "denis", "egor", "nikita", "vlad", "oleg", "anton",
    "anna", "maria", "elena", "olga", "irina", "darya", "polina", "alina", "sofia",
]
LAST = [
    "ivanov", "petrov", "sidorov", "smirnov", "kozlov", "popov", "novikov", "morozov",
    "volkov", "sokolov", "lebedev", "kuznetsov", "makarov", "zaitsev", "pavlov",
]
DOMAINS = [
    "gmail.com", "yahoo.com", "outlook.com", "mail.ru", "yandex.ru", "rambler.ru",
    "bk.ru", "inbox.ru", "icloud.com", "hotmail.com", "proton.me",
]

SUBJECTS = {
    "spam": "Spam and unwanted messages",
    "fake": "Impersonation / fake account",
    "violence": "Violence or threats",
    "drugs": "Illegal goods or services",
    "porn": "Illegal adult content",
    "personal": "Personal data violation",
    "copyright": "Copyright infringement",
    "other": "Abuse report",
}

REASON_TEXT = {
    "spam": "spam and unsolicited advertising",
    "fake": "impersonation, fraud or fake identity",
    "violence": "threats or violence",
    "drugs": "illegal goods or drug-related activity",
    "porn": "illegal adult content",
    "personal": "sharing private personal data without consent",
    "copyright": "copyright infringement",
    "other": "terms of service violations",
}


def response_verdict(status: int, body: str) -> tuple[bool, str]:
    """Classify the support response without treating every 200 as success."""
    if status != 200:
        return False, f"http {status}"
    lowered = body.lower()
    if any(marker in lowered for marker in (
        "thank you", "message sent", "request submitted", "successfully sent",
    )):
        return True, "ok"
    # A redirect or a success document may omit a fixed phrase. It must still
    # stop looking like the untouched support form; otherwise a captcha/error
    # page was previously counted as a successful complaint.
    if "support_form" not in lowered \
            and 'name="message"' not in lowered \
            and "support_problem" not in lowered:
        return True, "ok"
    return False, "support form returned without confirmation"


def _rand_email() -> str:
    name = random.choice(NAMES)
    last = random.choice(LAST)
    num = random.randint(1960, 2005)
    suf = "".join(random.choices(string.ascii_lowercase + string.digits, k=random.randint(0, 4)))
    return f"{name}.{last}{num}{suf}@{random.choice(DOMAINS)}"


def _rand_phone() -> str:
    code = random.choice(CODES)
    return f"+7{code}{random.randint(1000000, 9999999)}"


def _message(target: str, reason: str, note: str) -> str:
    reason_text = REASON_TEXT.get(reason, REASON_TEXT["other"])
    parts = [
        "Hello Telegram Support Team,",
        "",
        f"I would like to report a Telegram account/channel/group for {reason_text}.",
        f"Target: {target}",
    ]
    if note:
        parts += ["", f"Details: {note[:900]}"]
    parts += [
        "",
        "This content appears to violate Telegram Terms of Service. Please review this report and take appropriate action.",
        "",
        "Thank you.",
    ]
    return "\n".join(parts)


async def _send_one(
    session: aiohttp.ClientSession,
    proxy: str | None,
    target: str,
    reason: str,
    note: str,
    idx: int,
) -> tuple[bool, str]:
    payload = {
        "subject": SUBJECTS.get(reason, SUBJECTS["other"]),
        "message": _message(target, reason, note),
        "email": _rand_email(),
        "phone": _rand_phone(),
    }
    headers = {
        "User-Agent": random.choice([
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
        ]),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
        "Origin": "https://telegram.org",
        "Referer": "https://telegram.org/support",
    }
    try:
        async with session.post(
            SUPPORT_URL,
            data=payload,
            headers=headers,
            proxy=proxy,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            allow_redirects=True,
        ) as resp:
            body = await resp.text(errors="ignore")
            return response_verdict(resp.status, body)
    except Exception as e:
        return False, type(e).__name__


async def run(
    target: str,
    reason: str,
    note: str = "",
    attempts: int = DEFAULT_ATTEMPTS,
    on_step: Callable[[int, int, dict], Awaitable[None]] | None = None,
) -> dict:
    started = time.time()

    try:
        proxy_pool = await proxies.get_pool()
    except Exception:
        log.exception("proxy pool fetch failed")
        proxy_pool = []
    live = [p for p in proxy_pool if p]

    # Use at most the requested number of working proxies.  The caller's
    # attempt budget must not silently expand to the full live pool.
    if not live:
        return {
            "ok": 0,
            "failed": 0,
            "total": 0,
            "entries": [{"name": "proxy-scan", "ok": False, "error": "no working proxies found"}],
            "elapsed": round(time.time() - started, 1),
            "proxies": 0,
        }
    attempts = max(1, min(int(attempts or 1), MAX_ATTEMPTS, len(live)))

    results: list[dict] = []
    sem = asyncio.Semaphore(CONCURRENCY)
    connector = aiohttp.TCPConnector(ssl=False, limit=CONCURRENCY)
    cursor = 0

    def next_proxy() -> str | None:
        nonlocal cursor
        if not live:
            return None
        p = live[cursor % len(live)]
        cursor += 1
        return p

    async with aiohttp.ClientSession(connector=connector) as session:
        async def one(i: int) -> None:
            async with sem:
                proxy = next_proxy()
                ok, err = await _send_one(session, proxy, target, reason, note, i)
                # one retry on transient/proxy failure with a different proxy
                if not ok and live:
                    err_l = (err or "").lower()
                    if any(x in err_l for x in ("proxy", "timeout", "connect", "disconnect", "reset", "refused", "serverdisconnected")):
                        proxy2 = next_proxy()
                        if proxy2 and proxy2 != proxy:
                            ok2, err2 = await _send_one(session, proxy2, target, reason, note, i)
                            if ok2:
                                ok, err = ok2, err2
                entry = {"name": f"web-{i+1}", "ok": ok, "error": err if not ok else "", "proxy": proxy or "direct"}
                results.append(entry)
                if on_step:
                    try:
                        await on_step(len(results), attempts, {"ok": ok, "error": err})
                    except Exception:
                        pass

        await asyncio.gather(*[one(i) for i in range(attempts)], return_exceptions=True)

    ok_count = sum(1 for r in results if r.get("ok"))
    fail_count = len(results) - ok_count
    return {
        "ok": ok_count,
        "failed": fail_count,
        "total": len(results),
        "entries": results,
        "elapsed": round(time.time() - started, 1),
        "proxies": len(live),
    }
