"""Read-only quota readings from local T3 caches and Codex session logs.

Only ``timestamp`` and ``rate_limits`` are taken from the logs; no other content is
kept or printed. Nothing below a profile directory is followed through a symlink.
"""
import json
import os
import re
import stat
from datetime import UTC, datetime, timedelta

from . import quota_bridge
from .parsers import instant, iso

MAX_LINE = 256 * 1024
CHUNK = 64 * 1024
TAIL = 512 * 1024
POLL_BUDGET = 8 * 1024 * 1024
WALK_SECONDS = 6
HOT_SECONDS = 3600
MAX_FILES = 20000
MAX_READINGS = 32
CYCLE_SLACK = timedelta(minutes=10)
ROLLOUT_RE = re.compile(r"^rollout-[\w.\-]+\.jsonl$", re.ASCII)
ACCOUNT_NUMBER_RE = re.compile(r"\bCuenta (\d{1,3})\b")
ID_NUMBER_RE = re.compile(r"-(\d{1,3})$", re.ASCII)
KIND_BY_MINUTES = {300: "session", 10080: "weekly"}
WINDOW_LABELS = {"session": "Session", "weekly": "Weekly"}
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def read_t3_caches(directory=None):
    """Accounts from the T3 usage caches of Codex, Claude and Antigravity."""
    return quota_bridge.read_caches(directory, ("codex", "claudeAgent", "antigravity"))


def _number(account_id, label):
    match = ACCOUNT_NUMBER_RE.search(str(label or "")) or ID_NUMBER_RE.search(str(account_id or ""))
    return int(match[1]) if match else None


def canonicalize(accounts, latest):
    """Rename accounts and windows to the identifiers already present in ``latest``."""
    known = {}
    for entry in (latest or {}).values():
        if not isinstance(entry, dict):
            continue
        number = _number(entry.get("account_id"), entry.get("account_label"))
        if number is None or not entry.get("account_id"):
            continue
        group = known.setdefault((entry.get("provider"), number), {})
        group.setdefault(entry["account_id"], []).append(entry)

    result = []
    for account in accounts:
        number = _number(account.get("account_id"), account.get("account_label"))
        group = known.get((account.get("provider"), number))
        if not group:
            result.append(account)
            continue
        # Several historical ids for one account: keep the one seen most recently.
        account_id, entries = max(
            sorted(group.items()),
            key=lambda item: max(str(e.get("observed_at") or "") for e in item[1]))
        by_id = {e.get("window_id"): e for e in entries}
        windows = []
        for window in account.get("windows") or []:
            match = by_id.get(window.get("id"))
            if not match or match.get("kind") != window.get("kind"):
                same = [e for e in entries if e.get("kind") == window.get("kind")]
                only = sum(w.get("kind") == window.get("kind") for w in account["windows"]) == 1
                match = same[0] if len(same) == 1 and only else None
            if match:
                window = dict(window, id=match["window_id"],
                              label=match.get("window_label") or window.get("label"))
            windows.append(window)
        label = entries[0].get("account_label") or account.get("account_label")
        result.append(dict(account, account_id=account_id, account_label=label, windows=windows))
    return result


def _reading(line):
    """(timestamp, windows) for a Codex rate limit line, otherwise None."""
    if b'"token_count"' not in line or b'"rate_limits"' not in line:
        return None
    try:
        row = json.loads(line)
        payload = row["payload"]
        if row["type"] != "event_msg" or payload["type"] != "token_count":
            return None
        limits = payload["rate_limits"]
        if limits.get("limit_id") not in (None, "codex"):
            return None
        stamp = instant(row["timestamp"])
        windows = []
        for name in ("primary", "secondary"):
            window = limits.get(name)
            if not isinstance(window, dict):
                continue
            used = window.get("used_percent")
            if type(used) not in (int, float) or not 0 <= used <= 100:
                continue
            minutes = window.get("window_minutes")
            kind = KIND_BY_MINUTES.get(minutes, "other") if type(minutes) is int else "other"
            reset = window.get("resets_at")
            reset = (iso(datetime.fromtimestamp(reset, UTC))
                     if type(reset) in (int, float) and reset > 0 else None)
            windows.append({
                "id": name, "kind": kind, "label": WINDOW_LABELS.get(kind, name),
                "used_percent": round(float(used), 2), "resets_at": reset,
            })
        return (stamp, windows) if windows else None
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError, RecursionError):
        return None


def _mtime(folder, name):
    try:
        return os.stat(name, dir_fd=folder, follow_symlinks=False).st_mtime
    except OSError:
        return 0.0


def _current_cycle(readings):
    """Newest reading among those that belong to the latest cycle of every window."""
    newest_reset = {}
    for _, windows in readings:
        for w in windows:
            if w["resets_at"]:
                reset = instant(w["resets_at"])
                newest_reset[w["id"]] = max(reset, newest_reset.get(w["id"], reset))
    fresh = [r for r in readings
             if all(not w["resets_at"] or newest_reset[w["id"]] - instant(w["resets_at"]) <= CYCLE_SLACK
                    for w in r[1])]
    return (fresh or readings)[-1:]


class _Log:
    __slots__ = ("ino", "offset", "skipping", "mtime")

    def __init__(self, ino, offset=0, skipping=False, mtime=0.0):
        self.ino, self.offset, self.skipping, self.mtime = ino, offset, skipping, mtime


class CodexLogs:
    """Incremental reader of ``<home>/sessions/YYYY/MM/DD/rollout-*.jsonl``."""

    def __init__(self, homes):
        self.homes = {int(number): os.fspath(path) for number, path in dict(homes).items()}
        self._logs = {}       # (number, relative parts) -> _Log
        self._walked = {}     # number -> time of the last full walk
        self._primed = set()  # numbers that already have a baseline
        self.errors = 0

    def poll(self, now):
        """Accounts for the rate limit lines appended since the previous call."""
        now = instant(now)
        budget = POLL_BUDGET
        accounts = []
        for number, home in sorted(self.homes.items()):
            try:
                readings, budget = self._poll_home(number, home, now, budget)
            except OSError:
                self.errors += 1
                continue
            readings.sort(key=lambda r: r[0])
            if number not in self._primed:
                self._primed.add(number)
                readings = _current_cycle(readings) if readings else []
            for stamp, windows in readings[-MAX_READINGS:]:
                accounts.append({
                    "provider": "codex", "account_id": f"codex-{number}",
                    "account_label": f"Codex · Cuenta {number}", "source": "codex-logs",
                    "checked_at": iso(stamp), "windows": windows,
                })
        return accounts

    def _poll_home(self, number, home, now, budget):
        base = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
        try:
            root = os.open("sessions", _DIR_FLAGS, dir_fd=base)
        finally:
            os.close(base)
        readings = []
        try:
            stamp = now.timestamp()
            first = number not in self._walked
            full = first or not 0 <= stamp - self._walked[number] < WALK_SECONDS
            if full:
                self._walked[number] = stamp
                folders = self._all_days(root)
                wanted = None
            else:
                days = {(now + delta).astimezone(zone).strftime("%Y/%m/%d")
                        for delta in (timedelta(0), timedelta(days=-1))
                        for zone in (None, UTC)}
                folders = {tuple(day.split("/")) for day in days}
                wanted = {}
                for key, log in self._logs.items():
                    if key[0] == number and stamp - log.mtime < HOT_SECONDS:
                        folders.add(key[1][:3])
                        wanted.setdefault(key[1][:3], set()).add(key[1][3])
                recent = {tuple(day.split("/")) for day in days}
            seen = set()
            for parts in sorted(folders, reverse=first):
                try:
                    folder = self._open_dir(root, parts)
                except OSError:
                    continue
                try:
                    if wanted is None or parts in recent:
                        names = [n for n in os.listdir(folder) if ROLLOUT_RE.fullmatch(n)]
                    else:
                        names = list(wanted.get(parts, ()))
                    # First poll: newest first, so the budget goes to the current readings.
                    names = sorted(names, key=lambda n: _mtime(folder, n), reverse=True) if first else sorted(names)
                    for name in names:
                        key = (number, (*parts, name))
                        seen.add(key)
                        try:
                            budget = self._follow(folder, name, key, first, stamp, budget, readings)
                        except OSError:
                            self.errors += 1
                finally:
                    os.close(folder)
            if full:
                for key in [k for k in self._logs if k[0] == number and k not in seen]:
                    del self._logs[key]
        finally:
            os.close(root)
        return readings, budget

    @staticmethod
    def _all_days(root):
        folders = [()]
        for width in (4, 2, 2):
            found = []
            for parts in folders:
                try:
                    folder = CodexLogs._open_dir(root, parts)
                except OSError:
                    continue
                try:
                    found.extend((*parts, n) for n in os.listdir(folder)
                                 if len(n) == width and n.isascii() and n.isdigit())
                finally:
                    os.close(folder)
            folders = found
        return set(sorted(folders)[-MAX_FILES:])

    @staticmethod
    def _open_dir(root, parts):
        fd = os.dup(root)
        try:
            for part in parts:
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
        except OSError:
            os.close(fd)
            raise
        return fd

    def _follow(self, folder, name, key, first, stamp, budget, readings):
        meta = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid():
            return budget
        log = self._logs.get(key)
        fresh = log is None
        if fresh:
            if len(self._logs) >= MAX_FILES:
                # Full: a file written recently replaces the one written longest ago.
                if stamp - meta.st_mtime >= HOT_SECONDS:
                    return budget
                coldest = min(self._logs, key=lambda k: self._logs[k].mtime)
                if self._logs[coldest].mtime >= meta.st_mtime:
                    return budget
                del self._logs[coldest]
            log = self._logs[key] = _Log(meta.st_ino)
            if first:
                # History is never replayed later: it only serves the first baseline.
                if (stamp - meta.st_mtime >= HOT_SECONDS or budget <= 0) and meta.st_size:
                    log.offset, log.skipping = meta.st_size - 1, True
                elif meta.st_size > TAIL:
                    log.offset, log.skipping = meta.st_size - TAIL, True
        elif log.ino != meta.st_ino or meta.st_size < log.offset:
            log.ino, log.offset, log.skipping = meta.st_ino, 0, False
        log.mtime = meta.st_mtime
        if first and fresh and budget <= 0:
            budget_for_file = 1  # only finds the end of the last line
        else:
            budget_for_file = max(budget, TAIL + CHUNK) if first and budget > 0 else budget
        if meta.st_size <= log.offset or budget_for_file <= 0:
            return budget
        fd = os.open(name, _FILE_FLAGS, dir_fd=folder)
        try:
            meta = os.fstat(fd)
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                    or meta.st_ino != log.ino):
                return budget
            # Rewritten in place past the old offset: a line boundary no longer precedes it.
            if not fresh and log.offset and not log.skipping and os.pread(fd, 1, log.offset - 1) != b"\n":
                log.offset = 0
            used = budget_for_file - self._consume(fd, meta.st_size, log, budget_for_file, readings)
            return budget - used
        finally:
            os.close(fd)

    @staticmethod
    def _consume(fd, size, log, budget, readings):
        """Read complete lines; an unfinished one stays for the next call."""
        position, pending = log.offset, b""
        while position < size and budget > 0:
            chunk = os.pread(fd, min(CHUNK, size - position), position)
            if not chunk:
                break
            position += len(chunk)
            budget -= len(chunk)
            if log.skipping:
                end = chunk.find(b"\n")
                if end < 0:
                    log.offset = position
                    continue
                log.skipping = False
                chunk = chunk[end + 1:]
                log.offset = position - len(chunk)
            pending += chunk
            *lines, pending = pending.split(b"\n")
            for line in lines:
                log.offset += len(line) + 1
                if len(line) <= MAX_LINE and (reading := _reading(line)):
                    readings.append(reading)
            if len(readings) > 4 * MAX_READINGS:
                del readings[:-2 * MAX_READINGS]
            if len(pending) > MAX_LINE:
                log.offset, log.skipping, pending = position, True, b""
        return budget
