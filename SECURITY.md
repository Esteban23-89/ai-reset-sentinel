# Política de seguridad — `ai-reset-sentinel`

`ai-reset-sentinel` está diseñado desde cero como un centinela **estrictamente de solo lectura**, sin credenciales de usuario y con superficie de ataque mínima. Este documento detalla las versiones soportadas, las garantías de seguridad del modelo, qué queda explícitamente fuera de alcance y cómo reportar vulnerabilidades de forma responsable.

## Versiones soportadas

| Versión | Estado de soporte | Notas |
| --- | --- | --- |
| `0.3.x` | Soportada | Versión actual: temporizador y vigilante de cuota, solo Linux. |
| `< 0.3.0` | No soportada | Actualiza con `./install.sh`. |

## Modelo de seguridad de solo lectura

El núcleo del centinela aplica defensa en profundidad sin dependencias de terceros:

1. **Sin credenciales ni sesiones de plataformas de IA:** el centinela jamás solicita, almacena ni transmite cookies, tokens OAuth, API keys de proveedores de IA ni sesiones de navegador.
2. **Solo fuentes públicas verificables:** todas las peticiones remotas usan HTTPS directo (`http.client` de la biblioteca estándar), sin proxies de entorno implícitos, sin envío de cookies y con bloqueo explícito de dominios `x.com` y `twitter.com`.
3. **Protección contra SSRF, DNS rebinding y respuestas abusivas:**
   - Resolución DNS verificada antes de conectar: las consultas remotas solo permiten direcciones IP públicas globales (se bloquean rangos privados, link-local, loopback, multicast y reservados) y fijan la dirección validada al socket conservando la verificación TLS del host original.
   - Límite estricto de redirecciones (`≤ 2`), tamaño de descarga (`1,5 MiB` comprimidos / `3 MiB` descomprimidos frente a *gzip bombs*) y tiempo total acotado por consulta (incluido DNS y lectura progresiva).
4. **Aislamiento de proceso y sistema de archivos (`systemd --user`):**
   - Temporizador: ejecución efímera `Type=oneshot` (0 MB RAM entre revisiones), `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `UMask=0077`, `StateDirectoryMode=0700`, `MemoryMax=128M`, `CPUQuota=25%`, `LimitFSIZE=2M`, `LimitCORE=0` y `TasksMax=16`.
   - Vigilante: proceso residente con `Restart=on-failure` limitado, `ProtectSystem=strict`, `ProtectHome=read-only` (solo escribe en su carpeta de estado), `NoNewPrivileges=yes`, filtro de llamadas al sistema, `MemoryMax=96M`, `CPUQuota=20%` y red solo a loopback (lo impone el código, no la unidad).
   - De los registros de sesión de Codex extrae solo los datos de cuota y su hora. No guarda ni muestra el resto del contenido.
   - Toda salida externa descargada se trata como texto no confiable y se escapa adecuadamente al renderizar alertas o HTML local.
5. **Extensión de navegador (`extension/`) con privilegios mínimos:** Manifest V3 con `content_security_policy` restrictiva (`script-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none';`), únicamente permisos `alarms`, `notifications` y `storage`, y permisos de host opcionales bajo demanda.

Para un análisis técnico detallado del modelo de amenazas y los controles implementados, consulta [`docs/SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md).

## Explícitamente fuera de alcance

Para preservar la seguridad de los usuarios y cumplir las condiciones de servicio de cada plataforma, **`ai-reset-sentinel` rechaza de forma permanente** cualquiera de las siguientes capacidades (y se cerrarán PRs o issues que las propongan):

- **No login ni gestión de sesiones:** no autentica cuentas de Google, OpenAI, Anthropic, X/Twitter ni de terceros.
- **No cookies ni lectura de perfiles del navegador:** no lee ni reutiliza bases de datos de cookies, `localStorage` ni tokens de sesión del usuario.
- **No resolución ni evasión de CAPTCHAs / anti-bot:** no sortea Cloudflare Turnstile, reCAPTCHA, hCaptcha ni muros de inicio de sesión. Si una fuente exige verificación anti-bot o login, se registra como inaccesible y se omite.
- **No scraping invasivo ni automatización de navegadores headless:** no ejecuta Selenium/Playwright contra sitios protegidos ni bombardea endpoints sin respetar frecuencias conservadoras.
- **No ejecución de contenido externo:** ningún anuncio, feed o evento puede ejecutar comandos, abrir URLs automáticamente ni modificar configuraciones del sistema.

## Divulgación responsable de vulnerabilidades

Si descubres un fallo de seguridad (por ejemplo, omisión de validación SSRF, XSS en el tablero HTML generado, fuga de rutas/secretos, inyección en notificaciones o error de permisos de archivo):

1. **No abras un issue público** con detalles explotables antes de que exista una corrección.
2. **Reporta en privado** mediante **GitHub Security Advisories** en:
   `https://github.com/Esteban23-89/ai-reset-sentinel/security/advisories/new`
3. Incluye en tu reporte:
   - Descripción clara del problema y componente afectado (`sentinel/`, `extension/`, `bots/`, unidades `systemd`).
   - Pasos mínimos reproducibles (preferiblemente con un fixture offline sintético, sin datos personales ni capturas con información sensible).
   - Impacto estimado y, si es posible, mitigación sugerida.

### Tiempos orientativos de respuesta

- **Acuse de recibo:** en un plazo máximo de **72 horas**.
- **Evaluación inicial y severidad:** dentro de los **7 días** siguientes.
- **Corrección y divulgación coordinada:** se acordará una ventana razonable de corrección antes de publicar el aviso, otorgando crédito al investigador si así lo desea.
