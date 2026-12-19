"""Polite fetcher: robots.txt, per-domain rate limit, honest User-Agent.
Never bypasses auth or technical protections.

Thread-safe: requests to DIFFERENT hosts may run in parallel, but each host has its own lock, so
requests to the SAME host are always sequential and spaced at least CRAWL_DELAY_SECONDS apart."""
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from core import config

_robots: dict[str, RobotFileParser | None] = {}
_robots_locks = defaultdict(threading.Lock)
_host_locks = defaultdict(threading.Lock)
_last_hit: dict[str, float] = {}
_meta_lock = threading.Lock()
_client = httpx.Client(timeout=config.HTTP_TIMEOUT, follow_redirects=True,
                       headers={"User-Agent": config.USER_AGENT},
                       limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))

MAX_WORKERS = 8


def _lock(table, key):
    with _meta_lock:
        return table[key]


def robots_allowed(url: str) -> bool:
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    with _lock(_robots_locks, base):          # fetch each robots.txt only once, even under threads
        if base not in _robots:
            rp = RobotFileParser()
            try:
                r = _client.get(base + "/robots.txt", timeout=10)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                    _robots[base] = rp
                else:
                    _robots[base] = None   # no robots.txt -> allowed
            except Exception:
                _robots[base] = None
    rp = _robots[base]
    return True if rp is None else rp.can_fetch(config.USER_AGENT, url)


def polite_get(url: str):
    """Returns (response|None, reason). reason in {'ok','robots','error:<msg>'}"""
    if not robots_allowed(url):
        return None, "robots"
    host = urlparse(url).netloc
    with _lock(_host_locks, host):            # same host: strictly one request at a time, spaced
        wait = config.CRAWL_DELAY_SECONDS - (time.time() - _last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            r = _client.get(url)
            return r, "ok"
        except Exception as e:
            return None, f"error:{e}"
        finally:
            _last_hit[host] = time.time()


def parallel_map(fn, items, workers=MAX_WORKERS):
    """Run fn over items concurrently (order preserved). Politeness per host is still enforced
    by polite_get's per-host lock."""
    items = list(items)
    if len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as ex:
        return list(ex.map(fn, items))
