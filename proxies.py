"""Free proxy scraper for the web report method only.

Scrapes many public sources, normalizes to http://host:port, dedupes and caches.
No proxy is used outside the web method.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
import time
import aiohttp

log = logging.getLogger("proxies")

CACHE_TTL = 15 * 60
VALIDATE_TIMEOUT = 8
MAX_POOL = 2000
MIN_POOL = 20
VALIDATE_BUDGET = 35  # seconds
VALIDATE_MAX_GOOD = 200

_cache: dict[str, object] = {"ts": 0.0, "items": []}
_last: dict = {}
_lock = asyncio.Lock()

# A broad set of public sources (HTTP/HTTPS proxies). Some may fail; that's fine.
SOURCES: list[tuple[str, str]] = [
    # ProxyScrape
    ("text", "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=10000&country=all&ssl=all&anonymity=all"),
    ("text", "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=https&timeout=10000&country=all&ssl=all&anonymity=all"),
    ("text", "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&protocol=http&proxy_format=protocolipport&format=text&timeout=10000"),
    # GeoNode
    ("geonode", "https://proxylist.geonode.com/api/proxy-list?limit=500&page=1&sort_by=lastChecked&sort_type=desc&protocols=http%2Chttps"),
    ("geonode", "https://proxylist.geonode.com/api/proxy-list?limit=500&page=2&sort_by=lastChecked&sort_type=desc&protocols=http%2Chttps"),
    # Proxy-List.Download
    ("text", "https://www.proxy-list.download/api/v1/get?type=http"),
    ("text", "https://www.proxy-list.download/api/v1/get?type=https"),
    # GitHub lists
    ("text", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"),
    ("text", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/mmpx12/proxy-list/master/http.txt"),
    ("text", "https://raw.githubusercontent.com/mmpx12/proxy-list/master/https.txt"),
    ("text", "https://raw.githubusercontent.com/roosterkid/openproxylist/main/HTTPS_RAW.txt"),
    ("text", "https://raw.githubusercontent.com/roosterkid/openproxylist/main/HTTP_RAW.txt"),
    ("text", "https://raw.githubusercontent.com/prxchk/proxy-list/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/jetkai/proxy-list/main/online-proxies/txt/proxies-http.txt"),
    ("text", "https://raw.githubusercontent.com/jetkai/proxy-list/main/online-proxies/txt/proxies-https.txt"),
    ("text", "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/Zaeem20/FREE_PROXIES_LIST/master/http.txt"),
    ("text", "https://raw.githubusercontent.com/Zaeem20/FREE_PROXIES_LIST/master/https.txt"),
    ("text", "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/https.txt"),
    ("text", "https://raw.githubusercontent.com/sunny9577/proxy-scraper/master/generated/http_proxies.txt"),
    ("text", "https://raw.githubusercontent.com/berkay-digital/Proxy-Scraper/main/proxies.txt"),
    ("text", "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/http.txt"),
    ("text", "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/https.txt"),
    ("text", "https://raw.githubusercontent.com/yemixzy/proxy-list/main/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/MuRongPIG/Proxy-Master/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt"),
    ("text", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/https/data.txt"),
    # Other aggregators
    ("text", "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/protocols/http/data.txt"),
    ("text", "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/protocols/https/data.txt"),
    ("text", "https://openproxy.space/list/http"),
    ("text", "https://proxyspace.pro/http.txt"),
    ("text", "https://proxyspace.pro/https.txt"),
    ("text", "https://rootjazz.com/proxies/proxies.txt"),
    ("text", "https://raw.githubusercontent.com/officialputuid/KangProxy/KangProxy/http/http.txt"),
    ("text", "https://raw.githubusercontent.com/officialputuid/KangProxy/KangProxy/https/https.txt"),
    # HTML lists (ip:port extracted by regex)
    ("text", "https://free-proxy-list.net/"),
    ("text", "https://www.sslproxies.org/"),
    ("text", "https://www.us-proxy.org/"),
    ("text", "https://freeproxylist.cc/servers"),
    ("text", "https://www.proxy-list.download/api/v2/get?l=en&t=http"),
    ("text", "https://www.proxy-list.download/api/v2/get?l=en&t=https"),
    ("text", "https://api.openproxylist.xyz/http.txt"),
    ("text", "https://multiproxy.org/txt_all/proxy.txt"),
    ("text", "https://raw.githubusercontent.com/Anonym0usWork1221/Free-Proxies/main/proxy_files/http_proxies.txt"),
    ("text", "https://raw.githubusercontent.com/Anonym0usWork1221/Free-Proxies/main/proxy_files/https_proxies.txt"),
    ("text", "https://raw.githubusercontent.com/zevtyardt/proxy-list/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/saschazesiger/Free-Proxies/master/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/rdavydov/proxy-list/main/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/rdavydov/proxy-list/main/proxies_anonymous/http.txt"),
    ("text", "https://raw.githubusercontent.com/proxy4parsing/proxy-list/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/caliwyr/Free-Proxy-List/main/HTTP.txt"),
    ("text", "https://raw.githubusercontent.com/caliwyr/Free-Proxy-List/main/HTTPS.txt"),
    ("text", "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/http.txt"),
    ("text", "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/https.txt"),
    ("text", "https://raw.githubusercontent.com/Volodichev/proxy-list/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/SevenworksDev/proxy-list/main/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/SevenworksDev/proxy-list/main/proxies/https.txt"),
    ("text", "https://raw.githubusercontent.com/Vann-Dev/proxy-list/main/proxies/http.txt"),
    ("text", "https://raw.githubusercontent.com/Vann-Dev/proxy-list/main/proxies/https.txt"),
    ("text", "https://raw.githubusercontent.com/zloi-user/hideip.me/main/http.txt"),
    ("text", "https://raw.githubusercontent.com/zloi-user/hideip.me/main/https.txt"),
    ("text", "https://proxylist.icu/proxy/1"),
    ("text", "https://proxylist.icu/proxy/2"),
]

_IPPORT = re.compile(r"(?P<ip>(?:\d{1,3}\.){3}\d{1,3}):(?P<port>\d{2,5})")
_PROTO = re.compile(r"^https?://", re.I)


def _normalize(raw: str) -> str | None:
    s = raw.strip()
    if not s or s.startswith("#"):
        return None
    # allow protocol://ip:port or ip:port
    s = s.replace("\r", "")
    m = _IPPORT.search(s)
    if not m:
        return None
    ip = m.group("ip")
    try:
        port = int(m.group("port"))
    except ValueError:
        return None
    if port < 1 or port > 65535:
        return None
    parts = ip.split(".")
    if len(parts) != 4:
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 or n > 255 for n in nums):
        return None
    if nums[0] in (0, 10, 127, 255):
        return None
    # prefer http:// scheme for aiohttp proxy usage; https proxies still work as http tunnel
    return f"http://{ip}:{port}"


def _parse_text(body: str) -> list[str]:
    out: list[str] = []
    for line in body.replace("\r", "\n").split("\n"):
        p = _normalize(line)
        if p:
            out.append(p)
    return out


def _parse_geonode(payload: object) -> list[str]:
    out: list[str] = []
    if not isinstance(payload, dict):
        return out
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        ip = str(item.get("ip") or "").strip()
        port = str(item.get("port") or "").strip()
        if ip and port:
            p = _normalize(f"{ip}:{port}")
            if p:
                out.append(p)
    return out


async def _fetch_source(session: aiohttp.ClientSession, kind: str, url: str) -> list[str]:
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                return []
            if kind == "geonode":
                payload = await resp.json(content_type=None)
                return _parse_geonode(payload)
            body = await resp.text(errors="ignore")
            return _parse_text(body)
    except Exception:
        return []


def _source_label(url: str) -> str:
    """Short readable name for the panel: host, or repo for raw lists."""
    from urllib.parse import urlparse
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host == "raw.githubusercontent.com":
        parts = [part for part in parsed.path.split("/") if part]
        return "/".join(parts[:2]) if len(parts) >= 2 else host
    if host == "cdn.jsdelivr.net":
        parts = [part for part in parsed.path.split("/") if part]
        return "/".join(parts[2:4]) if len(parts) >= 4 else host
    return host


async def scrape_report(limit: int = MAX_POOL) -> tuple[list[str], list[dict]]:
    """Fetch every source, dedupe, and report how many lines each gave."""
    timeout = aiohttp.ClientTimeout(total=20)
    connector = aiohttp.TCPConnector(ssl=False, limit=20)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        results = await asyncio.gather(
            *[_fetch_source(session, kind, url) for kind, url in SOURCES],
            return_exceptions=True,
        )
    seen: set[str] = set()
    out: list[str] = []
    counts: dict[str, int] = {}
    for (kind, url), res in zip(SOURCES, results):
        count = len(res) if isinstance(res, list) else 0
        if count:
            label = _source_label(url)
            counts[label] = counts.get(label, 0) + count
        if isinstance(res, Exception) or not res:
            continue
        for proxy in res:
            if proxy in seen:
                continue
            seen.add(proxy)
            out.append(proxy)
    random.shuffle(out)
    if len(out) > limit:
        out = out[:limit]
    per_source = [{"source": name, "raw": count} for name, count in counts.items()]
    per_source.sort(key=lambda item: item["raw"], reverse=True)
    log.info("proxy scrape: %s unique from %s sources", len(out), len(SOURCES))
    return out, per_source


async def scrape(limit: int = MAX_POOL) -> list[str]:
    """Fetch proxies from all sources, dedupe, shuffle."""
    items, _ = await scrape_report(limit)
    return items


async def _check_one(session: aiohttp.ClientSession, proxy: str) -> str | None:
    # probe: must actually reach telegram support page through proxy
    try:
        async with session.get(
            "https://telegram.org/support?setln=ru",
            proxy=proxy,
            timeout=aiohttp.ClientTimeout(total=VALIDATE_TIMEOUT),
            allow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as resp:
            body = await resp.text(errors="ignore")
            if resp.status == 200 and ("telegram" in body.lower() or "support" in body.lower()):
                return proxy
    except Exception:
        return None
    return None


async def validate(proxies: list[str], max_good: int = 120, concurrency: int = 120) -> list[str]:
    """Keep proxies that can actually reach telegram.org (bounded by time)."""
    if not proxies:
        return []
    good: list[str] = []
    sem = asyncio.Semaphore(concurrency)
    connector = aiohttp.TCPConnector(ssl=False, limit=concurrency)
    timeout = aiohttp.ClientTimeout(total=VALIDATE_TIMEOUT + 2)
    started = time.time()

    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        async def one(p: str) -> None:
            if len(good) >= max_good or (time.time() - started) > VALIDATE_BUDGET:
                return
            async with sem:
                if len(good) >= max_good or (time.time() - started) > VALIDATE_BUDGET:
                    return
                res = await _check_one(session, p)
                if res:
                    good.append(res)

        chunk = 300
        for i in range(0, min(len(proxies), 1200), chunk):
            if len(good) >= max_good or (time.time() - started) > VALIDATE_BUDGET:
                break
            await asyncio.gather(*[one(p) for p in proxies[i:i + chunk]], return_exceptions=True)
    log.info("proxy validate: %s good (%.1fs)", len(good), time.time() - started)
    return good


async def get_pool(force: bool = False, min_good: int = 20) -> list[str]:
    """Return a cached pool of working proxies for the web method."""
    global _last
    async with _lock:
        now = time.time()
        items = list(_cache.get("items") or [])
        if not force and items and now - float(_cache.get("ts") or 0) < CACHE_TTL:
            return items
        started = time.time()
        raw, per_source = await scrape_report()
        if not raw:
            return items
        good = await validate(raw, max_good=VALIDATE_MAX_GOOD, concurrency=150)
        # only working proxies; no raw fallback (raw fallback was causing 1/60)
        if not good:
            log.warning("proxy validation found 0 working proxies")
        if good:
            random.shuffle(good)
            _cache["items"] = good
            _cache["ts"] = now
        _last = {
            "ts": now,
            "raw": len(raw),
            "good": len(good),
            "elapsed": round(time.time() - started, 1),
            "sources_tried": len(SOURCES),
            "sources_ok": len(per_source),
            "per_source": per_source,
        }
        return list(_cache.get("items") or [])


async def refresh() -> dict:
    """Force a full scrape + validation and return the panel state."""
    await get_pool(force=True)
    return status()


def status() -> dict:
    """Everything the admin proxy panel needs, without touching the network."""
    items = list(_cache.get("items") or [])
    ts = float(_cache.get("ts") or 0)
    return {
        "pool": len(items),
        "age": int(time.time() - ts) if ts else 0,
        "cached": bool(ts and items),
        "last": dict(_last),
    }
