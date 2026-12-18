# language: Python 3.11, file: convert.py
"""Convert legacy Telethon / old-Pyrogram (v1) .session files to the
Pyrogram v2 SQLite format that the pool now uses.

Both legacy formats share the same schema:
    sessions(dc_id, server_address, port, auth_key, takeout_id, tmp_auth_key)
Pyrogram v2 (Kurigram) expects its own storage schema with api_id/user_id/
is_bot columns, so the auth key is moved into a freshly created SQLiteStorage
database. The user id is taken from the file name when it is numeric (the
pool names sessions by account id).
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path

from pyrogram.storage import SQLiteStorage
from pyrogram.storage.sqlite_storage import PROD, TEST


def _legacy_auth(path: Path) -> tuple[int, bytes]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        cols = [row[1] for row in con.execute("PRAGMA table_info(sessions)")]
        if "api_id" in cols:
            raise ValueError("сессия уже в формате Pyrogram v2")
        row = con.execute("SELECT dc_id, auth_key FROM sessions LIMIT 1").fetchone()
    finally:
        con.close()
    if not row or not row[1]:
        raise ValueError("в файле нет auth_key")
    dc_id = int(row[0])
    auth_key = bytes(row[1])
    if dc_id not in PROD:
        raise ValueError(f"неизвестный dc_id: {dc_id}")
    return dc_id, auth_key


async def _write_v2(name: str, out_dir: Path, dc_id: int, auth_key: bytes,
                    user_id: int) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{name}.session"
    if out.exists():
        out.unlink()
    storage = SQLiteStorage(name, out_dir)
    await storage.open()
    try:
        await storage.dc_id(dc_id)
        await storage.server_address(PROD[dc_id])
        await storage.port(443)
        await storage.api_id(6)
        await storage.test_mode(0)
        await storage.auth_key(auth_key)
        await storage.date(int(time.time()))
        await storage.user_id(user_id)
        await storage.is_bot(False)
        await storage.save()
    finally:
        await storage.close()
    return out


def convert(src: Path, out_dir: Path, name: str = "") -> Path:
    """Migrate one legacy .session file into out_dir as Pyrogram v2."""
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(src)
    stem = src.stem
    if stem.endswith("_pyrogram"):
        stem = stem[: -len("_pyrogram")]
    target_name = name or stem
    dc_id, auth_key = _legacy_auth(src)
    user_id = int(stem) if stem.isdigit() else 0
    return asyncio.run(_write_v2(target_name, Path(out_dir), dc_id, auth_key, user_id))


async def convert_async(src: Path, out_dir: Path, name: str = "") -> Path:
    """Same as convert() but usable from an existing event loop."""
    src = Path(src)
    stem = src.stem
    if stem.endswith("_pyrogram"):
        stem = stem[: -len("_pyrogram")]
    target_name = name or stem
    dc_id, auth_key = _legacy_auth(src)
    user_id = int(stem) if stem.isdigit() else 0
    return await _write_v2(target_name, Path(out_dir), dc_id, auth_key, user_id)
