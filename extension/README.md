# AI Reset Sentinel — Extensión (MVP Manifest V3)

Extensión ligera y de **solo lectura** que muestra y notifica las alertas publicadas en un `latest_alerts.json` compatible con el esquema de `ai-reset-sentinel`. No usa cuentas, cookies, tokens ni escritura en servicios externos.

## Qué hace

- Consulta el endpoint JSON configurado cada **15 minutos** mediante `chrome.alarms`.
- Valida y normaliza el esquema antes de mostrar nada.
- Deduplica alertas persistentes en `chrome.storage.local`.
- Lanza notificaciones nativas solo para severidades `critica` y `alta`.
- Popup oscuro con estado de la última comprobación, filtro por proveedor, URL configurable y botón **Comprobar ahora**.
- Renderizado 100 % con `createElement` / `textContent`. Cero `innerHTML`, cero scripts inline, cero scripts remotos.

## Archivos

```
extension/
├── manifest.json      # MV3 endurecido + CSP estricta
├── background.js      # service worker: alarma, fetch, esquema, dedupe, notificaciones
├── popup.html         # UI sin scripts inline
├── popup.css          # tema oscuro, sin recursos externos
├── popup.js           # lógica de popup con DOM seguro
├── icons/             # iconos 16/32/48/128 PNG locales
└── README.md
```

## Cargar en modo desarrollador

### Chrome / Edge / Brave

1. Abre `chrome://extensions` (o `edge://extensions`, `brave://extensions`).
2. Activa **Modo de desarrollador**.
3. Pulsa **Cargar descomprimida** y selecciona la carpeta `extension/`.
4. Abre el popup, pega la URL HTTPS del `latest_alerts.json` (o `http://localhost:PUERTO/...`) y pulsa **Guardar**.
5. Concede el permiso de origen cuando el navegador lo solicite.
6. Pulsa **Comprobar ahora** para forzar la primera consulta.

### Firefox

1. Abre `about:debugging#/runtime/this-firefox`.
2. Pulsa **Cargar complemento temporal** y elige `extension/manifest.json`.
3. Si tu versión de Firefox no soporta `background.service_worker` en MV3, sustituye en `manifest.json`:

```json
"background": { "service_worker": "background.js" }
```

por:

```json
"background": { "scripts": ["background.js"] }
```

El código de `background.js` no usa módulos ES, por lo que funciona como script clásico. Verifica el comportamiento de `optional_host_permissions` en tu versión.

## Endpoint y permisos

- El endpoint debe ser **HTTPS público** o **HTTP en `localhost` / `127.0.0.1`**. Se rechazan credenciales embebidas en la URL, esquemas distintos y respuestas mayores de 2 MB.
- `host_permissions` no se declara de forma fija. Se usa `optional_host_permissions` y, al guardar una URL, el popup solicita permiso **solo para el origen exacto configurado** (`https://host/*`).
- Si el servidor envía CORS abierto (por ejemplo GitHub Pages), la consulta puede funcionar incluso sin conceder el permiso; concederlo es lo recomendado.
- Para un espejo estático gratuito, publica `latest_alerts.json` en GitHub Pages o como asset de un GitHub Release.

## Esquema JSON mínimo aceptado

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-12-19T12:00:00Z",
  "alerts": [
    {
      "id": "gemini-reset-2026-12-20",
      "provider": "gemini",
      "severity": "alta",
      "title": "Reinicio global de cuota Gemini",
      "summary": "Ventana de reinicio anunciada para el plan gratuito.",
      "plan": "free",
      "starts_at": "2026-12-20T00:00:00Z",
      "ends_at": "2026-12-21T00:00:00Z",
      "published_at": "2026-12-19T10:00:00Z",
      "source_url": "https://example.org/fuente-oficial",
      "source_type": "oficial",
      "confidence": "alta",
      "tags": ["cuota", "reset"]
    }
  ]
}
```

Reglas de validación aplicadas en `background.js`:

- `alerts` debe ser un array; se procesan como máximo 200 entradas.
- `severity`: `critica`, `alta`, `media` o `baja` (desconocida → `baja`).
- `source_type`: `oficial`, `observado`, `rumor` u `otro`.
- `confidence`: `alta`, `media` o `baja`.
- `source_url`: solo `https`; el resto se descarta (incluye `http`, `javascript:` y `data:`).
- Fechas: ISO válido; si no, se dejan vacías.
- Cadenas: saneadas (se eliminan caracteres de control, bidi y de ancho cero), recortadas y limitadas en longitud.
- `id` ausente: se deriva un identificador estable a partir de proveedor, título y fecha de inicio.

## Permisos y seguridad

| Permiso | Uso | Límite |
|---|---|---|
| `alarms` | Comprobación periódica cada 15 min | Un único alarm `sentinel-check` |
| `notifications` | Avisos de severidad `critica` / `alta` | Máximo 5 notificaciones por ciclo |
| `storage` | Endpoint, última instantánea, IDs vistos | Datos locales, sin sincronización |
| `optional_host_permissions` | Leer el JSON configurado | Se solicita solo el origen exacto al guardar |

- CSP de `extension_pages`: `script-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none';`.
- Sin `<all_urls>`, sin `eval`, sin `new Function`, sin scripts remotos, sin `innerHTML`.
- El botón **Ver fuente** solo abre URLs `https` validadas y con `rel="noopener noreferrer"`.
- Deduplicación: clave `id|starts_at`, retención máxima de 30 días o 2000 entradas.
- Las notificaciones urgentes usan IDs deterministas y solo se marcan como vistas cuando la notificación se confirma; los enlaces se acotan a las 50 entradas más recientes.

## Comprobación local

```bash
node --check background.js
node --check popup.js
python3 -m json.tool manifest.json > /dev/null
```

Prueba funcional sugerida:

1. Sirve un JSON de fixture por `http://localhost:8000/latest_alerts.json` (por ejemplo con `python3 -m http.server 8000 --bind 127.0.0.1`).
2. Carga la extensión y guarda esa URL.
3. Comprueba que aparece la tarjeta, que el filtro por proveedor funciona y que una alerta nueva `critica` dispara notificación una sola vez.
4. Repite la comprobación y verifica que no se repite la notificación.

## Requisitos para Chrome Web Store

- **Propósito único** declarado: mostrar alertas públicas de reinicios de cuota. Nada más.
- **Justificación de permisos** en el formulario de revisión: `alarms` (consulta periódica), `notifications` (avisos urgentes), `storage` (estado local), host opcional (leer el endpoint elegido por el usuario).
- **Política de privacidad** pública (GitHub Pages sirve) indicando: no se recopilan datos personales, no hay telemetría, no se venden datos, solo se consulta la URL configurada.
- **Sin código remoto**: todo el JavaScript debe ir empaquetado. No cargar scripts desde CDN ni inyectar HTML dinámico.
- **Capturas e iconos** en 1280×800 o 640×400 y icono de 128×128.
- **ZIP de publicación** con el contenido de `extension/` en la raíz (sin carpeta padre).
- **Versión** coherente con `manifest.json` y notas de cambios.
- En la ficha, aclarar que es un proyecto **no oficial**, sin afiliación con Google, OpenAI ni Anthropic.

## Limitaciones conocidas

- No sustituye la verificación en las fuentes oficiales; clasifica y muestra lo que publique el espejo JSON.
- El service worker puede dormir entre alarmas: el estado se conserva en `chrome.storage.local`.
- `latest_alerts.json` debe estar disponible por HTTPS con CORS o con permiso de origen concedido.
- Manifest V3 en Firefox depende de la versión del navegador; ver sección anterior.

## Licencia

MIT. Ver el repositorio principal para el texto completo.
