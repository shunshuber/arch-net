# language: Python 3.11, file: report.py
"""ARCH NET — Pyrogram (MTProto) reporting engine.

Every *.session file in sessions/ is a logged-in user account in Pyrogram v2
SQLite format. The pool runs each account once per invocation, in parallel
with a semaphore (REPORT_CONCURRENCY, default 16): resolve the target, then
send account.ReportPeer (or messages.Report for a single post) with the
chosen reason.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from html import unescape
from pathlib import Path

try:
    import aiohttp
except ImportError:  # optional on iOS / a-Shell
    aiohttp = None

from pyrogram import Client
from pyrogram.errors import FloodWait
from pyrogram.raw import functions, types

import complaint

log = logging.getLogger("report")

REASON_LABELS: dict[str, str] = {
    "spam": "Реклама",
    "fake": "Обман",
    "violence": "Насилие",
    "drugs": "Наркотики",
    "porn": "Взрослый контент",
    "personal": "Персональные данные",
    "copyright": "Авторские права",
    "other": "Другое",
}

_REASON_CLASSES: dict[str, str] = {
    "spam": "InputReportReasonSpam",
    "fake": "InputReportReasonFake",
    "violence": "InputReportReasonViolence",
    "drugs": "InputReportReasonIllegalDrugs",
    "porn": "InputReportReasonPornography",
    "personal": "InputReportReasonPersonalDetails",
    "copyright": "InputReportReasonCopyright",
    "other": "InputReportReasonOther",
}

# a specific comment carries more weight in moderation than an empty one
REASON_NOTES: dict[str, str] = {
    "spam": "Массовая рассылка рекламы без согласия получателей.",
    "fake": "Аккаунт выдаёт себя за другого человека или организацию.",
    "violence": "Публикация материалов, призывающих к насилию.",
    "drugs": "Распространение запрещённых веществ.",
    "porn": "Материалы для взрослых в открытом доступе.",
    "personal": "Публикация личных данных без согласия.",
    "copyright": "Использование чужого контента без разрешения.",
    "other": "Нарушение правил платформы.",
}


def reason_for(key: str):
    cls = getattr(types, _REASON_CLASSES.get(key, "InputReportReasonOther"),
                  types.InputReportReasonOther)
    return cls()


def flood_seconds(exc: FloodWait) -> int:
    value = getattr(exc, "seconds", None)
    if value is None:
        value = getattr(exc, "value", 0) or 0
    return int(value)


_SCHEME = re.compile(r"^(?:https?|tg)://", re.I)
_HOST = re.compile(r"^(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/", re.I)
_DOMAIN = re.compile(r"[?&]domain=([A-Za-z0-9_]+)", re.I)


def normalise(target: str) -> str:
    """One bare reference from any spelling a user is likely to paste."""
    value = (target or "").strip()
    if value.lower().startswith("tg://resolve"):
        found = _DOMAIN.search(value)
        if found:
            value = found.group(1)
    value = _SCHEME.sub("", value)
    value = _HOST.sub("", value)
    value = value.split("?")[0].split("#")[0].strip().strip("/")
    value = value.lstrip("@")
    if value.lower().startswith("s/"):
        value = value[2:]
    return value.lower()


def message_reference(target: str) -> tuple[str, int] | None:
    """Return (chat reference, message id) from a Telegram message link."""
    value = normalise(target)
    parts = value.split("/")
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0], int(parts[1])
    # Private/supergroup links: t.me/c/<internal-id>/<message-id>
    if len(parts) == 3 and parts[0] == "c" and all(p.isdigit() for p in parts[1:]):
        return f"-100{parts[1]}", int(parts[2])
    return None


def kind_for_target(kind: str, target: str) -> str:
    """A link carrying a message id is a message report, whatever was chosen."""
    if kind in ("message", "web", "au"):
        return kind
    if message_reference(target) is not None:
        return "message"
    return kind


class SessionPool:
    def __init__(self, directory: Path, api_id: int, api_hash: str) -> None:
        self.directory = directory
        self._api_id = api_id
        self._api_hash = api_hash

    def names(self) -> list[str]:
        if not self.directory.exists():
            return []
        return sorted(path.stem for path in self.directory.glob("*.session")
                      if path.is_file())

    def count(self) -> int:
        return len(self.names())

    def client(self, name: str) -> Client:
        return Client(
            name,
            api_id=self._api_id,
            api_hash=self._api_hash,
            workdir=str(self.directory),
            no_updates=True,
            sleep_threshold=0,
            workers=1,
            device_model="Desktop",
            system_version="Windows 10",
            app_version="5.16.5 x64",
            lang_code="en",
        )


async def _peer(client: Client, ref: str):
    """InputPeer for a username, a numeric id or a link."""
    try:
        return await client.resolve_peer(ref)
    except Exception:
        if re.fullmatch(r"-?\d+", ref):
            return await client.resolve_peer(int(ref))
        raise


async def _one_message(client: Client, chat_ref: str, msg_id: int):
    msg = await client.get_messages(chat_ref, message_ids=msg_id)
    if isinstance(msg, list):
        msg = msg[0] if msg else None
    return msg


def _preview_label(value) -> str:
    username = getattr(value, "username", None)
    if username:
        return f"@{username}"
    return (getattr(value, "title", None)
            or getattr(value, "first_name", None)
            or getattr(value, "last_name", None)
            or str(getattr(value, "id", "")))


async def preview_target(pool: SessionPool, kind: str, target: str) -> dict:
    """Resolve one target for the confirmation screen without reporting it."""
    resolved_kind = kind_for_target(kind, target)
    preview = {
        "target": str(target or "")[:500],
        "kind": resolved_kind,
        "status": "syntax",
        "title": normalise(target),
        "owner": "—",
        "content": "",
        "created_at": None,
        "last_active": None,
        "views": None,
        "forwards": None,
        "members_count": None,
        "is_bot": False,
        "entity_id": None,
    }
    if resolved_kind in ("web", "au"):
        return preview
    names = pool.names()
    if not names:
        return preview
    try:
        client = pool.client(names[0])
        await client.connect()
        try:
            if resolved_kind == "message":
                reference = message_reference(target)
                if reference is None:
                    preview["status"] = "missing"
                    return preview
                chat_ref, msg_id = reference
                msg = await _one_message(client, chat_ref, msg_id)
                if msg is None:
                    preview["status"] = "missing"
                    return preview
                chat = await client.get_chat(chat_ref)
                preview["title"] = _preview_label(chat) if chat else chat_ref
                sender = getattr(msg, "from_user", None) or getattr(msg, "sender_chat", None)
                preview["owner"] = _preview_label(sender) if sender else "—"
                preview["content"] = (msg.text or msg.caption or "")[:4000]
                preview["created_at"] = getattr(msg, "date", None)
                preview["views"] = getattr(msg, "views", None)
                preview["forwards"] = getattr(msg, "forwards", None)
                preview["entity_id"] = getattr(chat, "id", None) if chat else None
            else:
                chat = await client.get_chat(normalise(target))
                preview["title"] = _preview_label(chat)
                preview["owner"] = _preview_label(chat)
                preview["created_at"] = getattr(chat, "date", None)
                preview["is_bot"] = bool(getattr(chat, "is_bot", False))
                preview["entity_id"] = getattr(chat, "id", None)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
        preview["status"] = "ok"
    except Exception as exc:
        log.info("target preview failed for %r: %s", target, type(exc).__name__)
        preview["status"] = "unavailable"
    return preview


# messages.report works in two/three steps. With an empty option the server
# returns a menu of MessageReportOption objects; option is an opaque token from
# that menu, not a literal reason name.
_REASON_EXACT: dict[str, tuple[str, ...]] = {
    "spam": ("spam", "спам"),
    "fake": ("scam or fraud", "мошенничество", "обман"),
    "violence": ("violence", "насилие"),
    "drugs": ("illegal goods and services", "незаконные товары и услуги", "наркотики"),
    "porn": ("illegal adult content", "порнография", "взрослый контент"),
    "personal": ("personal data", "персональные данные"),
    "copyright": ("copyright", "авторское право"),
    "other": ("other", "другое"),
}

_REASON_HINTS: dict[str, tuple[str, ...]] = {
    "spam": ("спам", "реклам", "spam", "advert"),
    "fake": ("обман", "мошен", "fraud", "scam"),
    "violence": ("насили", "violence"),
    "drugs": ("наркот", "drug", "незаконн", "товары и услуги", "goods and services"),
    "porn": ("порнограф", "взросл", "adult content", "porn", "18+"),
    "personal": ("персональн", "личн", "personal", "privacy"),
    "copyright": ("авторск", "copyright"),
    "other": ("другое", "other"),
}

_MENU_SKIP = ("report by report id", "по id", "report id")


def _pick_option(result, reason_key: str) -> bytes | None:
    options = [item for item in (getattr(result, "options", None) or [])
               if not any(skip in (item.text or "").lower() for skip in _MENU_SKIP)]
    if not options:
        return None

    def find(hints, exact: bool):
        for hint in hints:
            for item in options:
                text = (item.text or "").lower()
                if (text == hint) if exact else (hint in text):
                    return item.option
        return None

    chosen = find(_REASON_EXACT.get(reason_key, ()), True)
    if chosen is None:
        chosen = find(_REASON_HINTS.get(reason_key, ()), False)
    if chosen is None:
        chosen = find(_REASON_EXACT["other"] + ("i don't like it", "мне не нравится"), True)
    return chosen


async def _report_message(client: Client, peer, msg_id: int,
                          reason_key: str, note: str) -> None:
    """Walk the server's reason menu until it accepts the report."""
    async def call(option: bytes, message: str):
        return await client.invoke(functions.messages.Report(
            peer=peer, id=[msg_id], option=option, message=message))

    result = await call(b"", "")
    seen: set[bytes] = set()
    for _ in range(6):
        if isinstance(result, types.ReportResultReported):
            return
        if isinstance(result, types.ReportResultAddComment):
            comment = (note or "").strip() or REASON_NOTES.get(reason_key, "Нарушение правил платформы.")
            final = await call(result.option, comment)
            if not isinstance(final, types.ReportResultReported):
                raise ValueError("сервер не подтвердил отправку обращения")
            return
        if isinstance(result, types.ReportResultChooseOption):
            chosen = _pick_option(result, reason_key)
            if chosen is None or chosen in seen:
                raise ValueError("сервер не прислал подходящую причину")
            seen.add(chosen)
            result = await call(chosen, "")
            continue
        raise ValueError(f"неизвестный ответ сервера: {type(result).__name__}")
    raise ValueError("сервер не завершил приём обращения")


async def _fetch_message_text(pool: SessionPool, target: str) -> str:
    """Read the target message once so the complaint can match its content."""
    reference = message_reference(target)
    if reference is None:
        return ""
    chat_ref, message_id = reference
    for name in pool.names()[:3]:
        client = pool.client(name)
        try:
            await client.connect()
            try:
                msg = await _one_message(client, chat_ref, message_id)
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass
        except Exception as exc:
            log.warning("message fetch via %s failed: %s", name, exc)
            continue
        if not msg:
            continue
        text = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
        parts = [text] if text else []
        media = getattr(msg, "media", None)
        if media and not text:
            parts.append(f"media:{type(media).__name__}")
        if not parts:
            continue
        return "\n".join(parts)[:3000]
    return await _fetch_public_message_text(target)


async def _fetch_public_message_text(target: str) -> str:
    value = normalise(target)
    parts = value.split("/")
    if len(parts) != 2 or not parts[1].isdigit() or parts[0] == "c":
        return ""
    url = f"https://t.me/{value}"
    try:
        if aiohttp is not None:
            timeout = aiohttp.ClientTimeout(total=15)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, headers={"User-Agent": "Mozilla/5.0"}) as response:
                    if response.status != 200:
                        return ""
                    html = await response.text(errors="ignore")
        else:
            import urllib.request

            def _load() -> str:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return resp.read().decode("utf-8", "ignore")

            html = await asyncio.to_thread(_load)
    except Exception as exc:
        log.warning("public message fetch failed: %s", exc)
        return ""
    match = re.search(r'<div class="tgme_widget_message_text[^>]*>(.*?)</div>',
                      html, re.I | re.S)
    if not match:
        match = re.search(r'<meta[^>]+(?:property|name)="(?:og:description|description)"'
                          r'[^>]+content="([^"]*)"', html, re.I | re.S)
    if not match:
        return ""
    text = re.sub(r"<[^>]+>", " ", match.group(1))
    return re.sub(r"\s+", " ", unescape(text)).strip()[:3000]


async def generate_note(pool: SessionPool, target: str, kind: str,
                        reason_key: str, language: str = "en",
                        variants: int = 3):
    """Generate complaint variants for the note step."""
    message_text = ""
    if kind_for_target(kind, target) == "message":
        message_text = await _fetch_message_text(pool, target)
        if not message_text:
            log.warning("message content unavailable; refusing to generate from template")
            return ""
    context = message_text or f"Target type: {kind_for_target(kind, target)}."
    return await complaint.generate_variants(context, reason=reason_key,
                                             language=language, count=variants)


async def _report_one(pool: SessionPool, name: str, index: int, target: str,
                      kind: str, peer_ref: str, reason, reason_key: str,
                      variants: list[str], default_note: str,
                      message_ref) -> dict:
    client = pool.client(name)
    session_note = variants[(index - 1) % len(variants)] if variants else default_note
    entry = {"name": name, "ok": False, "error": ""}
    try:
        await client.connect()
        try:
            if kind == "message":
                chat_ref, msg_id = message_ref
                peer = await _peer(client, chat_ref)
                await _report_message(client, peer, msg_id, reason_key, session_note)
            else:
                peer = await _peer(client, peer_ref)
                await client.invoke(functions.account.ReportPeer(
                    peer=peer, reason=reason, message=session_note))
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
        entry["ok"] = True
    except FloodWait as exc:
        wait = flood_seconds(exc)
        entry["error"] = f"пауза {wait}с"
        entry["raw_error"] = f"пауза {wait}с"
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        entry["error"] = detail[:160]
        entry["raw_error"] = f"{name}: {detail}"
        log.warning("session %s failed: %s", name, exc)
    return entry


async def run(pool: SessionPool, target: str, kind: str, reason_key: str,
              note: str = "", on_step=None, concurrency: int | None = None) -> dict:
    """Send one report from every account in the pool (Pyrogram), in parallel."""
    names = pool.names()
    result = {"total": len(names), "ok": 0, "failed": 0, "errors": [], "entries": []}
    if not names:
        return result
    if reason_key not in REASON_LABELS:
        reason_key = "other"
    kind = kind_for_target(kind, target)
    peer_ref = normalise(target)
    raw_note = (note or "").strip()
    variants = [chunk.strip()[:900] for chunk in re.split(r"\n\s*-{3,}\s*\n", raw_note)
                if chunk.strip()]
    default_note = REASON_NOTES[reason_key]
    reason = reason_for(reason_key)
    message_ref = message_reference(target) if kind == "message" else None
    if kind == "message" and message_ref is None:
        raise ValueError("ссылка на сообщение без номера")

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
            entry = await _report_one(pool, name, index, target, kind, peer_ref,
                                      reason, reason_key, variants, default_note,
                                      message_ref)
        raw_error = entry.pop("raw_error", None)
        result["entries"].append(entry)
        if entry["ok"]:
            result["ok"] += 1
        else:
            result["failed"] += 1
            result["errors"].append(raw_error or f"{name}: {entry['error']}")
        done += 1
        if on_step is not None:
            await on_step(done, result["total"], result)

    await asyncio.gather(*(worker(i, n) for i, n in enumerate(names, 1)))
    result["elapsed"] = round(time.time() - started, 1)
    return result
