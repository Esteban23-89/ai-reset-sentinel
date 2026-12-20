# Ligereza real y hoja de ruta opcional a Rust

Documento técnico del centinela global (`ai-reset-sentinel`). Explica por qué el
diseño actual ya es más ligero que un daemon residente, cómo medir su coste real
y qué optimizaciones seguras caben sin abandonar la biblioteca estándar. Cierra
con un *blueprint* **opcional** en Rust para el futuro, solo si la comunidad pide
un binario único sin Python instalado.

> **Convención de cifras.** Ninguna cifra de este documento está medida en este
> equipo salvo que se indique «medido». Las estimaciones de tamaño o consumo se
> marcan como **(estimación teórica)** y deben reemplazarse por mediciones reales
> con los comandos de la sección 1 antes de publicarse como dato.

---

## 1. Por qué `Python 3 stdlib + systemd --user` logra 0 MB en reposo

El centinela no es un servicio permanente. Es un **`Type=oneshot`** disparado por
un temporizador `systemd --user`:

- `sentinel/systemd/ai-reset-sentinel.service` declara `Type=oneshot`: systemd
  arranca el proceso, espera a que termine y lo da por concluido.
- `sentinel/systemd/ai-reset-sentinel.timer` lo activa con
  `OnUnitActiveSec=15min` (más `OnBootSec=90s` y `Persistent=true`).

Cuando el proceso termina, el kernel recupera **todo** su espacio de usuario: no
queda intérprete, ni *heap*, ni hilos, ni *file descriptors*. Entre ejecuciones el
coste residente es el del propio `systemd --user` (que ya está en marcha por la
sesión) y una entrada de temporizador. Por eso «0 MB en reposo» es una forma
correcta de describirlo: **el centinela no está en memoria entre ciclos**.

Un daemon residente que hace *polling* cada 15 minutos mantiene, en cambio, de
forma continua: intérprete Python cargado, módulos importados, *heap* del proceso,
*stack* de hilos y conexiones o *buffers* retenidos. Aunque su pico sea bajo, su
**línea base** nunca baja de cero. Para una tarea que solo trabaja unos segundos
cada cuarto de hora, el `oneshot` gana en reposo y reduce superficie de fallo
(no hay proceso vivo que pueda quedarse colgado o con fugas).

El propio servicio acota el pico por si algo se descontrola:

- `MemoryMax=128M` y `CPUQuota=25%`: techo duro de memoria y CPU por ejecución.
- `TasksMax=16`, `LimitFSIZE=2M`, `LimitCORE=0`, `TimeoutStartSec=180`: límites de
  hilos, escritura y duración.
- `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `UMask=0077`: menos
  privilegios y escritura restringida.

### Cómo medir el pico real (RAM y CPU)

El «0 MB en reposo» es del *reposo*; el pico ocurre durante la ejecución. Mídelo,
no lo estimes:

**A. Pico de una ejecución manual con `/usr/bin/time -v`**

```bash
PYTHONDONTWRITEBYTECODE=1 \
  /usr/bin/time -v ai-reset-sentinel check --notify stdout
```

Interesan estas líneas de la salida:

- `Maximum resident set size (kbytes)`: pico de RAM residente del proceso.
- `User time` / `System time`: CPU consumida.
- `Elapsed (wall clock) time`: duración total.
- `Page faults` / `Voluntary context switches`: indicio de presión de memoria y
  de esperas de red.

Si no quieres depender de `pip install`, ejecuta desde el repositorio:

```bash
PYTHONPATH=sentinel PYTHONDONTWRITEBYTECODE=1 \
  /usr/bin/time -v python3 -m ai_reset_sentinel check --notify stdout
```

**B. Pico bajo el gestor real con `systemd-cgtop`**

Para ver el consumo tal como lo mide systemd (incluye hijos), lanza el servicio y
observa su *cgroup*:

```bash
systemctl --user start ai-reset-sentinel.service
systemd-cgtop --user --order=memory -n 1
```

`systemd-cgtop` muestra memoria y CPU por unidad. Como el `oneshot` es efímero,
haz varias pasadas durante una ejecución o usa un bucle corto de muestreo mientras
el servicio corre. Complementa con el histórico del *cgroup*:

```bash
systemctl --user show ai-reset-sentinel.service \
  -p MemoryPeak -p CPUUsageNSec -p Result
```

`MemoryPeak` (cuando el systemd de tu distribución lo expone) da el pico del
último arranque; `CPUUsageNSec` acumula CPU. Registra estos valores junto a la
versión y la fecha para tener una línea base honesta.

**C. Comprobación de que el reposo es realmente cero**

```bash
systemctl --user is-active ai-reset-sentinel.service   # inactive entre ciclos
systemctl --user list-timers ai-reset-sentinel.timer   # próxima ejecución
```

Si el servicio aparece `active (running)` de forma persistente entre ciclos, algo
está mal configurado (por ejemplo, se cambió `Type=oneshot` o se añadió un bucle
interno). Ese sería el único caso en que el «0 MB en reposo» deja de cumplirse.

---

## 2. Optimizaciones ligeras y seguras en Python (stdlib)

Todas mantienen `dependencies = []` y no cambian la garantía de solo lectura.

### 2.1 `ETag` / `If-Modified-Since` (evitar descargar lo que no cambió)

La mayor parte del coste por ciclo es de red, no de CPU. Enviar validadores
condicionales permite que el servidor responda **`304 Not Modified`** sin cuerpo:

- Guardar por fuente el `ETag` y/o `Last-Modified` de la última respuesta `200`.
- En el siguiente ciclo enviar `If-None-Match: <etag>` y/o
  `If-Modified-Since: <fecha>`.
- Si llega `304`, no se descarga cuerpo, no se parsea y no se reescribe estado.

Efecto: menos bytes, menos *parseo* y menos CPU. Es seguro porque un `304` significa
que el recurso no cambió. Implementación con `http.client` ya disponible: basta con
persistir los validadores en `state.json` y añadir las cabeceras en `net.fetch`.
Como mejora, cachear también el cuerpo crudo de la última `200` para poder
reutilizarlo ante un `304` sin volver a pedirlo.

### 2.2 Conexión ordenada con *timeout* global

El diseño actual ya es secuencial y acotado: `net.deadline()` instala un
`SIGALRM` que corta DNS lento y *streaming* colgado, y cada conexión usa
`timeout=8` en socket y en `http.client`. Recomendaciones para conservarlo:

- Mantener un **presupuesto de tiempo total** por ciclo (por ejemplo, un
  `TimeoutStartSec` holgado pero finito) y repartirlo entre fuentes.
- Resolver y conectar **una fuente a la vez** en orden estable; así el pico de
  memoria no crece con el número de fuentes y el fallo de una no bloquea a las
  demás más de su *timeout*.
- Cerrar siempre la conexión (`conn.close()` en `finally`) para no retener
  descriptores ni *buffers*.

### 2.3 Límite de concurrencia = 2–3 (solo si se paraleliza)

Si en el futuro se paralelizan descargas para reducir latencia, **no** abras una
conexión por fuente. Limita a **2–3 hilos** simultáneos:

- El pico de RAM y de descriptores queda acotado y predecible.
- Se evita abusar de servidores públicos y de la propia red doméstica.
- Con ~12 fuentes, 2–3 hilos ya recortan la mayor parte de la latencia sin
  disparar recursos.

Si el volumen sigue siendo bajo, **la ejecución secuencial es preferible**: menos
complejidad, menos superficie de error y el mismo resultado funcional.

### 2.4 `Persistent=true` en el temporizador

Ya está activo. Hace que, si el equipo estuvo apagado o suspendido en la hora
programada, systemd ejecute el ciclo **al volver**, en lugar de saltárselo. Evita
perder un aviso por haber estado desconectado y no añade coste en reposo.

### 2.5 `PYTHONDONTWRITEBYTECODE=1`

Ya está en la unidad (`Environment=PYTHONDONTWRITEBYTECODE=1`). Evita escribir
archivos `__pycache__`/`.pyc`, lo que:

- Reduce escrituras en disco (útil con `ProtectSystem=strict` y `UMask=0077`).
- Evita *stale bytecode* tras actualizar el paquete.
- Mantiene el árbol de instalación limpio y de solo lectura.

Como el proceso es corto y arranca en frío, la recompilación de módulos es
despreciable frente al coste de red; el ahorro de escritura compensa de sobra.

### 2.6 Regla de oro

Cualquier «optimización» debe demostrarse con las mediciones de la sección 1
(`Maximum resident set size`, `MemoryPeak`, `CPUUsageNSec`) antes y después. Sin
medición, no se afirma ahorro.

---

## 3. Blueprint opcional futuro en Rust

**Condición de activación:** solo si la comunidad pide explícitamente un
**binario único** que funcione sin Python instalado (por ejemplo, equipos mínimos,
contenedores *scratch* o distribución por descarga directa). Mientras no exista
esa demanda, Python stdlib es suficiente y más barato de mantener.

### 3.1 Crates mínimos recomendados

| Necesidad | Crate sugerido | Notas |
| --- | --- | --- |
| HTTP(S) con TLS | `ureq` (bloqueante, simple) o `reqwest` con `rustls-tls` | Preferir `rustls` para evitar OpenSSL del sistema. `ureq` es más pequeño si no se necesita async. |
| Parseo XML/Atom/RSS | `quick-xml` | Ligero, sin dependencias pesadas. |
| Zonas horarias IANA | `chrono-tz` | Equivalente a `zoneinfo`, con datos embebidos. |
| Notificaciones nativas | `notify-rust` | `notify-send`/D-Bus sin lanzar procesos externos. |
| Fechas y formato | `chrono` | Base de `chrono-tz`. |
| JSON de estado | `serde` + `serde_json` | Estado y salida `latest_alerts.json`. |

Todo lo demás (validación anti-SSRF, clasificación, deduplicación) se implementa
en código propio sin crates adicionales.

### 3.2 Tamaño estimado del binario **(estimación teórica)**

Un binario `release` estático con `ureq` + `rustls` + `quick-xml` + `chrono-tz` +
`serde_json` suele quedar en el rango de **~3–8 MB** tras `strip` y LTO, según
*features* y versión de toolchain. **No es una cifra medida aquí**; debe
comprobarse con:

```bash
cargo build --release
strip target/release/ai-reset-sentinel
ls -lh target/release/ai-reset-sentinel
```

Compárese contra el peso actual: Python stdlib **no añade binario**, pero exige un
intérprete en el sistema (que el usuario ya tiene si usa Linux de escritorio).

### 3.3 Tradeoffs frente a stdlib Python

**A favor de Rust**

- Binario único, sin intérprete ni entorno virtual.
- Arranque en frío más rápido y pico de RAM muy bajo y estable.
- Tipado fuerte y ausencia de dependencias dinámicas en tiempo de ejecución.

**En contra de Rust**

- **Compilación** más lenta y cadena de herramientas (`rustc`/`cargo`) necesaria
  para construir y distribuir.
- **Auditoría** de un árbol de crates (aunque sea pequeño) frente a una stdlib ya
  auditada por la distribución.
- **Mantenimiento** doble si se conserva la versión Python.
- Los datos de zonas horarias y los certificados TLS requieren actualizaciones
  (crate o `rustls`), mientras que Python hereda `zoneinfo` y CA del sistema.
- Más código y superficie para revisar en un proyecto que se quiere pequeño.

### 3.4 Recomendación

- **Corto plazo:** mantener Python stdlib; aplicar 2.1–2.5 y medir con la sección 1.
- **Medio plazo:** si aparece demanda de binario único, prototipar el ejecutable
  Rust **en paralelo**, reutilizando las mismas fuentes y pruebas de contrato, y
  publicar solo si el tamaño y la auditoría se confirman con medición real.
- **No** migrar por moda: el criterio es «sin Python instalado» o equipos muy
  restringidos, no la preferencia de lenguaje.

---

## 4. Límites de este documento

- No incluye rutas locales privadas ni datos de usuario.
- No incluye secretos, tokens ni *endpoints* privados.
- Las cifras no medidas están marcadas como **(estimación teórica)**; cualquier
  valor publicado como real debe provenir de las mediciones de la sección 1.
- Este documento es una guía; no cambia permisos, no instala nada y no modifica el
  comportamiento del centinela por sí mismo.
