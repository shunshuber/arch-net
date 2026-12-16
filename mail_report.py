# language: Python 3.11, file: mail_report.py
"""Free email complaint method: send reports to Telegram abuse/support email
through SMTP accounts configured in .env.

SMTP_ACCOUNTS format (semicolon or newline separated):
    user1@gmail.com:app_password_1; user2@mail.ru:app_password_2

Hosts for common free providers are inferred from the address; override with
SMTP_HOST / SMTP_PORT if needed. No paid services involved.
"""
from __future__ import annotations

import asyncio
import logging
import os
import smtplib
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

log = logging.getLogger("mail_report")

DEFAULT_TO = "abuse@telegram.org"
SUPPORT_TO = "support@telegram.org"

HOSTS: dict[str, tuple[str, int, str]] = {
    "gmail.com": ("smtp.gmail.com", 465, "ssl"),
    "googlemail.com": ("smtp.gmail.com", 465, "ssl"),
    "outlook.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "hotmail.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "live.com": ("smtp-mail.outlook.com", 587, "starttls"),
    "yahoo.com": ("smtp.mail.yahoo.com", 465, "ssl"),
    "icloud.com": ("smtp.mail.me.com", 587, "starttls"),
    "me.com": ("smtp.mail.me.com", 587, "starttls"),
    "mail.ru": ("smtp.mail.ru", 465, "ssl"),
    "bk.ru": ("smtp.mail.ru", 465, "ssl"),
    "inbox.ru": ("smtp.mail.ru", 465, "ssl"),
    "list.ru": ("smtp.mail.ru", 465, "ssl"),
    "yandex.ru": ("smtp.yandex.com", 465, "ssl"),
    "yandex.com": ("smtp.yandex.com", 465, "ssl"),
    "rambler.ru": ("smtp.rambler.ru", 465, "ssl"),
    "proton.me": ("127.0.0.1", 1025, "plain"),
    "protonmail.com": ("127.0.0.1", 1025, "plain"),
}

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


def accounts() -> list[tuple[str, str]]:
    raw = os.getenv("SMTP_ACCOUNTS", "").strip()
    out: list[tuple[str, str]] = []
    for chunk in raw.replace("\n", ";").split(";"):
        chunk = chunk.strip()
        if not chunk or ":" not in chunk:
            continue
        email_, password = chunk.split(":", 1)
        email_, password = email_.strip(), password.strip()
        if "@" in email_ and password:
            out.append((email_, password))
    return list(dict.fromkeys(out))


def _smtp_config(email_: str) -> tuple[str, int, str]:
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "0") or 0)
    domain = email_.rsplit("@", 1)[-1].lower()
    if host:
        return host, port or 465, os.getenv("SMTP_MODE", "ssl").strip().lower()
    return HOSTS.get(domain, ("smtp." + domain, 465, "ssl"))


def build_message(sender: str, target: str, reason: str, note: str,
                  to: str = DEFAULT_TO) -> EmailMessage:
    reason_key = reason if reason in SUBJECTS else "other"
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = SUBJECTS[reason_key]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    parts = [
        "Hello Telegram Support Team,",
        "",
        f"I would like to report a Telegram account/channel/group for "
        f"{REASON_TEXT[reason_key]}.",
        f"Target: {target}",
    ]
    if note:
        parts += ["", f"Details: {note[:900]}"]
    parts += [
        "",
        "This content appears to violate Telegram Terms of Service. "
        "Please review this report and take appropriate action.",
        "",
        "Thank you.",
    ]
    msg.set_content("\n".join(parts))
    return msg


def _send_sync(sender: str, password: str, msg: EmailMessage) -> tuple[bool, str]:
    host, port, mode = _smtp_config(sender)
    try:
        if mode == "ssl":
            with smtplib.SMTP_SSL(host, port, timeout=25) as smtp:
                smtp.login(sender, password)
                smtp.send_message(msg)
        elif mode == "starttls":
            with smtplib.SMTP(host, port, timeout=25) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(sender, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=25) as smtp:
                smtp.send_message(msg)
        return True, "ok"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"[:160]


async def run(target: str, reason: str = "spam", note: str = "",
              to: str = "", on_step=None) -> dict:
    started = time.time()
    accs = accounts()
    result = {"total": len(accs), "ok": 0, "failed": 0, "errors": [], "entries": []}
    if not accs:
        result["entries"].append({
            "name": "smtp", "ok": False,
            "error": "SMTP_ACCOUNTS не настроен в .env (email:app_password; ...)",
        })
        result["failed"] = 1
        result["elapsed"] = round(time.time() - started, 1)
        return result
    recipient = (to or "").strip() or DEFAULT_TO
    sem = asyncio.Semaphore(min(4, len(accs)))
    done = 0

    async def worker(index: int, sender: str, password: str) -> None:
        nonlocal done
        async with sem:
            msg = build_message(sender, target, reason, note, recipient)
            ok, err = await asyncio.to_thread(_send_sync, sender, password, msg)
        entry = {"name": sender, "ok": ok, "error": "" if ok else err}
        result["entries"].append(entry)
        if ok:
            result["ok"] += 1
        else:
            result["failed"] += 1
            result["errors"].append(f"{sender}: {err}")
        done += 1
        if on_step is not None:
            await on_step(done, result["total"], result)

    await asyncio.gather(*(worker(i, a, p) for i, (a, p) in enumerate(accs, 1)))
    result["elapsed"] = round(time.time() - started, 1)
    return result
