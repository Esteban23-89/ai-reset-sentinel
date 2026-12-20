import hashlib
import http.client
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

MONTHS = "ene feb mar abr may jun jul ago sep oct nov dic".split()
OFFSETS = dict(PST=-8, PDT=-7, UTC=0, EST=-5, EDT=-4, CLST=-3, CLT=-4)
WHEN = re.compile(
    r"\b(today|tomorrow|hoy|mañana)\b[\s,]*(?:(?:by|at|a las?|antes de las?|hasta las?)\s+)?"
    r"(\d{1,2})(?::([0-5]\d))?\s*(am|pm)?\s*(PST|PDT|PT|UTC|EST|EDT|CLST|CLT)\b", re.I)
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")


def clean(text, limit=1200):
    text = ANSI.sub("", str(text or ""))
    return " ".join("".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Cs") else c
                            for c in text).split())[:limit]


def instant(value):
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            dt = parsedate_to_datetime(value)
    if dt.tzinfo is None:
        raise ValueError("falta zona")
    return dt.astimezone(UTC)


def iso(dt):
    return instant(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


def extract_deadline(text, published_at, default_tz="America/Santiago"):
    match = WHEN.search(text)
    if not match or not published_at:
        return None, None, "sin_hora"
    day, hour, minute, half, zone = match.groups()
    hour, zone = int(hour), zone.upper()
    if hour > 23 or (half and not 1 <= hour <= 12):
        return None, None, "sin_hora"
    if half:
        hour = hour % 12 + 12 * (half.lower() == "pm")
    tz = ZoneInfo("America/Los_Angeles") if zone == "PT" else timezone(timedelta(hours=OFFSETS[zone]))
    date = instant(published_at).astimezone(tz).date()
    if day.lower() in ("tomorrow", "mañana"):
        date += timedelta(days=1)
    target = datetime(date.year, date.month, date.day, hour, int(minute or 0), tzinfo=tz)
    local = instant(target).astimezone(ZoneInfo(default_tz))
    label = local.tzname()
    if default_tz == "America/Santiago":
        label = "CLST" if local.dst() else "CLT"
    return iso(target), f"{local.day} {MONTHS[local.month-1]} {local:%Y · %H:%M} {label}", "minuto"


def link(url, base=""):
    try:
        url = urljoin(base, clean(url, 600))
        p = urlsplit(url)
        if p.scheme == "https" and p.hostname and p.username is None:
            return url
    except ValueError:
        pass
    return ""


def event_key(source, uid):
    return hashlib.sha256(f"{source}|{uid}".encode()).hexdigest()[:32]


def event(source, title, text, date, url, uid=""):
    try:
        published = iso(date)
    except (TypeError, ValueError, OverflowError):
        return None
    return dict(key=event_key(source, uid or published + "|" + (url or title)), source=source,
                title=clean(title, 240), text=clean(text), published_at=published,
                url=link(url), etiqueta="REFERENCIA_NO_EJECUTABLE")


def timely(item, now):
    return instant(item["published_at"]) <= instant(now) + timedelta(minutes=10)


class Page(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.rows, self.quotes, self.parts = [], [], []
        self.row = self.hero = self.quote = None
        self.phases = {}
        self.phase = None
        self.paragraph = False
        self.remaining = 65536
        self.hidden = 0
        self.feed(content.decode("utf-8", "replace") if isinstance(content, bytes) else content)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag in ("script", "style"):
            self.hidden += 1
        if tag == "li":
            self.phase = next((k for k in ("announce", "complete") if "role-" + k in classes), None)
            self.paragraph = False
            if self.phase:
                self.phases[self.phase] = dict(date="", parts=[])
        if tag == "p" and self.phase:
            self.paragraph = True
        if tag == "figure" and "hero-quote" in classes:
            self.hero = dict(url="", date="", parts=[])
        if tag == "blockquote":
            self.quote = None
            if len(self.quotes) < 20:
                if self.hero is None:
                    self.quote = dict(url=a.get("cite", ""), date="", parts=[])
                elif not self.hero.get("captured"):
                    self.quote = self.hero
                    self.hero["captured"] = True
                if self.quote:
                    self.quotes.append(self.quote)
        if tag == "a" and "reset-row" in classes and len(self.rows) < 200:
            self.row = dict(url=a.get("href"), date="", parts=[], title=[])
            self.rows.append(self.row)
        elif tag == "a" and self.hero:
            self.hero["url"] = a.get("href")
        current = self.phases.get(self.phase) or self.row or self.hero or self.quote
        if tag == "time" and current and a.get("datetime"):
            current["date"] = a["datetime"]
        if tag == "strong" and self.row:
            self.row["strong"] = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag == "li":
            self.phase = None
        if tag in ("p", "li"):
            self.paragraph = False
        if tag == "strong" and self.row:
            self.row["strong"] = False
        if tag == "a":
            self.row = None
        if tag == "blockquote":
            self.quote = None
        if tag == "figure":
            self.hero = None

    def handle_data(self, data):
        if self.hidden or not self.remaining:
            return
        raw = data.encode()[:self.remaining]
        self.remaining -= len(raw)
        data = raw.decode(errors="ignore")
        if self.phase and self.paragraph:
            self.phases[self.phase]["parts"].append(data)
        self.parts.append(data)
        if self.quote:
            self.quote["parts"].append(data)
        if self.row:
            self.row["parts"].append(data)
            if self.row.get("strong"):
                self.row["title"].append(data)


ROUND_URL = re.compile(r"https://airesetalert\.com/en/reset/([\w-]+)/?")


def parse_airesetalert_html(data, base_url="https://airesetalert.com/en/",
                            source_id="airesetalert-codex", *, detail_fetch=None, seen=(), now=None, closed=()):
    page = Page(data)
    items = []
    for row in page.rows:
        url = link(row["url"], base_url)
        summary = clean(" ".join(row["parts"]), 400)
        match = ROUND_URL.fullmatch(url)
        rid = match.group(1) if match else ""
        phase = "complete" if re.search(r"back to 100%", summary, re.I) else "announce"
        item = event(source_id, " ".join(row["title"]) or summary, summary, row["date"], url,
                     f"{rid}:{phase}" if rid else "")
        if item and (now is None or timely(item, now)):
            if rid:
                item.update(round_id=rid, phase=phase)
            items.append(item)
    items.sort(key=lambda x: x["published_at"], reverse=True)
    for quote in page.quotes:
        ref = link(quote["url"], base_url) if quote["url"] else ""
        match = next((i for i in items if ref and i["url"] == ref), None)
        try:
            stamp = instant(quote["date"])
            if now is not None and stamp > instant(now) + timedelta(minutes=10):
                continue
            if not match and items:
                def distance(i):
                    return abs((instant(i["published_at"]) - stamp).total_seconds())
                nearest = min(items, key=distance)
                if distance(nearest) <= 120:
                    match = nearest
            if match:
                match["published_at"] = iso(stamp)
        except (TypeError, ValueError, OverflowError):
            pass
        if match:
            match.update(quote=clean(" ".join(quote["parts"])), reference_url=ref)
    direct = ROUND_URL.fullmatch(base_url)
    detail = None
    # Revisit open rounds even after delivery so a later closure cancels reminders.
    newest = next((i for i in items if i.get("round_id") and i["round_id"] not in closed), None)
    if direct:
        detail, rid, url, fallback = page, direct.group(1), base_url, ""
    elif newest and page.phases:
        detail = page
    elif detail_fetch and newest:
        try:
            detail = Page(detail_fetch(newest["url"]))
        except (OSError, ValueError, http.client.HTTPException, EOFError):
            return items
    if detail is not None:
        if not direct:
            rid, url, fallback = newest["round_id"], newest["url"], newest["published_at"]
        for phase, row in detail.phases.items():
            text = clean(" ".join(row["parts"]))
            if not text:
                continue
            item = event(source_id, text, text, row["date"] or fallback,
                         url, f"{rid}:{phase}")
            if item and (now is None or timely(item, now)):
                item.update(round_id=rid, phase=phase, quote=text)
                items = [i for i in items if i["key"] != item["key"]]
                items.append(item)
        if newest and detail.quotes and "announce" not in detail.phases and newest["phase"] == "announce":
            newest["quote"] = clean(" ".join(detail.quotes[0]["parts"]))
    return items


class LimitedTree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.nodes = self.depth = 0

    def start(self, tag, attrs):
        self.nodes += 1
        self.depth += 1
        if self.nodes > 2000 or self.depth > 16:
            raise ValueError("feed demasiado grande o profundo")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def parse_rss_or_atom(data, source_id="geminireset-rss"):
    xml = data.decode("utf-8-sig") if isinstance(data, bytes) else data
    if "\0" in xml or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", xml, re.I):
        raise ValueError("DTD o entidad prohibida")
    root = ET.fromstring(xml, parser=ET.XMLParser(target=LimitedTree()))
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    if root.tag not in ("feed", "rss", "RDF"):
        raise ValueError("feed desconocido")
    items = []
    for node in root.iter():
        if node.tag not in ("item", "entry"):
            continue

        def field(*names):
            for name in names:
                child = node.find(name)
                if child is not None:
                    return "".join(child.itertext()).strip()
            return ""

        url = next((n.get("href") for n in node.findall("link")
                    if n.get("rel", "alternate") == "alternate" and n.get("href")), field("link"))
        title = clean(" ".join(Page(field("title")).parts))
        body = " ".join(Page(field("description", "summary", "content", "encoded")).parts)
        item = event(source_id, title, field("category") + " " + body,
                     field("pubDate", "published", "updated", "date"), url, field("guid", "id"))
        if title and item:
            item["feed_category"] = clean(field("category") or
                                          next((c.get("term") for c in node.findall("category")), ""), 80)
            items.append(item)
    return items


def parse_hn_json(data, source_id="hn-community"):
    items = []
    for hit in json.loads(data)["hits"][:10]:
        uid = str(hit.get("objectID", ""))
        item = event(source_id, hit.get("title"), " ".join(Page(hit.get("story_text") or "").parts),
                     hit.get("created_at"), "https://news.ycombinator.com/item?id=" + uid, uid)
        if item and item["title"]:
            item.update(confianza="baja", verificacion="rumor_sin_confirmar")
            items.append(item)
    return items
