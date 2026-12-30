# AI Reset Sentinel

[![Versión v0.3.1](https://img.shields.io/badge/Versi%C3%B3n-v0.3.1-blue.svg)](CHANGELOG.md)
[![Python 3.11+ stdlib](https://img.shields.io/badge/Python-3.11%2B%20stdlib-3776AB?logo=python&logoColor=white)](#instalar)
[![Solo lectura](https://img.shields.io/badge/Seguridad-Solo%20lectura-0A66C2)](#privacidad)
[![Licencia MIT](https://img.shields.io/badge/Licencia-MIT-yellow.svg)](LICENSE)

Te avisa en tu escritorio Linux cuando se reinicia tu cuota de **Codex**, **Claude** o **Antigravity**, y cuando se anuncian reinicios o créditos gratuitos. Gratis, sin dependencias y sin pedirte contraseñas.

## Qué hace

Tiene dos partes:

| Parte | Qué mira | Cuándo |
| --- | --- | --- |
| **Vigilante** (`watch`) | Tu cuota, en datos que ya están en tu equipo. | Siempre encendido; revisa cada 2 segundos. |
| **Temporizador** (`check`) | Anuncios públicos (páginas de estado, releases, blogs, rastreadores). | Cada 15 minutos. |

De dónde sale tu cuota:

- **Codex:** los registros de sesión de Codex (`~/.codex/sessions`) y las cachés de T3 Code.
- **Claude y Antigravity:** las cachés de T3 Code (`~/.t3/caches`).
- **Opcional:** un servicio tuyo en `127.0.0.1` que publique `/usage` (opción `--usage-url`).

Sin T3 Code ni `--usage-url`, de Claude y Antigravity solo recibirás los anuncios públicos.

Recibes un aviso por cuenta y ciclo. Si varias cuentas del mismo proveedor se reinician en pocos minutos, se actualiza el mismo aviso en lugar de abrir otro.

## Instalar

Necesitas Linux con `systemd --user` y Python 3.11 o superior. Para ver avisos, `notify-send` (libnotify).

```bash
git clone https://github.com/Esteban23-89/ai-reset-sentinel.git
cd ai-reset-sentinel
./install.sh
```

No usa `sudo`. Instala el comando en `~/.local/bin`, activa el temporizador y el vigilante, y añade un acceso directo y, si tu escritorio lo permite, un icono de bandeja.

| Opción | Efecto |
| --- | --- |
| `./install.sh --no-watch` | Sin vigilante: solo la revisión cada 15 minutos. |
| `./install.sh --no-autostart` | Copia los archivos sin activar nada. |
| `./install.sh --uninstall` | Quita todo, incluidas tus opciones y el historial. |

**Actualizar:** `git pull` y vuelve a ejecutar `./install.sh`. Se conservan el historial y tus opciones.

Comprueba que quedó funcionando:

```bash
systemctl --user status ai-reset-sentinel-watch.service
systemctl --user list-timers ai-reset-sentinel.timer
ai-reset-sentinel test-notify
```

> **Windows y macOS:** no están soportados. El programa usa funciones propias de Linux y hoy no se genera ningún `.exe`.

## Tus opciones

Edita `~/.config/ai-reset-sentinel/options.env`. Las actualizaciones no lo modifican.

```ini
AI_RESET_SENTINEL_CHECK_OPTS=--usage-url http://127.0.0.1:8787/usage
AI_RESET_SENTINEL_WATCH_OPTS=--codex-home 1=/ruta/a/.codex --codex-home 2=/ruta/a/.codex-2
```

- Usa rutas completas: en este archivo no se expande `~`.
- `--codex-home NUMERO=RUTA` sirve si tienes varias cuentas de Codex. Si la usas, indica todas. Sin ella se usa `$CODEX_HOME` o `~/.codex` como cuenta 1.

Después de editarlo: `systemctl --user restart ai-reset-sentinel-watch.service`.

## Cuánto tarda el aviso

- **Con el agente en uso:** segundos. El agente anota su cuota con cada respuesta y el vigilante la lee. Al reproducir un reinicio real con sus lecturas originales, lo detectó entre 1 y 2 s después de la primera lectura nueva.
- **Con la cuenta parada:** más. Si nada consulta la cuota de esa cuenta, no hay dato nuevo en tu equipo y el aviso espera a la siguiente consulta.

El vigilante no hace peticiones a tu modelo, así que no gasta cuota.

## Consumo

| | Vigilante | Temporizador |
| --- | --- | --- |
| Proceso | Residente | Arranca, revisa y termina |
| RAM medida | 29 MB | 0 MB entre revisiones |
| CPU media medida | 0,2 % de un núcleo | 0,2 s por revisión |
| Límite impuesto | 96 MB · 20 % de un núcleo | 128 MB · 25 % de un núcleo |

## Privacidad

- De los registros locales solo lee los datos de cuota: **porcentaje y hora** (incluida la hora del próximo reinicio). No guarda ni muestra tus conversaciones.
- No inicia sesión, no pide contraseñas y no usa cookies ni tokens.
- Solo escribe en su carpeta de estado (`~/.local/state/ai-reset-sentinel`). El instalador, además, crea tu archivo de opciones.
- El vigilante no consulta internet: solo se conecta a tu propio equipo (`127.0.0.1`) si configuras `--usage-url`, y a tu webhook si lo configuras.
- El temporizador consulta fuentes públicas por HTTPS. Tus datos solo salen del equipo si configuras un webhook en `AI_RESET_SENTINEL_WEBHOOK_URL`.

Detalles en [`SECURITY.md`](SECURITY.md) y [`docs/SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md).

## Comandos

| Comando | Qué hace |
| --- | --- |
| `ai-reset-sentinel watch` | Vigila tu cuota. Con `--once` revisa una vez y termina. |
| `ai-reset-sentinel check` | Revisa anuncios públicos y avisa. |
| `ai-reset-sentinel check --dry-run --notify stdout` | Prueba sin guardar nada ni notificar. |
| `ai-reset-sentinel status --json` | Estado y salud de las fuentes. |
| `ai-reset-sentinel utilization` | Cuánto aprovechaste cada ciclo de cuota. |
| `ai-reset-sentinel render-html` | Regenera el tablero `dashboard.html`. |
| `ai-reset-sentinel test-notify` / `test-sound` | Prueba el aviso y el sonido. |
| `ai-reset-sentinel sources` | Lista las fuentes públicas. |

`--tz Europe/Madrid` cambia la zona horaria (por defecto `America/Santiago`) y `--no-sound` silencia los avisos. `--help` muestra el resto.

## Fuentes públicas

Los anuncios llevan su fuente y nivel de confianza (oficial, rastreador o comunidad). Un anuncio general no garantiza que tu cuenta ya se haya reiniciado; lo confirma la lectura de tu cuota. Catálogo: [`docs/SOURCES_CATALOG.md`](docs/SOURCES_CATALOG.md).

## Extensión para Chrome / Edge

Vive en [`extension/`](extension/): abre `chrome://extensions`, activa **Modo de desarrollador**, pulsa **Cargar descomprimida** y elige esa carpeta. Instrucciones en [`extension/README.md`](extension/README.md).

## Desarrollo

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -v
```

Las pruebas no usan la red. Guía en [`CONTRIBUTING.md`](CONTRIBUTING.md), cambios en [`CHANGELOG.md`](CHANGELOG.md) y planes en [`ROADMAP.md`](ROADMAP.md). Licencia [MIT](LICENSE).
