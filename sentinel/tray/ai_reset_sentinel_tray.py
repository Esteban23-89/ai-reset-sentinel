#!/usr/bin/env python3
"""Passive KDE/GTK system tray indicator for AI Reset Sentinel.

Reads local JSON state every 15 seconds, and within 2 seconds of new alerts.
Makes zero network requests, holds zero credentials, and never blinks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3, GLib, Gtk  # noqa: E402

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "ai-reset-sentinel"
LATEST_JSON = STATE_DIR / "latest_alerts.json"
STATE_JSON = STATE_DIR / "state.json"
REVIEWED_JSON = STATE_DIR / "reviewed_alerts.json"
CLI = Path.home() / ".local" / "bin" / "ai-reset-sentinel"
DASHBOARD_HTML = STATE_DIR / "dashboard.html"
AUTOSTART_FILE = Path.home() / ".config" / "autostart" / "ai-reset-sentinel-tray.desktop"

ICON_ALERT = "ai-reset-sentinel"
ICON_CALM = "ai-reset-sentinel-calm"
POLL_SECONDS = 15
WATCH_SECONDS = 2
PROBE_SECONDS = 10
WATCH_UNIT = "ai-reset-sentinel-watch.service"
_URL_RE = re.compile(r"https?://\S+")
_CATEGORY_LABELS = {
    "reinicio_global_inminente": "Posible reinicio próximo",
    "reinicio_global_reciente": "Reinicio confirmado",
    "reinicio_cuota_detectado": "Reinicio real en tu cuota",
    "bono_o_credito_gratis": "Crédito / bono gratis",
    "cambio_de_limite": "Cambio de límite",
    "rumor_o_pista": "Rumor sin confirmar",
}


def _load_json(path: Path) -> dict:
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        if path.stat().st_size > 2 * 1024 * 1024:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _short_provider(raw: str) -> str:
    low = raw.strip().lower()
    if "codex" in low or "openai" in low:
        return "Codex"
    if "gemini" in low or "antigravity" in low:
        return "Antigravity"
    if "claude" in low or "anthropic" in low:
        return "Claude"
    return raw.strip().capitalize() or "IA"


def _last_check_time() -> str:
    try:
        if STATE_JSON.is_file():
            dt = datetime.fromtimestamp(STATE_JSON.stat().st_mtime)
            return dt.strftime("%H:%M")
    except OSError:
        pass
    return ""


def _is_actionable(alert: dict) -> bool:
    cat = str(alert.get("categoria") or "").strip().lower()
    sev = str(alert.get("severity") or alert.get("urgencia") or "").strip().lower()
    if cat in ("reinicio_global_inminente", "reinicio_cuota_detectado"):
        return True
    if cat == "reinicio_global_reciente" and sev in ("critica", "alta"):
        return True
    return False


def upcoming_alerts() -> tuple[list[dict], list[dict]]:
    """Return (all actionable alerts, actionable not reviewed). A new deadline reopens an alert."""
    alerts = _load_json(LATEST_JSON).get("alerts")
    marks = _load_json(REVIEWED_JSON).get("reviewed")
    marks = marks if isinstance(marks, dict) else {}
    upcoming = [
        a for a in (alerts if isinstance(alerts, list) else [])
        if isinstance(a, dict) and _is_actionable(a)
    ]
    pending = [
        a for a in upcoming
        if a.get("key") not in marks or marks[a.get("key")] != a.get("deadline_utc")
    ]
    return upcoming, pending


def _alert_reason(alert: dict) -> str:
    cat = str(alert.get("categoria") or "").strip().lower()
    return _CATEGORY_LABELS.get(cat, "Reinicio de cuota")


def compute_status() -> tuple[str, str]:
    """Return (icon_name, concise_status_label)."""
    latest = _load_json(LATEST_JSON)
    state = _load_json(STATE_JSON)
    alerts = latest.get("alerts") if isinstance(latest.get("alerts"), list) else []
    upcoming, pending = upcoming_alerts()
    sources_ok = state.get("sources_ok") if isinstance(state.get("sources_ok"), list) else []
    sources_failed = state.get("sources_failed") if isinstance(state.get("sources_failed"), dict) else {}
    stamp = _last_check_time()
    suffix = f" · {stamp}" if stamp else ""

    if not latest and not state:
        return ICON_CALM, "Esperando primera revisión"

    if pending:
        top = pending[0]
        prov = _short_provider(str(top.get("provider") or "IA"))
        return ICON_ALERT, f"Alerta · {prov} · {_alert_reason(top)}{suffix}"

    if sources_failed and not sources_ok:
        return ICON_ALERT, f"Sin internet o fuentes caídas{suffix}"

    if sources_failed:
        return ICON_CALM, f"Aviso · {len(sources_failed)} fuente(s) con error{suffix}"

    if upcoming:
        top = upcoming[0]
        prov = _short_provider(str(top.get("provider") or "IA"))
        return ICON_CALM, f"Revisado · {prov} · {_alert_reason(top)}{suffix}"

    return ICON_CALM, f"Sin reinicios próximos · {len(sources_ok) or len(alerts)} OK{suffix}"


def _alerts_signature() -> tuple:
    try:
        meta = os.lstat(LATEST_JSON)
    except OSError:
        return ()
    return meta.st_mtime_ns, meta.st_ino, meta.st_size


class WatcherProbe:
    """Ask systemd whether the live watcher runs, without ever waiting on the GTK loop."""

    def __init__(self) -> None:
        self.label = "Vigilante en vivo: sin dato"
        self._process = None
        self._started = float("-inf")

    def poll(self) -> str:
        now = time.monotonic()
        if self._process is not None:
            code = self._process.poll()
            if code is not None:
                self.label = "Vigilante en vivo: " + ("activo" if code == 0 else "detenido")
                self._process = None
            elif now - self._started >= PROBE_SECONDS:
                self._process.kill()  # reaped by a later poll
                self.label = "Vigilante en vivo: sin dato"
                return self.label
        if self._process is None and now - self._started >= PROBE_SECONDS:
            systemctl = shutil.which("systemctl")
            if systemctl:
                try:
                    self._process = subprocess.Popen(
                        [systemctl, "--user", "is-active", WATCH_UNIT],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._started = now
                except OSError:
                    self.label = "Vigilante en vivo: sin dato"
        return self.label


def _autostart_command() -> str:
    """Return an absolute command path so autostart never depends on $PATH."""
    wrapper = Path.home() / ".local" / "bin" / "ai-reset-sentinel-tray"
    if wrapper.is_file():
        return str(wrapper)
    return str(Path(__file__).resolve())


def _write_autostart(enabled: bool) -> None:
    if os.name == "nt":
        # Windows: HKCU Run key always stores the absolute executable path.
        import winreg  # type: ignore[import-not-found]
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                import sys
                exe = str(Path(sys.executable).resolve())
                winreg.SetValueEx(key, "AIResetSentinel", 0, winreg.REG_SZ, f'"{exe}"')
            else:
                try:
                    winreg.DeleteValue(key, "AIResetSentinel")
                except FileNotFoundError:
                    pass
        return

    if enabled:
        AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
        cmd = _autostart_command()
        AUTOSTART_FILE.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=AI Reset Sentinel Tray\n"
            "Comment=Ícono pasivo en la bandeja del sistema para AI Reset Sentinel\n"
            f'Exec="{cmd}"\n'
            "Icon=ai-reset-sentinel\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )
    else:
        AUTOSTART_FILE.unlink(missing_ok=True)


class SentinelTray:
    def __init__(self) -> None:
        icon, label = compute_status()
        self._checking = False
        self._prev_mtime = self._state_mtime()
        self._alerts_seen = _alerts_signature()
        self._watcher = WatcherProbe()

        self.indicator = AyatanaAppIndicator3.Indicator.new(
            "ai-reset-sentinel-tray",
            icon,
            AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS,
        )
        # Always ACTIVE (never ATTENTION) so KDE Plasma never blinks the icon.
        self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title("AI Reset Sentinel")

        self.menu = Gtk.Menu()

        self.status_item = Gtk.MenuItem(label=label)
        self.status_item.set_sensitive(False)
        self.menu.append(self.status_item)
        self.watch_item = Gtk.MenuItem(label=self._watcher.poll())
        self.watch_item.set_sensitive(False)
        self.menu.append(self.watch_item)
        self.menu.append(Gtk.SeparatorMenuItem())

        self._pending_keys: list[str] = []
        self.review_item = Gtk.MenuItem(label="Marcar como revisado")
        self.review_item.connect("activate", self.on_mark_reviewed)
        self.menu.append(self.review_item)
        self._update_review_item()

        open_item = Gtk.MenuItem(label="Abrir dashboard")
        open_item.connect("activate", self.on_open_dashboard)
        self.menu.append(open_item)

        self.check_item = Gtk.MenuItem(label="Revisar ahora")
        self.check_item.connect("activate", self.on_check_now)
        self.menu.append(self.check_item)

        folder_item = Gtk.MenuItem(label="Abrir carpeta de datos")
        folder_item.connect("activate", self.on_open_folder)
        self.menu.append(folder_item)

        self.menu.append(Gtk.SeparatorMenuItem())
        self.autostart_item = Gtk.CheckMenuItem(label="Iniciar con el sistema")
        self.autostart_item.set_active(AUTOSTART_FILE.exists())
        self.autostart_item.connect("toggled", self.on_toggle_autostart)
        self.menu.append(self.autostart_item)

        quit_item = Gtk.MenuItem(label="Cerrar ícono (timer sigue activo)")
        quit_item.connect("activate", self.on_quit)
        self.menu.append(quit_item)

        self.menu.show_all()
        self.indicator.set_menu(self.menu)

        GLib.timeout_add_seconds(POLL_SECONDS, self.refresh)
        GLib.timeout_add_seconds(WATCH_SECONDS, self.watch_tick)

    def watch_tick(self) -> bool:
        signature = _alerts_signature()
        if signature != self._alerts_seen:
            self._alerts_seen = signature
            self.refresh()
        self.watch_item.set_label(self._watcher.poll())
        return True

    @staticmethod
    def _state_mtime() -> float:
        try:
            return STATE_JSON.stat().st_mtime if STATE_JSON.is_file() else 0.0
        except OSError:
            return 0.0

    def _update_review_item(self) -> None:
        upcoming, pending = upcoming_alerts()
        self._pending_keys = [a["key"] for a in pending if isinstance(a.get("key"), str) and a["key"]]
        count = len(self._pending_keys)
        if count:
            label = "Marcar como revisado" + (f" ({count} alertas)" if count > 1 else "")
        else:
            label = "✓ Revisado" if upcoming else "Nada por revisar"
        self.review_item.set_label(label)
        self.review_item.set_sensitive(bool(count))

    def on_mark_reviewed(self, _widget) -> None:
        # Only the alerts shown in the menu: one that arrives meanwhile stays red.
        command = [str(CLI), "mark-reviewed"] + [f"--key={key}" for key in self._pending_keys]
        try:
            done = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            failed = done.returncode != 0
        except (OSError, subprocess.SubprocessError):
            failed = True
        self.refresh()
        if failed:
            self.status_item.set_label("No se pudo guardar la revisión")

    def refresh(self) -> bool:
        icon, label = compute_status()
        self.indicator.set_icon_full(icon, label)
        self._update_review_item()
        # Keep ACTIVE always — red eyes show alert state without blinking.
        self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        if self._checking:
            if self._state_mtime() > self._prev_mtime:
                self._checking = False
                self.check_item.set_label("Revisar ahora")
                self.check_item.set_sensitive(True)
                self.status_item.set_label(label)
        else:
            self.status_item.set_label(label)
        return True

    def _finish_check_poll(self, attempts_left: int) -> bool:
        if not self._checking:
            return False
        if self._state_mtime() > self._prev_mtime or attempts_left <= 0:
            self._checking = False
            self.check_item.set_label("Revisar ahora")
            self.check_item.set_sensitive(True)
            self.refresh()
            return False
        self.status_item.set_label("Revisando fuentes públicas…")
        GLib.timeout_add_seconds(2, self._finish_check_poll, attempts_left - 1)
        return False

    def on_open_dashboard(self, _widget) -> None:
        target = DASHBOARD_HTML if DASHBOARD_HTML.exists() else STATE_DIR
        xdg = shutil.which("xdg-open")
        if xdg:
            subprocess.Popen([xdg, str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def on_open_folder(self, _widget) -> None:
        xdg = shutil.which("xdg-open")
        if xdg and STATE_DIR.exists():
            subprocess.Popen([xdg, str(STATE_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def on_check_now(self, _widget) -> None:
        if self._checking:
            return
        systemctl = shutil.which("systemctl")
        if not systemctl:
            self.status_item.set_label("Error: systemctl no disponible")
            return
        self._prev_mtime = self._state_mtime()
        self._checking = True
        self.check_item.set_label("Revisando…")
        self.check_item.set_sensitive(False)
        self.status_item.set_label("Revisando fuentes públicas…")
        subprocess.Popen(
            [systemctl, "--user", "start", "--no-block", "ai-reset-sentinel.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        GLib.timeout_add_seconds(2, self._finish_check_poll, 10)

    def on_toggle_autostart(self, widget: Gtk.CheckMenuItem) -> None:
        try:
            _write_autostart(widget.get_active())
        except OSError:
            self.status_item.set_label("Error al cambiar inicio automático")

    def on_quit(self, _widget) -> None:
        Gtk.main_quit()


def main() -> int:
    SentinelTray()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
