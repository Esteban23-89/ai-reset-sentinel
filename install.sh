#!/usr/bin/env bash
# Instalador local de AI Reset Sentinel para Linux (sin sudo).
set -euo pipefail

: "${HOME:?HOME no está definido}"

APP_ID="ai-reset-sentinel"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
SHARE_DIR="$HOME/.local/share/ai-reset-sentinel"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/ai-reset-sentinel"

ACTION="install"
NO_AUTOSTART=0

info() { printf '[ai-reset-sentinel] %s\n' "$*"; }
ok() { printf '  ✓ %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*" >&2; }
fail() { printf '  ✗ %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Uso: ./install.sh [opciones]

Instala AI Reset Sentinel en tu usuario (sin sudo):
  - copia el programa en ~/.local/share/ai-reset-sentinel
  - crea el comando ~/.local/bin/ai-reset-sentinel
  - instala el temporizador systemd --user (cada 15 minutos)
  - añade el icono SVG y el acceso directo en Utilidades
  - añade el icono de bandeja solo si Gtk + AyatanaAppIndicator3 están disponibles

Opciones:
  --no-autostart   Instala los archivos pero no activa el temporizador ni el inicio automático.
  --uninstall      Desinstala todo lo anterior (temporizador, comandos, iconos, datos locales).
  -h, --help       Muestra esta ayuda.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --uninstall) ACTION="uninstall" ;;
    --no-autostart) NO_AUTOSTART=1 ;;
    -h|--help) usage; exit 0 ;;
    *) fail "Opción no reconocida: $1 (usa --help)" ;;
  esac
  shift
done

have_user_systemd() {
  command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
}

remove_path() {
  if [ -e "$1" ] || [ -L "$1" ]; then
    rm -rf -- "$1"
  fi
}

uninstall_app() {
  info "Desinstalando AI Reset Sentinel…"

  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now ai-reset-sentinel.timer >/dev/null 2>&1 || true
    systemctl --user stop ai-reset-sentinel.service >/dev/null 2>&1 || true
  fi

  remove_path "$UNIT_DIR/ai-reset-sentinel.service"
  remove_path "$UNIT_DIR/ai-reset-sentinel.timer"
  remove_path "$BIN_DIR/ai-reset-sentinel"
  remove_path "$BIN_DIR/ai-reset-sentinel-dashboard"
  remove_path "$BIN_DIR/ai-reset-sentinel-tray"
  remove_path "$APP_DIR/ai-reset-sentinel.desktop"
  remove_path "$AUTOSTART_DIR/ai-reset-sentinel-tray.desktop"
  remove_path "$ICON_DIR/ai-reset-sentinel.svg"
  remove_path "$ICON_DIR/ai-reset-sentinel-alert.svg"
  remove_path "$ICON_DIR/ai-reset-sentinel-calm.svg"
  remove_path "$SHARE_DIR"
  remove_path "$STATE_DIR"
  remove_path "$HOME/.config/autostart/ai-reset-sentinel-tray.desktop"

  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload >/dev/null 2>&1 || true
  fi

  ok "Desinstalado. Se eliminaron comandos, temporizador, iconos y datos locales."
}

install_app() {
  info "Instalando AI Reset Sentinel en $HOME …"

  command -v python3 >/dev/null 2>&1 || fail "Falta python3. Instálalo con el gestor de paquetes de tu distribución."
  if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    fail "Se necesita Python 3.11 o superior (tienes $(python3 --version 2>&1))."
  fi

  [ -d "$SCRIPT_DIR/sentinel/ai_reset_sentinel" ] || fail "No se encontró el código fuente en $SCRIPT_DIR/sentinel."
  [ -d "$SCRIPT_DIR/sentinel/systemd" ] || fail "No se encontraron las unidades systemd en $SCRIPT_DIR/sentinel/systemd."

  mkdir -p "$BIN_DIR" "$SHARE_DIR" "$UNIT_DIR" "$APP_DIR" "$ICON_DIR"
  mkdir -p -m 700 "$STATE_DIR"

  rm -rf -- "$SHARE_DIR/ai_reset_sentinel"
  cp -R -- "$SCRIPT_DIR/sentinel/ai_reset_sentinel" "$SHARE_DIR/ai_reset_sentinel"
  ok "Programa copiado a $SHARE_DIR"

  cat > "$SHARE_DIR/run_sentinel.py" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_reset_sentinel.cli import main

raise SystemExit(main())
PY

  cat > "$BIN_DIR/ai-reset-sentinel" <<'SH'
#!/usr/bin/env bash
exec python3 -B "$HOME/.local/share/ai-reset-sentinel/run_sentinel.py" "$@"
SH
  chmod 755 "$BIN_DIR/ai-reset-sentinel"
  ok "Comando instalado: $BIN_DIR/ai-reset-sentinel"

  cat > "$BIN_DIR/ai-reset-sentinel-dashboard" <<'SH'
#!/usr/bin/env bash
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/ai-reset-sentinel"
"$HOME/.local/bin/ai-reset-sentinel" check --notify none --state-dir "$state_dir" >/dev/null 2>&1 || true
if command -v xdg-open >/dev/null 2>&1 && [ -f "$state_dir/dashboard.html" ]; then
  exec xdg-open "$state_dir/dashboard.html"
fi
printf 'Abre el tablero en: %s/dashboard.html\n' "$state_dir" >&2
SH
  chmod 755 "$BIN_DIR/ai-reset-sentinel-dashboard"

  cat > "$APP_DIR/ai-reset-sentinel.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AI Reset Sentinel
Comment=Avisos de solo lectura sobre reinicios de cuota de IA
Exec="$BIN_DIR/ai-reset-sentinel-dashboard"
Icon=ai-reset-sentinel
Terminal=false
Categories=Utility;
StartupNotify=false
EOF
  ok "Acceso directo instalado en Utilidades"

  for icon in ai-reset-sentinel.svg ai-reset-sentinel-alert.svg ai-reset-sentinel-calm.svg; do
    if [ -f "$SCRIPT_DIR/assets/$icon" ]; then
      cp -- "$SCRIPT_DIR/assets/$icon" "$ICON_DIR/$icon"
    fi
  done
  ok "Icono SVG instalado en $ICON_DIR"

  if command -v notify-send >/dev/null 2>&1; then
    ok "notify-send disponible para notificaciones de escritorio"
  else
    warn "No se encontró notify-send (libnotify). El centinela funcionará, pero sin avisos de escritorio."
  fi

  cp -- "$SCRIPT_DIR/sentinel/systemd/ai-reset-sentinel.service" "$UNIT_DIR/ai-reset-sentinel.service"
  cp -- "$SCRIPT_DIR/sentinel/systemd/ai-reset-sentinel.timer" "$UNIT_DIR/ai-reset-sentinel.timer"
  ok "Unidades systemd --user instaladas en $UNIT_DIR"

  local tray_available=0
  if python3 -c 'import gi; gi.require_version("Gtk", "3.0"); gi.require_version("AyatanaAppIndicator3", "0.1"); from gi.repository import AyatanaAppIndicator3, Gtk' >/dev/null 2>&1; then
    tray_available=1
    cp -- "$SCRIPT_DIR/sentinel/tray/ai_reset_sentinel_tray.py" "$SHARE_DIR/ai_reset_sentinel_tray.py"
    cat > "$BIN_DIR/ai-reset-sentinel-tray" <<'SH'
#!/usr/bin/env bash
exec python3 -B "$HOME/.local/share/ai-reset-sentinel/ai_reset_sentinel_tray.py" "$@"
SH
    chmod 755 "$BIN_DIR/ai-reset-sentinel-tray"

    if [ "$NO_AUTOSTART" -eq 0 ]; then
      mkdir -p "$AUTOSTART_DIR"
      cat > "$AUTOSTART_DIR/ai-reset-sentinel-tray.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AI Reset Sentinel Tray
Comment=Icono pasivo en la bandeja del sistema para AI Reset Sentinel
Exec="$BIN_DIR/ai-reset-sentinel-tray"
Icon=ai-reset-sentinel
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
      ok "Icono de bandeja opcional instalado (se iniciará con la sesión)"
    else
      ok "Icono de bandeja opcional instalado (sin inicio automático)"
    fi
  else
    warn "Icono de bandeja omitido: falta gi + AyatanaAppIndicator3 (opcional)."
  fi

  if [ "$NO_AUTOSTART" -eq 1 ]; then
    info "Instalado sin activar el temporizador (--no-autostart)."
    info "Para activarlo: systemctl --user daemon-reload && systemctl --user enable --now ai-reset-sentinel.timer"
  elif have_user_systemd; then
    systemctl --user daemon-reload
    systemctl --user enable --now ai-reset-sentinel.timer
    ok "Temporizador activado: revisión cada 15 minutos (0 MB RAM en reposo)"
  else
    warn "No se detectó systemd --user activo; las unidades quedaron copiadas pero sin activar."
    warn "Actívalas en tu sesión con: systemctl --user daemon-reload && systemctl --user enable --now ai-reset-sentinel.timer"
  fi

  if [ "$tray_available" -eq 1 ] && [ "$NO_AUTOSTART" -eq 0 ]; then
    info "Puedes abrir el icono ahora con: ai-reset-sentinel-tray"
  fi

  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) warn "Añade $BIN_DIR a tu PATH para usar el comando desde cualquier terminal." ;;
  esac

  info "Listo. Comprueba con: ai-reset-sentinel check --dry-run --notify stdout"
  info "Desinstalar: ./install.sh --uninstall"
}

if [ "$ACTION" = "uninstall" ]; then
  uninstall_app
else
  install_app
fi
