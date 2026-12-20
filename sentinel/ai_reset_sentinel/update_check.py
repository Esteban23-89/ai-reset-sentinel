"""Passive release metadata check. Never follow asset links."""
import http.client
import json
import re
import zlib

from . import net

MAX_METADATA = 128 * 1024


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError("versión inválida")
    return tuple(map(int, value.removeprefix("v").split(".")))


def check_for_update(current_version, repo="Esteban23-89/ai-reset-sentinel", fetcher=None):
    """Return the original release tag and its GitHub page, or None on failure.

    An injected fetcher takes the API URL and returns response bytes.
    """
    try:
        current = _version(current_version)
        if not re.fullmatch(r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9_.-]+", repo):
            return None
        endpoint = f"https://api.github.com/repos/{repo}/releases/latest"
        if fetcher is None:
            raw = net.fetch(endpoint, timeout=3, max_bytes=MAX_METADATA, follow_redirects=False)
        else:
            raw = fetcher(endpoint)
        if not isinstance(raw, bytes) or len(raw) > MAX_METADATA:
            return None
        data = json.loads(raw)
        tag = data["tag_name"]
        latest = _version(tag)
        url = f"https://github.com/{repo}/releases/tag/{tag}"
        if data["html_url"] != url:
            return None
        return {"update_available": latest > current, "latest": tag, "url": url}
    except (OSError, http.client.HTTPException, EOFError, zlib.error, ValueError,
            TypeError, KeyError, RuntimeError):
        return None
