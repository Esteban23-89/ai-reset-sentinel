# Cambios

## v0.3.1

- El vigilante y `check` siguen funcionando si `quota_history.json` está dañado, tiene campos de tipo inesperado o es demasiado grande. Antes podían dejar de avisar hasta reparar el archivo a mano.

## v0.3.0

Incluye todo lo hecho desde v0.2.1.

### Aviso en segundos

- Nuevo comando `ai-reset-sentinel watch`: vigilante residente que lee la cuota de los registros locales de Codex, las cachés de T3 Code y, si se configura, un `/usage` local. Al reproducir un reinicio real lo detectó en 1–2 s. Medido en un equipo con tres cuentas de Codex: 29 MB de RAM y 0,2 % de un núcleo.
- Un aviso por cuenta y ciclo, agrupado por proveedor cuando coinciden en 10 minutos.
- Las lecturas atrasadas no deshacen un reinicio ya detectado.
- Los avisos ya entregados no se repiten al reiniciar el proceso.
- `check` y `watch` actualizan el historial de cuota bajo un mismo candado.

### Detección en tu cuota

- Detección de reinicios reales comparando lecturas: caída dentro del mismo ciclo, reinicio anticipado y vaciado conjunto de la cuota semanal y la de 5 h. El vencimiento normal de un ciclo no se avisa como anomalía.
- Cada cuenta y ventana se sigue por separado, con historial acotado. Se distingue si el reinicio coincide con un anuncio público.
- Lectura de las cachés de Claude de T3 Code.
- Nuevo comando `utilization`: cuánto se aprovechó cada ciclo y riesgo de desperdiciar cuota.

### Avisos y tablero

- Sonido en los avisos críticos (`--no-sound` lo silencia) y comando `test-sound`.
- Los reinicios confirmados quedan fijos en pantalla y detallan el porcentaje antes y después.
- Marca de «revisado» para alertas (`mark-reviewed`), reflejada en el tablero.
- El tablero muestra las cuotas vigiladas y el aprovechamiento.

### Instalación

- `install.sh` instala y activa el vigilante (`--no-watch` para omitirlo).
- Opciones propias en `~/.config/ai-reset-sentinel/options.env`, que las actualizaciones no pisan. Al actualizar desde v0.2.1 se copian ahí los argumentos añadidos a la unidad `check`.
- El ejecutable de Windows deja de construirse al crear etiquetas: el programa no funciona en Windows.

## v0.2.1

- Los avisos se deduplican por proveedor y minuto de publicación.

## v0.2.0

- Lista de destinos permitidos para la red, comprobación de actualizaciones, `install.sh`, workflow de Windows, tablero y bandeja mejorados.

## v0.1.0

- Primera versión: lectura de fuentes públicas, conversión horaria y avisos de escritorio.
