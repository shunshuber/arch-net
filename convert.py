# language: Python 3.11, file: convert.py
"""Pyrogram / Kurigram *.session -> Telethon *.session converter.

Pyrogram stores a single auth key row per session (dc_id, auth_key, user_id);
Telethon keeps the same DC, key and address in its own SQLite schema. Both
schemas are read with plain sqlite3, no network involved.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

DC_ADDR = {
    1: ("149.154.175.53", 443),
    2: ("149.154.167.51", 443),
    3: ("149.154.175.100", 443),
    4: ("149.154.167.91", 443),
    5: ("91.108.56.130", 443),
}


def read_pyrogram(path: Path) -> dict:
    con = sqlite3.connect("file:" + str(path).replace("\\", "/") + "?mode=ro", uri=True)
    try:
        cols = [r[1] for r in con.execute("pragma table_info(sessions)")]
        row = con.execute("select * from sessions limit 1").fetchone()
        if not row:
            raise ValueError("в сессии нет строки с ключом")
        rec = dict(zip(cols, row))
    finally:
        con.close()
    if not rec.get("auth_key"):
        raise ValueError("пустой auth_key")
    dc_id = int(rec.get("dc_id") or 2)
    addr = rec.get("server_address")
    port = int(rec.get("port") or 0)
    if not addr or not port:
        addr, port = DC_ADDR.get(dc_id, DC_ADDR[2])
    return {"dc_id": dc_id, "auth_key": bytes(rec["auth_key"]),
            "server_address": addr, "port": port,
            "user_id": rec.get("user_id")}


def convert(src: Path, out_dir: Path, name: str) -> Path:
    from telethon.sessions import SQLiteSession

    rec = read_pyrogram(src)
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / name
    session_file = dst.with_suffix(".session")
    if session_file.exists():
        session_file.unlink()
    from telethon.crypto import AuthKey
    s = SQLiteSession(str(dst))
    s.set_dc(rec["dc_id"], rec["server_address"], rec["port"])
    s.auth_key = AuthKey(rec["auth_key"])
    s.save()
    s.close()
    return session_file
