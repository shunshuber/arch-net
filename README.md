# ARCH NET

Терминальный пул Telegram-сессий: открывается в консоли, показывает ASCII-баннер
и меню. Без бота и без сервера — всё через Pyrogram (Kurigram) и `.session` файлы в `sessions/`.

## Запуск

```
cd C:\Users\anonymous\Desktop\arch-net
pip install -r requirements.txt
copy .env.example .env
python archnet.py
```

Первый экран — баннер (`banner.txt`, полное разрешение, серебряный градиент) и меню:

```
1  Снести        (MTProto, со всех сессий пула)
2  Web           (форма поддержки telegram.org, через бесплатные прокси)
3  AU Report     (4 формы eSafety, напрямую)
4  Email         (SMTP-жалоба на abuse@telegram.org)
5  DM @Telegram  (апелляция/сообщение в @Telegram с сессий)
6  SpamBot       (апелляция разблокировки через @SpamBot)
7  Поддержка     (открывает https://t.me/fecuker)
0  Выход
```

- `1` — отправка репортов через сессии пула.
- `2` — веб-форма поддержки через пул бесплатных прокси (`proxies.py`).
- `3` — жалоба в eSafety (AU Report): `esc` / `aca` / `iba` / `irc`.
- `4` — email через SMTP-аккаунты из `SMTP_ACCOUNTS` в `.env`.
- `5` — сообщение в `@Telegram` (или указанный ник) с каждой сессии.
- `6` — `/start` + текст апелляции в `@SpamBot`; при капче помечает сессию.
- `7` — открывает `https://t.me/fecuker` в браузере.

Все методы бесплатные, ключи и платные сервисы не нужны.

## Команды без меню

```
python archnet.py probe
python archnet.py report https://t.me/example --reason spam
python archnet.py report https://t.me/example/123 --reason porn --auto-note
python archnet.py web https://t.me/example --reason spam --attempts 40
python archnet.py au https://t.me/example --stream esc --attempts 3
python archnet.py mail https://t.me/example --reason spam
python archnet.py dm @Telegram --text "appeal text"
python archnet.py spambot --text "Please unblock my account."
python archnet.py add acc2
python archnet.py convert C:\path\acc_old.session acc2
python archnet.py list
```

## Файлы

- `archnet.py` — меню, CLI, баннер
- `banner.txt` — ASCII-арт (x → блоки, вертикальный градиент)
- `report.py` — движок MTProto-репортов на Pyrogram/Kurigram (`account.ReportPeer` / `messages.Report`), параллельно по сессиям пула
- `web_report.py` — веб-форма поддержки через пул прокси
- `proxies.py` — скрапер и валидатор прокси для веб-репорта
- `au_report.py` — жалобы в eSafety (AU Report, 4 потока)
- `mail_report.py` — email-жалобы через SMTP-аккаунты
- `dm_support.py` — DM-рассылка апелляций через сессии
- `spambot_appeal.py` — апелляция разблокировки в @SpamBot
- `complaint.py` — генерация текстов жалоб через Groq (для `--auto-note`)
- `convert.py` — конвертер старых Telethon/Pyrogram v1 сессий в формат Pyrogram v2
- `config.py` — настройки из `.env`
- `sessions/` — рабочие сессии аккаунтов (`имя.session`, формат Pyrogram v2 SQLite)
- `sessions_check.txt` — результат последней проверки пула

## Настройки (`.env`)

| Переменная | Что делает | По умолчанию |
|---|---|---|
| `TG_API_ID` | api_id Telegram | `6` |
| `TG_API_HASH` | api_hash Telegram | публичная пара Desktop |
| `SESSIONS_DIR` | папка с `.session` | `./sessions` |
| `DATA_DIR` | корень данных | папка инструмента |
| `GROQ_API_KEY` | авто-генерация жалоб | пусто |

Если пул сессий из arch-v3 в старом формате (Telethon / Pyrogram v1), сначала прогони конвертацию:

```
python archnet.py convert C:\Users\anonymous\Desktop\arch-v3\sessions\acc1.session acc1
```

и пропиши в `.env`:

```
SESSIONS_DIR=C:\Users\anonymous\Desktop\arch-net\sessions
```

## iPhone (a-Shell)

Работает в [a-Shell](https://apps.apple.com/app/a-shell/id1473805438) на чистом Python без C-расширений: `tgcrypto` и `aiohttp` не нужны. Доступны пункты 1 (Снести), 4 (Email), 5 (DM), 6 (SpamBot), 7 (Поддержка) и CLI `probe` / `report` / `mail` / `dm` / `spambot` / `add` / `convert` / `list`. Web (пункт 2) и AU Report (пункт 3) требуют `aiohttp` — на iOS он обычно не собирается, команда просто выведет подсказку.

1. Установи a-Shell из App Store.
2. Скачай репозиторий архивом (в a-Shell нет `git`) и поставь минимальные зависимости:

```
cd ~/Documents
curl -L https://github.com/shunshuber/arch-net/archive/refs/heads/main.tar.gz -o arch-net.tar.gz
tar -xzf arch-net.tar.gz
mv arch-net-main arch-net
cd arch-net
pip install -r requirements-ios.txt
```

3. Закинь `.session`-файлы в папку `sessions` внутри `arch-net`. В приложении «Файлы»: `На iPhone → a-Shell → arch-net → sessions` (папка `~/Documents` в a-Shell видна как «a-Shell» в Файлах). Можно и из самой a-Shell:

```
mkdir -p ~/Documents/arch-net/sessions
# скопируй файлы через Files app, либо распакуй архив:
# unzip ~/Documents/sessions.zip -d ~/Documents/arch-net/sessions
```

4. Настрой `.env` (необязательно — без него берётся публичная пара api_id/api_hash):

```
cp .env.example .env
```

5. Запусти:

```
cd ~/Documents/arch-net
python archnet.py
```

Если баннер ломается на узком экране — он сам ужмётся под ширину терминала. Сессии в git не попадают (`.gitignore`), их нужно копировать на телефон отдельно. Для приватного репо клонирование: `git clone https://<token>@github.com/<user>/arch-net.git`.
