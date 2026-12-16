"""ARCH NET — standalone runtime settings for the terminal pool tool.

No bot token, no admins: the tool runs entirely from the terminal. Anything
not set in .env falls back to the public Telegram Desktop api pair, exactly
like the bot repo does.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True, slots=True)
class Settings:
    api_id: int
    api_hash: str
    sessions_dir: Path
    root: Path
    groq_key: str


def _load() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "").strip() or str(BASE_DIR))
    data_dir = data_dir.expanduser().resolve()
    sessions = os.getenv("SESSIONS_DIR", "").strip()
    sessions_dir = Path(sessions).expanduser().resolve() if sessions else data_dir / "sessions"
    try:
        api_id = int(os.getenv("TG_API_ID", "6") or 6)
    except ValueError:
        raise SystemExit("TG_API_ID must be numeric")
    return Settings(
        api_id=api_id,
        api_hash=os.getenv("TG_API_HASH", "eb06d4abfb49dc3eeb1aeb98ae0f581e"),
        sessions_dir=sessions_dir,
        root=data_dir,
        groq_key=os.getenv("GROQ_API_KEY", "").strip(),
    )


settings = _load()
