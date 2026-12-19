"""HTTP with retries, backoff and an on-disk cache for immutable archive files."""

import time
from pathlib import Path

import requests

from pipeline import config

_session = None


def session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers["User-Agent"] = config.USER_AGENT
    return _session


class NotPublished(Exception):
    """The archive has no file at this URL (404): not yet published, or never."""


def get(url: str, params: dict | None = None, attempts: int = 4) -> requests.Response:
    """GET with exponential backoff on network errors and 5xx/429.

    A 404 raises NotPublished at once (retrying cannot make a file exist); any
    other 4xx raises immediately too, because it means the request is wrong or
    refused (451 = the futures API refusing a US address) and retrying is noise.
    """
    delay = 1.0
    last_error = None
    for attempt in range(attempts):
        try:
            response = session().get(url, params=params, timeout=config.TIMEOUT_SECONDS)
        except requests.RequestException as exc:   # network-level: retry
            last_error = exc
        else:
            if response.status_code == 404:
                raise NotPublished(url)
            if response.status_code == 429 or response.status_code >= 500:
                last_error = requests.HTTPError(f"{response.status_code} for {url}")
            else:
                response.raise_for_status()
                return response
        if attempt < attempts - 1:
            time.sleep(delay)
            delay *= 2
    raise last_error


def cached_download(url: str, dest: Path, immutable: bool = True) -> Path:
    """Download `url` to `dest` unless an immutable copy is already cached.

    Monthly archive files never change once published, so they are fetched
    once. Daily files for the current month are re-fetched (immutable=False)
    only if missing: a published daily file is also final.
    """
    if dest.exists() and dest.stat().st_size > 0 and immutable:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    response = get(url)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(response.content)
    tmp.replace(dest)
    time.sleep(config.REQUEST_GAP_SECONDS)
    return dest
