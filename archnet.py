# language: Python 3.11, file: archnet.py
"""ARCH NET — terminal control of a Telegram session pool.

Opens with the ASCII splash, then a menu. Nothing here talks to a bot: the
tool drives the session files in sessions/ directly over MTProto, the same
engine the Arch bot uses (report.run, web_report.run, complaint).

    python archnet.py                 # menu
    python archnet.py probe           # session health only
    python archnet.py report <target> --reason spam [--note ...] [--auto-note]
    python archnet.py web <target> --reason "..." [--attempts 40]
    python archnet.py add <name>      # log in a new account
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import shutil
import sys
import time
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from config import settings  # noqa: E402
import report  # noqa: E402
try:  # aiohttp-based methods; keep the rest usable without it (a-Shell)
    import web_report  # noqa: E402
except ImportError:
    web_report = None
try:
    import au_report  # noqa: E402
except ImportError:
    au_report = None
import mail_report  # noqa: E402
import dm_support  # noqa: E402
import spambot_appeal  # noqa: E402

BANNER = BASE / "banner.txt"
CHECK_OUT = BASE / "sessions_check.txt"

# silver gradient: bright top -> steel mid -> dark bottom
GRAD_STOPS = (
    (0.0, (244, 246, 250)),
    (0.5, (168, 173, 182)),
    (1.0, (100, 104, 114)),
)
BANNER_WIDTH = 82  # half-block render: full 48-row detail squeezed into 24 lines


def _vt_on() -> None:
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            mode = ctypes.c_ulong()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
        except Exception:
            pass


def _fg(rgb: tuple[int, int, int]) -> str:
    return f"\x1b[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def _grad(t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(GRAD_STOPS, GRAD_STOPS[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            return tuple(int(c0[i] + (c1[i] - c0[i]) * k) for i in range(3))
    return GRAD_STOPS[-1][1]


def _horizontal_grad(text: str, t0: float = 0.15, t1: float = 0.85) -> str:
    """Colour a single line with the silver gradient left to right."""
    if not text:
        return ""
    n = max(1, len(text) - 1)
    out = []
    for i, ch in enumerate(text):
        out.append(_fg(_grad(t0 + (t1 - t0) * (i / n))) + ch)
    return "".join(out) + "\x1b[0m"


def render_banner() -> str:
    """The art as shipped, half size, x -> full block, silver vertical gradient."""
    if not BANNER.exists():
        return _horizontal_grad("ARCH NET") + "\n"
    lines = BANNER.read_text(encoding="utf-8", errors="ignore").splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    art = [l.rstrip().replace("x", "█") for l in lines]
    # Strip common leading indent so the art uses the full window width.
    indents = [len(l) - len(l.lstrip(" ")) for l in art if l.strip()]
    margin = min(indents) if indents else 0
    if margin:
        art = [l[margin:].rstrip() for l in art]
    width = max((len(l) for l in art), default=0)
    cols = shutil.get_terminal_size((100, 30)).columns
    if width <= cols - 2:
        # Half-block cells: each terminal row carries two art rows, full detail.
        rows = len(art) or 1
        if rows % 2:
            art.append("")
        out = []
        for pair in range(0, len(art), 2):
            top, bot = art[pair], art[pair + 1]
            c_top = _grad(pair / max(1, rows - 1))
            c_bot = _grad((pair + 1) / max(1, rows - 1))
            seg = []
            for x in range(width):
                t = x < len(top) and top[x] == "█"
                b = x < len(bot) and bot[x] == "█"
                if t and b:
                    seg.append(_fg(c_top) + "\x1b[48;2;%d;%d;%dm▀" % c_bot)
                elif t:
                    seg.append("\x1b[49m" + _fg(c_top) + "▀")
                elif b:
                    seg.append("\x1b[49m" + _fg(c_bot) + "▄")
                else:
                    seg.append("\x1b[49m ")
            out.append("".join(seg) + "\x1b[0m")
        return "\n".join(out)
    # Narrow terminal: fall back to halved art until it fits.
    art = [l[::2].rstrip() for l in art[::2]]
    while art and max(len(l) for l in art) > cols - 2:
        art = [l[::2].rstrip() for l in art[::2]]
    rows = len(art) or 1
    out = []
    for i, line in enumerate(art):
        out.append(_fg(_grad(i / max(1, rows - 1))) + line + "\x1b[0m")
    return "\n".join(out)


RESET = "\x1b[0m"
DIM = "\x1b[2m"
BOLD = "\x1b[1m"
SILVER_BRIGHT = _fg((238, 241, 246))
SILVER = _fg((196, 200, 208))
SILVER_MID = _fg((156, 161, 171))
SILVER_DIM = _fg((116, 121, 131))
SILVER_DARK = _fg((84, 88, 96))
# legacy names kept as silver aliases so every print stays in palette
CYAN = SILVER_BRIGHT
YELLOW = SILVER_MID
GREEN = SILVER_BRIGHT
RED = SILVER_MID


def clear() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def pool():
    return report.SessionPool(settings.sessions_dir, settings.api_id, settings.api_hash)


def header() -> None:
    n = pool().count()
    print(f"{DIM}sessions: {n}  |  api_id: {settings.api_id}  |  "
          f"dir: {settings.sessions_dir}{RESET}\n")


def ask(prompt: str, default: str = "") -> str:
    raw = input(prompt).strip()
    return raw or default


def ask_yes(prompt: str) -> bool:
    return input(prompt).strip().lower() in ("y", "yes", "д", "да")


# ---------------------------------------------------------------- probe

async def _probe_one(pool_: report.SessionPool, name: str) -> tuple[bool, str]:
    client = pool_.client(name)
    try:
        await client.connect()
        try:
            me = await client.get_me()
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
        if me is None:
            return False, "не авторизована"
        uname = f"@{me.username}" if me.username else "—"
        label = " ".join(x for x in (me.first_name, me.last_name) if x) or "—"
        return True, f"id={me.id} {uname} {label}"
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        return False, detail[:110]


async def probe_sessions() -> int:
    p = pool()
    names = p.names()
    print(f"{BOLD}Пул{RESET}: {len(names)} сессий\n")
    lines = [f"total {len(names)}"]
    ok = 0
    for i, name in enumerate(names, 1):
        good, detail = await _probe_one(p, name)
        ok += good
        mark = f"{GREEN}OK  {RESET}" if good else f"{RED}FAIL{RESET}"
        print(f"  [{i:>2}/{len(names)}] {mark} {name:<22} {detail}")
        lines.append(f"{name}\t{'ok' if good else 'fail'}\t{detail}")
    CHECK_OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{BOLD}Итого{RESET}: живых {ok}/{len(names)} · отчёт: {CHECK_OUT.name}")
    return 0


# ---------------------------------------------------------------- report

REASON_KEYS = list(report.REASON_LABELS.keys())


def pick_reason() -> str:
    print(f"\n{BOLD}Причина{RESET}:")
    for i, k in enumerate(REASON_KEYS, 1):
        print(f"  {i}. {report.REASON_LABELS[k]}  {DIM}({k}){RESET}")
    raw = ask("номер [1]: ", "1")
    if raw.isdigit() and 1 <= int(raw) <= len(REASON_KEYS):
        return REASON_KEYS[int(raw) - 1]
    return raw if raw in report.REASON_LABELS else "spam"


def auto_kind(target: str) -> str:
    t = target.strip()
    if re.search(r"t\.me/c/\d+/\d+", t) or re.search(r"t\.me/[A-Za-z0-9_]{3,}/\d+", t):
        return "message"
    return "peer"


async def run_report_cli(target: str, kind: str, reason: str, note: str,
                         auto_note: bool) -> int:
    p = pool()
    n = p.count()
    if n == 0:
        print(f"{RED}В sessions/ нет ни одной сессии.{RESET}")
        return 1
    if auto_note and not note:
        print(f"{DIM}Генерирую текст жалобы…{RESET}")
        variants = await report.generate_note(p, target, kind, reason)
        if isinstance(variants, list) and variants:
            note = "\n---\n".join(variants)
            print(f"{DIM}вариантов: {len(variants)}{RESET}")
        else:
            print(f"{YELLOW}авто-текст недоступен, пойдёт штатная заметка{RESET}")
    print(f"\n{BOLD}Репорт{RESET}: {target} · вид={kind} · причина={reason} · "
          f"сессий={n} · текст={'свой' if note else 'штатный'}\n")

    async def on_step(i: int, total: int, res: dict) -> None:
        entries = res.get("entries") or []
        last = entries[-1] if entries else {}
        good = last.get("ok", True)
        mark = f"{GREEN}OK {RESET}" if good else f"{RED}ERR{RESET}"
        tail = f" {DIM}{last.get('error', '')[:90]}{RESET}" if not good else ""
        print(f"  [{i:>2}/{total}] {mark} {last.get('name', '?')}{tail}")

    result = await report.run(p, target, kind, reason, note, on_step=on_step)
    print(f"\n{BOLD}Готово{RESET}: ok {result.get('ok', 0)}/{result.get('total', n)} · "
          f"failed {result.get('failed', 0)} · {result.get('elapsed', '?')}с")
    for err in (result.get("errors") or [])[:8]:
        print(f"  {DIM}· {err}{RESET}")
    return 0


# ---------------------------------------------------------------- web

async def run_web_cli(target: str, reason: str, note: str, attempts: int) -> int:
    if web_report is None:
        print(f"{SILVER_MID}Web-метод требует aiohttp: pip install aiohttp{RESET}")
        return 1
    print(f"\n{BOLD}Веб-репорт{RESET}: {target} · попыток={attempts}\n")

    async def on_step(done: int, total: int, res: dict) -> None:
        good = res.get("ok")
        mark = f"{GREEN}OK {RESET}" if good else f"{RED}ERR{RESET}"
        print(f"  [{done:>2}/{total}] {mark} "
              f"{DIM}{str(res.get('error', '') or '')[0:90]}{RESET}")

    result = await web_report.run(target, reason, note, attempts, on_step=on_step)
    print(f"\n{BOLD}Готово{RESET}: ok {result.get('ok', 0)} · failed "
          f"{result.get('failed', 0)} · прокси {result.get('proxies', 0)} · "
          f"{result.get('elapsed', '?')}с")
    return 0


# ---------------------------------------------------------------- au

AU_STREAMS = [
    ("esc", "Травля ребёнка"),
    ("aca", "Травля взрослого"),
    ("iba", "Интимные изображения"),
    ("irc", "Незаконный контент"),
]


def pick_au_stream() -> str:
    print(f"\n{BOLD}Категория eSafety{RESET}:")
    for i, (code, label) in enumerate(AU_STREAMS, 1):
        print(f"  {i}. {label}  {DIM}({code}){RESET}")
    raw = ask("номер [1]: ", "1")
    if raw.isdigit() and 1 <= int(raw) <= len(AU_STREAMS):
        return AU_STREAMS[int(raw) - 1][0]
    return raw if raw in ("esc", "aca", "iba", "irc") else "esc"


async def run_au_cli(target: str, stream: str, note: str, attempts: int) -> int:
    if au_report is None:
        print(f"{SILVER_MID}AU Report требует aiohttp: pip install aiohttp{RESET}")
        return 1
    print(f"\n{BOLD}AU Report{RESET}: {target} · категория={stream} · попыток={attempts}\n")

    async def on_step(done: int, total: int, res: dict) -> None:
        good = res.get("ok")
        mark = f"{GREEN}OK {RESET}" if good else f"{RED}ERR{RESET}"
        tail = res.get("number") or res.get("error") or ""
        print(f"  [{done:>2}/{total}] {mark} {DIM}{str(tail)[:90]}{RESET}")

    result = await au_report.run(target, stream, note, attempts, on_step=on_step)
    print(f"\n{BOLD}Готово{RESET}: ok {result.get('ok', 0)} · failed "
          f"{result.get('failed', 0)} · {result.get('elapsed', '?')}с")
    return 0


# ---------------------------------------------------------------- mail

async def run_mail_cli(target: str, reason: str, note: str) -> int:
    print(f"\n{BOLD}Email{RESET}: {target} · причина={reason} · "
          f"аккаунтов={len(mail_report.accounts())}\n")

    async def on_step(done: int, total: int, res: dict) -> None:
        entries = res.get("entries") or []
        last = entries[-1] if entries else {}
        good = last.get("ok", True)
        mark = f"{GREEN}OK {RESET}" if good else f"{RED}ERR{RESET}"
        tail = f" {DIM}{last.get('error', '')[:90]}{RESET}" if not good else ""
        print(f"  [{done:>2}/{total}] {mark} {last.get('name', 'smtp')}{tail}")

    result = await mail_report.run(target, reason, note, on_step=on_step)
    print(f"\n{BOLD}Готово{RESET}: ok {result.get('ok', 0)}/{result.get('total', 0)} · "
          f"failed {result.get('failed', 0)} · {result.get('elapsed', '?')}с")
    for err in (result.get("errors") or [])[:5]:
        print(f"  {DIM}· {err}{RESET}")
    if not mail_report.accounts():
        print(f"  {DIM}· добавь SMTP_ACCOUNTS=email:app_password;... в .env{RESET}")
    return 0


# ---------------------------------------------------------------- dm

async def run_dm_cli(target: str, text: str) -> int:
    p = pool()
    n = p.count()
    if n == 0:
        print(f"{RED}В sessions/ нет ни одной сессии.{RESET}")
        return 1
    print(f"\n{BOLD}DM{RESET}: {target or dm_support.DEFAULT_TARGET} · сессий={n}\n")

    async def on_step(done: int, total: int, res: dict) -> None:
        entries = res.get("entries") or []
        last = entries[-1] if entries else {}
        good = last.get("ok", True)
        mark = f"{GREEN}OK {RESET}" if good else f"{RED}ERR{RESET}"
        tail = f" {DIM}{last.get('error', '')[:90]}{RESET}" if not good else ""
        print(f"  [{done:>2}/{total}] {mark} {last.get('name', '?')}{tail}")

    result = await dm_support.run(p, target, text, on_step=on_step)
    print(f"\n{BOLD}Готово{RESET}: ok {result.get('ok', 0)}/{result.get('total', n)} · "
          f"failed {result.get('failed', 0)} · {result.get('elapsed', '?')}с")
    return 0


# ---------------------------------------------------------------- spambot

async def run_spambot_cli(text: str) -> int:
    p = pool()
    n = p.count()
    if n == 0:
        print(f"{RED}В sessions/ нет ни одной сессии.{RESET}")
        return 1
    print(f"\n{BOLD}SpamBot апелляция{RESET}: сессий={n}\n")

    async def on_step(done: int, total: int, res: dict) -> None:
        entries = res.get("entries") or []
        last = entries[-1] if entries else {}
        good = last.get("ok", True)
        mark = f"{GREEN}OK {RESET}" if good else f"{RED}ERR{RESET}"
        tail = f" {DIM}{last.get('error', '')[:90]}{RESET}" if not good else ""
        print(f"  [{done:>2}/{total}] {mark} {last.get('name', '?')}{tail}")

    result = await spambot_appeal.run(p, text, on_step=on_step)
    print(f"\n{BOLD}Готово{RESET}: ok {result.get('ok', 0)}/{result.get('total', n)} · "
          f"failed {result.get('failed', 0)} · {result.get('elapsed', '?')}с")
    return 0


# ---------------------------------------------------------------- add

async def add_session(name: str) -> int:
    from pyrogram import Client
    settings.sessions_dir.mkdir(parents=True, exist_ok=True)
    client = Client(name, api_id=settings.api_id, api_hash=settings.api_hash,
                    workdir=str(settings.sessions_dir))
    await client.start()
    me = await client.get_me()
    await client.disconnect()
    print(f"{GREEN}Готово{RESET}: {name} · id={me.id} @{me.username or '—'} "
          f"{me.first_name or ''}".strip())
    return 0


def convert_session(src: str, name: str = "") -> int:
    """Telethon / старый Pyrogram .session -> Pyrogram v2 .session в sessions/."""
    import convert
    path = Path(src)
    if not path.is_file():
        print(f"{RED}нет файла: {path}{RESET}")
        return 1
    stem = path.stem
    if stem.endswith("_pyrogram"):
        stem = stem[: -len("_pyrogram")]
    target = name or stem
    out = convert.convert(path, settings.sessions_dir, target)
    print(f"{GREEN}Готово{RESET}: {path.name} -> {out}")
    return 0


# ---------------------------------------------------------------- menu

def list_sessions() -> int:
    d = settings.sessions_dir
    d.mkdir(parents=True, exist_ok=True)
    files = sorted(d.glob("*.session"))
    print(f"\n{BOLD}Сессии{RESET} ({d})\n")
    if not files:
        print("  пусто — добавь через пункт 4")
        return 0
    for i, f in enumerate(files, 1):
        st = f.stat()
        print(f"  {i:>2}. {f.stem:<24} {st.st_size:>7} б  "
              f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}")
    return 0


def interactive_report() -> int:
    target = ask(f"\n{BOLD}Цель{RESET} (ссылка t.me/…, @ник или id): ")
    if not target:
        return 0
    kind = auto_kind(target)
    if kind == "message":
        print(f"{DIM}похоже на ссылку на сообщение → вид=message{RESET}")
    reason = pick_reason()
    print(f"\n{BOLD}Текст жалобы{RESET}: Enter — штатный; a — сгенерировать; иначе свой текст")
    note = ask("> ", "")
    auto_note = note.lower() in ("a", "авто")
    if auto_note or note == "":
        note = ""
    if not ask_yes(f"\nОтправить репорт по {target} со всех {pool().count()} сессий? [y/N]: "):
        return 0
    return asyncio.run(run_report_cli(target, kind, reason, note, auto_note))


def interactive_web() -> int:
    target = ask(f"\n{BOLD}Цель{RESET} (ссылка t.me/…, @ник или id): ")
    if not target:
        return 0
    reason = pick_reason()
    note = ask("Заметка (Enter — пусто): ", "")
    attempts = ask("Попыток [40]: ", "40")
    attempts = int(attempts) if attempts.isdigit() else 40
    if not ask_yes(f"Отправить веб-репорт по {target}? [y/N]: "):
        return 0
    return asyncio.run(run_web_cli(target, reason, note, attempts))


def interactive_au() -> int:
    target = ask(f"\n{BOLD}Цель{RESET} (ссылка t.me/…, @ник или id): ")
    if not target:
        return 0
    stream = pick_au_stream()
    note = ask("Описание (Enter — штатное): ", "")
    attempts = ask("Попыток [3]: ", "3")
    attempts = int(attempts) if attempts.isdigit() else 3
    if not ask_yes(f"Отправить жалобу eSafety по {target}? [y/N]: "):
        return 0
    return asyncio.run(run_au_cli(target, stream, note, attempts))


def interactive_mail() -> int:
    target = ask(f"\n{BOLD}Цель{RESET} (ссылка t.me/…, @ник или id): ")
    if not target:
        return 0
    reason = pick_reason()
    note = ask("Текст (Enter — шаблон): ", "")
    if not ask_yes(f"Отправить жалобу на {mail_report.DEFAULT_TO} по {target}? [y/N]: "):
        return 0
    return asyncio.run(run_mail_cli(target, reason, note))


def interactive_dm() -> int:
    target = ask(f"\n{BOLD}Кому{RESET} [@Telegram]: ", "@Telegram")
    text = ask("Текст (Enter — штатная апелляция): ", "")
    n = pool().count()
    if not ask_yes(f"Отправить сообщение {target} со всех {n} сессий? [y/N]: "):
        return 0
    return asyncio.run(run_dm_cli(target, text))


def interactive_spambot() -> int:
    text = ask("Текст апелляции (Enter — штатный): ", "")
    n = pool().count()
    if not ask_yes(f"Написать в @SpamBot со всех {n} сессий? [y/N]: "):
        return 0
    return asyncio.run(run_spambot_cli(text))


def interactive_add() -> int:
    name = ask("Имя новой сессии [acc1]: ", "acc1")
    return asyncio.run(add_session(name))


SUPPORT_URL = "https://t.me/fecuker"

MENU = [
    ("1", "Снести"),
    ("2", "Web"),
    ("3", "AU Report"),
    ("4", "Email"),
    ("5", "DM @Telegram"),
    ("6", "SpamBot"),
    ("7", "Поддержка"),
    ("0", "Выход"),
]


def open_support() -> int:
    print(f"{SILVER}Открываю {SUPPORT_URL} …{RESET}")
    try:
        ok = webbrowser.open(SUPPORT_URL)
    except Exception as exc:
        print(f"{SILVER_MID}не удалось открыть браузер: {type(exc).__name__}: {exc}{RESET}")
        return 0
    if not ok:
        print(f"{SILVER_MID}браузер не ответил — ссылка: {SUPPORT_URL}{RESET}")
    return 0


def interactive_convert() -> int:
    src = ask("Путь к Telethon/старому .session файлу: ").strip('"')
    if not src:
        return 0
    name = ask("Имя в пуле (Enter — из файла): ")
    return convert_session(src, name)


def menu() -> int:
    while True:
        clear()
        print(render_banner())
        print()
        for key, label in MENU:
            print(f"  {SILVER_BRIGHT}{BOLD}{key}{RESET}  {_horizontal_grad(label, 0.2, 0.75)}")
        try:
            choice = input(f"\n{SILVER_BRIGHT}{BOLD}>{RESET} {SILVER}").strip().lower()
        except EOFError:
            return 0
        print(RESET)
        try:
            if choice in ("0", "q", "exit", "выход"):
                return 0
            if choice == "1":
                interactive_report()
            elif choice == "2":
                interactive_web()
            elif choice == "3":
                interactive_au()
            elif choice == "4":
                interactive_mail()
            elif choice == "5":
                interactive_dm()
            elif choice == "6":
                interactive_spambot()
            elif choice == "7":
                open_support()
            else:
                print(f"{SILVER_MID}нет такого пункта{RESET}")
        except KeyboardInterrupt:
            print(f"\n{SILVER_MID}прервано{RESET}")
        except Exception as exc:
            print(f"{SILVER_MID}{type(exc).__name__}: {exc}{RESET}")
        try:
            input(f"\n{SILVER_DARK}Enter — в меню…{RESET}")
        except EOFError:
            return 0


def main(argv: list[str] | None = None) -> int:
    _vt_on()
    ap = argparse.ArgumentParser(prog="archnet", description="ARCH NET terminal pool tool")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("probe", help="проверить все сессии")
    rp = sub.add_parser("report", help="MTProto-репорт цели")
    rp.add_argument("target")
    rp.add_argument("--kind", default="", choices=["", "peer", "message"])
    rp.add_argument("--reason", default="spam")
    rp.add_argument("--note", default="")
    rp.add_argument("--auto-note", action="store_true")
    wp = sub.add_parser("web", help="веб-репорт через форму поддержки")
    wp.add_argument("target")
    wp.add_argument("--reason", default="spam")
    wp.add_argument("--note", default="")
    wp.add_argument("--attempts", type=int, default=40)
    ap_ = sub.add_parser("au", help="жалоба eSafety (AU Report)")
    ap_.add_argument("target")
    ap_.add_argument("--stream", default="esc", choices=["esc", "aca", "iba", "irc"])
    ap_.add_argument("--note", default="")
    ap_.add_argument("--attempts", type=int, default=3)
    mp = sub.add_parser("mail", help="жалоба на abuse@telegram.org через SMTP")
    mp.add_argument("target")
    mp.add_argument("--reason", default="spam")
    mp.add_argument("--note", default="")
    mp.add_argument("--to", default="")
    dp = sub.add_parser("dm", help="сообщение в @Telegram (или указанному пиру) с сессий")
    dp.add_argument("target", nargs="?", default="@Telegram")
    dp.add_argument("--text", default="")
    sp = sub.add_parser("spambot", help="апелляция разблокировки через @SpamBot")
    sp.add_argument("--text", default="")
    ad = sub.add_parser("add", help="добавить сессию")
    ad.add_argument("name", nargs="?", default="acc1")
    cv = sub.add_parser("convert", help="Telethon/старая .session -> Pyrogram v2 .session")
    cv.add_argument("src")
    cv.add_argument("name", nargs="?", default="")
    sub.add_parser("list", help="показать файлы сессий")
    args = ap.parse_args(argv)

    if args.cmd is None:
        return menu()
    if args.cmd == "probe":
        return asyncio.run(probe_sessions())
    if args.cmd == "list":
        return list_sessions()
    if args.cmd == "add":
        return asyncio.run(add_session(args.name))
    if args.cmd == "convert":
        return convert_session(args.src, args.name)
    if args.cmd == "report":
        kind = args.kind or auto_kind(args.target)
        return asyncio.run(run_report_cli(args.target, kind, args.reason,
                                          args.note, args.auto_note))
    if args.cmd == "web":
        return asyncio.run(run_web_cli(args.target, args.reason, args.note,
                                       args.attempts))
    if args.cmd == "au":
        return asyncio.run(run_au_cli(args.target, args.stream, args.note,
                                      args.attempts))
    if args.cmd == "mail":
        return asyncio.run(run_mail_cli(args.target, args.reason, args.note))
    if args.cmd == "dm":
        return asyncio.run(run_dm_cli(args.target, args.text))
    if args.cmd == "spambot":
        return asyncio.run(run_spambot_cli(args.text))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
