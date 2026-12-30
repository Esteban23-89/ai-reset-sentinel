import re
from datetime import UTC, datetime

from .parsers import extract_deadline, instant


def classify(item, now=None, default_tz="America/Santiago"):
    now = instant(now or datetime.now(UTC))
    source = item["source"]
    text = " ".join(item.get(k, "") for k in ("quote", "title", "text"))
    deadline, local, precision = extract_deadline(text, item["published_at"], default_tz)
    age = (now - instant(item["published_at"])).total_seconds() / 3600
    hours = (instant(deadline) - now).total_seconds() / 3600 if deadline else None
    tracker = source.startswith("airesetalert-") or source == "geminireset-rss"
    community = source.startswith("hn-") or item.get("verificacion") == "rumor_sin_confirmar"
    confidence, kind = ("media", "observado") if tracker else ("alta", "oficial")

    def has(pattern):
        return re.search(pattern, text, re.I)

    negated = has(r"\b(?:(?:no|not|without)\s+(?:a\s+)?(?:quota\s+|usage\s+)?reset|sin reinicio)\b")
    maintenance = (re.search("release|changelog", source, re.I)
                   and has(r"\b(?:fix(?:es|ed|ing)?|bugs?|display)\b"))
    feed_cat = item.get("feed_category", "").casefold()
    confirmed_feed = (
        feed_cat == "confirmed reset"
        or (source == "geminireset-rss" and has(r"confirmed reset|reset stated as done or in progress"))
    )

    if community:
        category, urgency = "rumor_o_pista", "media"
        confidence, kind = "baja", "rumor"
    elif item.get("completed"):
        category, urgency = "reinicio_global_reciente", "baja"
        deadline, local, precision = None, None, "sin_hora"
    elif item.get("phase") == "complete" or confirmed_feed:
        category, urgency = "reinicio_global_reciente", "alta"
        deadline, local, precision = None, None, "sin_hora"
    elif has(r"\[limit change\]") or feed_cat == "limit change":
        category, urgency = "cambio_de_limite", "media"
    elif maintenance or negated:
        category, urgency = "incidente_o_noticia", "baja"
    elif has(r"reset card|(?:free|bonus|complimentary|promo\w*)\s+(?:\d+\s+)?(?:credits?|tokens?|usage)"
             r"|créditos? gratis|créditos? gratuitos?|credits? for free|free (?:trial|month)|bono gratis"):
        category, urgency = "bono_o_credito_gratis", "alta"
    elif (source.startswith("airesetalert-") or (tracker and has(r"\breset\b"))
          or has(r"(?:quota|usage|global|limits?|cuota|límites?).{0,35}(?:reset|reinicio)"
                 r"|(?:reset(?:ting)?|reinicio).{0,35}(?:usage|quota|limits?|cuota|límites?)")):
        if (hours is not None and 0 < hours <= 48) or (
                hours is None and 0 <= age < 24 and has(r"tomorrow|mañana|landing|soon|today|hoy|will reset")):
            category, urgency = "reinicio_global_inminente", "critica"
        elif (hours is not None and -24 < hours <= 0) or (hours is None and 0 <= age < 24):
            category, urgency = "reinicio_global_reciente", "alta"
        elif hours is not None and hours > 48:
            category, urgency = "reinicio_global_inminente", "alta"
        else:
            category, urgency = "incidente_o_noticia", "alta" if tracker else "baja"
    elif has(r"rate limits?|usage limits?|quota (?:increase|change)|límites? de uso|\[limit"):
        category, urgency = "cambio_de_limite", "media"
    else:
        category, urgency = "incidente_o_noticia", "baja"
    extra = {"phase": "complete"} if confirmed_feed and not item.get("phase") else {}
    return dict(item, **extra, categoria=category, urgencia=urgency, confianza=confidence,
                source_type=kind, deadline_utc=deadline, deadline_local=local, precision=precision,
                verificacion="rumor_sin_confirmar" if community else kind,
                etiqueta="REFERENCIA_NO_EJECUTABLE")
