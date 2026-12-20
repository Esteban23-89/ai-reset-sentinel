## Resumen / Summary

<!-- Qué cambia y por qué. / What changes and why. -->

## Tipo de cambio / Change type

- [ ] Corrección / Bug fix
- [ ] Nueva fuente pública / New public source
- [ ] Mejora de clasificación o parsers / Classifier or parser improvement
- [ ] Documentación / Documentation
- [ ] Otro / Other

## Checklist

- [ ] El centinela es **de solo lectura**: no inicia sesión, no envía cookies, no escribe en el proveedor. / The sentinel is **read-only**: no login, no cookies, no writes to the provider.
- [ ] No añade dependencias `pip`; usa solo la biblioteca estándar de Python. / Adds no `pip` dependencies; uses only the Python standard library.
- [ ] Los tests son **offline** y usan fixtures locales, sin red real. / Tests are **offline** with local fixtures, no real network.
- [ ] `python3 -B -m unittest discover -s tests -v` pasa en local. / Passes locally.
- [ ] `python3 -m py_compile sentinel/ai_reset_sentinel/*.py` pasa sin errores. / Passes without errors.
- [ ] Si toca `extension/`, `node --check extension/*.js` pasa. / If `extension/` changes, `node --check extension/*.js` passes.
- [ ] No hay secretos, tokens, webhooks, correos ni rutas locales privadas. / No secrets, tokens, webhooks, emails or private local paths.
- [ ] Las fuentes nuevas son públicas y no requieren cookies ni evasión anti-bot. / New sources are public and need no cookies or anti-bot bypass.
- [ ] La documentación afectada está actualizada. / Affected documentation is updated.

## Evidencia / Evidence

<!-- Salida de tests, enlaces públicos o capturas sin datos sensibles. / Test output, public links or screenshots without sensitive data. -->
