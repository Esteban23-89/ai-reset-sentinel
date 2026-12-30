# Hoja de ruta — `ai-reset-sentinel`

Este documento describe la evolución planificada de `ai-reset-sentinel` por hitos incrementales. Cada fase preserva los principios fundacionales: **solo lectura**, **privacidad local**, **consumo mínimo de recursos** y **cero credenciales de cuentas de IA**.

---

## `v0.1` — Núcleo local de solo lectura *(en curso / base inicial)*

Objetivo: entregar un centinela Linux fiable con **0 MB RAM en reposo**, conversión precisa de zonas horarias (`PST`/`PDT`/`UTC` → hora local) y alertas nativas inmediatas.

- [x] Motor en **Python 3.11+ biblioteca estándar** (`dependencies = []`) con cliente HTTP directo endurecido (HTTPS obligatorio, anti-SSRF con pinning de socket, bloqueo de `x.com`/`twitter.com`, límite de tamaño y timeout global).
- [x] Catálogo inicial de fuentes públicas en tres niveles: oficiales (`status.openai.com`, `status.claude.com`, releases oficiales en GitHub, blogs de Google DeepMind/AI), rastreadores dedicados (`airesetalert.com`, `geminireset.com`) y señal temprana comunitaria (HN Algolia API).
- [x] Parser de fechas y conversión `PST`/`PDT`/`PT`/`UTC` → zona horaria local (`zoneinfo`).
- [x] Deduplicación persistente (`state.json`) y salida estructurada (`latest_alerts.json`) + tablero HTML offline (`dashboard.html`).
- [x] Notificaciones nativas de escritorio vía `notify-send` (`--notify desktop`).
- [x] Unidades endurecidas `systemd --user` (`ai-reset-sentinel.service` `Type=oneshot` + `ai-reset-sentinel.timer` cada 15 min).
- [x] Suite de pruebas `unittest` 100 % offline con fixtures sintéticos.

---

## `v0.2` — Extensión de navegador MV3 y avisos multicanal

Objetivo: recibir alertas aunque no estés frente a tu escritorio Linux principal, manteniendo el mismo modelo de confianza y sin depender de servidores cerrados.

- [ ] **Extensión Manifest V3 (`extension/`)** lista para Chrome, Chromium, Brave y Firefox (Manifest V3):
  - Lectura de feed JSON local/remoto autorizado mediante `alarms` y notificaciones nativas del navegador.
  - Popup limpio con conversión automática a la zona horaria del navegador y distinción visual entre anuncio oficial, rastreador y comunidad.
  - Publicación en tiendas oficiales (Chrome Web Store / Firefox Add-ons) una vez auditada la política CSP y permisos mínimos.
- [ ] **Conectores de notificación (`bots/`)** desacoplados y opt-in:
  - Webhook saliente para **Discord** (embeds limpios con timestamp dinámico `<t:epoch:F>`).
  - Bot saliente para **Telegram** (formato legible con enlace directo a la fuente).
  - Soporte para **ntfy** (instancia pública o autoalojada) para notificaciones push en móvil sin cuentas complejas.
- [ ] **Presets de configuración y filtros por proveedor** (por ejemplo, suscribirse solo a `antigravity`, `codex` o `claude`, o solo nivel `oficial`).

---

## `v0.3` — Aviso en segundos

Objetivo: avisar del reinicio de tu propia cuota poco después de que ocurra, sin gastar cuota.

- [x] Vigilante residente (`ai-reset-sentinel watch`) sobre registros y cachés locales.
- [x] Un aviso por cuenta y ciclo, agrupado por proveedor.
- [x] Instalación y actualización del vigilante, con archivo de opciones propio.
- [ ] Medir latencia, RAM y CPU en uso real.

---

## `v0.4` — Espejo público JSON en GitHub Pages e integración móvil oficial

Objetivo: reducir peticiones redundantes contra las fuentes de origen y ofrecer alertas móviles sobre canales oficiales sin infraestructura costosa.

- [ ] **Espejo estático JSON en GitHub Pages** generado periódicamente vía GitHub Actions (sin secretos de usuario):
  - Permite que la extensión MV3 y clientes ligeros consulten un único `latest_alerts.json` versionado y firmado/verificable por esquema, reduciendo la carga sobre las fuentes públicas.
  - Incluye metadatos de salud por fuente (`ok`, `timeout`, `degraded`) y marca temporal UTC canónica.
- [ ] **Integración opcional con WhatsApp Cloud API oficial** (plantillas aprobadas, opt-in con credenciales del propio operador en entorno aislado, jamás automatización no oficial de WhatsApp Web).
- [ ] **Soporte multiplataforma de programador de tareas:** plantillas equivalentes a `systemd --user` para **macOS (`launchd`)** y **Windows (Task Scheduler)**.

---

## `v0.5` — Binario opcional en Rust *(evaluación impulsada por la comunidad)*

Objetivo: evaluar una implementación alternativa compilada a binario único **solo si la comunidad lo demanda** para entornos sin Python 3.11+ o dispositivos embebidos.

- [ ] Especificación formal del contrato JSON (`latest_alerts.json` y `state.json` v1) para garantizar interoperabilidad total entre implementaciones.
- [ ] Prototipo de binario estático opcional en Rust (`ai-reset-sentinel-rs`) con paridad de garantías de seguridad (TLS estricto, anti-SSRF, cero cookies, mismo esquema JSON).
- [ ] Mantenimiento continuo de la versión Python stdlib como implementación de referencia auditable sin compilación.

---

> ¿Tienes una propuesta para el roadmap? Ábrela como issue de discusión indicando el caso de uso y verificando que respeta el modelo de solo lectura definido en [`SECURITY.md`](SECURITY.md).

## Próximas ideas (backlog sugerido)

- **Intervalo de chequeo configurable:** elegir desde la app/bandeja cada cuántos minutos revisar (p. ej. 5, 15, 30 o 60 min) con prueba rápida de conectividad y estado de fuentes.
- **Mayor blindaje de fuentes:** verificación cruzada automática entre fuentes oficiales/secundarias y reglas más finas anti-ruido.
- **Ruta de apertura configurable:** permitir elegir qué vista/aplicación abre el panel principal al hacer clic.
- **Interfaz nativa de escritorio (más allá de HTML):** ventana propia ligera para Linux y Windows (`.exe`) sin depender del navegador, manteniendo el motor pasivo de solo lectura y bajo consumo.
