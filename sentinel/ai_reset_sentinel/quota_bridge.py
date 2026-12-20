import json
import re

from .net import fetch, validate_url


def parse_usage(data):
    obj = json.loads(data)
    if type(obj.get("version")) is not int or obj["version"] != 1:
        return None
    result = {}
    for account in obj["accounts"]:
        name = " ".join(str(account.get(k, "")) for k in ("id", "label", "providerInstanceId")).lower()
        match = re.search(r"codex|antigravity|claude|gemini|anthropic|openai", name)
        if not match:
            continue
        provider = {"gemini": "antigravity", "anthropic": "claude",
                    "openai": "codex"}.get(match[0], match[0])
        values = [w.get("usedPercent") for w in account["windows"]]
        valid = [x for x in values if type(x) in (int, float) and 0 <= x <= 100]
        if valid:
            # Most restrictive window per account, then the account with most headroom.
            result[provider] = min(result.get(provider, 100), max(valid))
    return result or None


def read_usage(url):
    if not url:
        return None
    try:
        validate_url(url, local=True)
        return parse_usage(fetch(url, local=True, timeout=2))
    except Exception:
        return None
