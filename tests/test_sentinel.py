import contextlib
import gzip
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sentinel"))
from ai_reset_sentinel import cli, net, notifier, parsers, quota_bridge, state
from ai_reset_sentinel.update_check import check_for_update
from ai_reset_sentinel.classifier import classify

DATE = "2026-12-19T05:41:00Z"
NOW = "2026-12-19T06:00:00Z"
QUOTE = "OK fine. Reset landing tomorrow by 4pm PST. Merry GPT-6.3 Astra."
HERO = f"""<figure class="hero-quote"><blockquote>{QUOTE}</blockquote>
<figcaption><time datetime="{DATE}"></time><a href="https://x.com/example/status/1">Post</a>
</figcaption></figure>"""
ROW = f"""<a class="reset-row" href="/en/reset/1/"><time class="reset-row-date"
datetime="{DATE}"></time><strong>Usage limit reset &lt;img&gt;</strong>
<small>All paid users</small></a>"""
RSS = """<rss version="2.0"><channel><item><title>[Reset] Gemini</title>
<description><![CDATA[<b>Hello</b>]]></description>
<pubDate>Sat, 19 Dec 2026 05:41:00 GMT</pubDate></item></channel></rss>"""
USAGE = {"version": 1, "accounts": [{"id": "codex", "label": "Test",
         "windows": [{"kind": "weekly", "usedPercent": 35}]}]}


def example():
    return classify(dict(parsers.parse_airesetalert_html(HERO + ROW)[0], provider="codex"), NOW)


class Parsing(unittest.TestCase):
    def test_real_deadline(self):
        alert = example()
        self.assertEqual(alert["deadline_utc"], "2026-12-20T00:00:00Z")
        self.assertEqual(alert["deadline_local"], "19 dic 2026 · 21:00 CLST")
        self.assertEqual(alert["categoria"], "reinicio_global_inminente")
        self.assertEqual(alert["urgencia"], "critica")
        self.assertEqual(alert["quote"], QUOTE)

    def test_bounded_html(self):
        data = '<figure class="hero-quote">' + '<blockquote>abc</blockquote>' * 10000
        page = parsers.Page(data + '</figure>' + ROW * 250 + 'á' * 70000)
        self.assertLessEqual(len(page.quotes), 20)
        self.assertEqual(len(page.rows), 200)
        self.assertLessEqual(len("".join(page.parts).encode()), 65536)
        with patch.object(parsers, "clean", wraps=parsers.clean) as clean:
            parsers.parse_airesetalert_html(data + '</figure>' + ROW)
            self.assertLess(clean.call_count, 50)

    def test_detail_timeline(self):
        detail = f"""<li class="role-announce"><time datetime="{DATE}"></time><p>{QUOTE}</p></li>
        <li class="entry role-complete"><time datetime="{NOW}"></time><p>Back to 100%</p></li>"""
        rows = parsers.parse_airesetalert_html(detail, "https://airesetalert.com/en/reset/a-1/")
        self.assertEqual([(i["phase"], i["quote"]) for i in rows],
                         [("announce", QUOTE), ("complete", "Back to 100%")])
        self.assertEqual(len({i["key"] for i in rows}), 2)

    def test_xml_limits(self):
        for body in ("<n/>" * 2000, "<n>" * 16 + "</n>" * 16):
            with self.assertRaises(ValueError):
                parsers.parse_rss_or_atom(f"<rss>{body}</rss>")

    def test_categories(self):
        for title, source, expected in [
                ("[Limit change] no reset", "geminireset-rss", "cambio_de_limite"),
                ("[Limit change] usage reset", "airesetalert-codex", "cambio_de_limite"),
                ("Fix usage limit reset display bug", "codex-releases", "incidente_o_noticia")]:
            row = parsers.event(source, title, "", DATE, "")
            self.assertEqual(classify(row, NOW)["categoria"], expected)
        for text in ("no reset", "not a reset", "without reset", "sin reinicio"):
            row = parsers.event("airesetalert-codex", text, "", DATE, "")
            self.assertFalse(classify(row, NOW)["categoria"].startswith("reinicio"))

    def test_zones(self):
        for text, result in [
                ("today 5pm PDT", "2026-12-19T00:00:00Z"),
                ("mañana 12:00 UTC", "2026-12-20T12:00:00Z"),
                ("hoy a las 16:00 CLST", "2026-12-19T19:00:00Z"),
                ("tomorrow 4pm PT", "2026-12-20T00:00:00Z"),
                ("today 12am EST", "2026-12-19T05:00:00Z"),
                ("today 12pm EDT", "2026-12-19T16:00:00Z"),
                ("tomorrow", None), ("hoy 24:00 UTC", None)]:
            with self.subTest(text=text):
                self.assertEqual(parsers.extract_deadline(text, DATE, "UTC")[0], result)

    def test_rows_and_detail(self):
        older = ROW.replace("19T", "18T").replace("/1/", "/2/")
        rows = parsers.parse_airesetalert_html(HERO + older + ROW)
        self.assertEqual(len(rows), 2)
        self.assertNotIn("quote", rows[1])
        fetch = Mock(return_value=f"<blockquote>{QUOTE}</blockquote>")
        rows = parsers.parse_airesetalert_html(older + ROW, detail_fetch=fetch)
        fetch.assert_called_once_with("https://airesetalert.com/en/reset/1/")
        self.assertEqual(rows[0]["quote"], QUOTE)
        self.assertEqual(classify(rows[1], NOW)["urgencia"], "alta")

    def test_feeds(self):
        row = parsers.parse_rss_or_atom(RSS)[0]
        self.assertEqual(row["text"], "Hello")
        self.assertEqual(classify(row, NOW)["urgencia"], "alta")
        atom = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Free credits</title><published>{DATE}</published>
        <link href="https://example.org/"/></entry></feed>"""
        row = parsers.parse_rss_or_atom(atom, "official")[0]
        self.assertEqual(classify(row, NOW)["categoria"], "bono_o_credito_gratis")
        self.assertEqual(row["url"], "https://example.org/")

    def test_rumor(self):
        rows = parsers.parse_hn_json(json.dumps({"hits": [
            {"title": "Free credits", "created_at": DATE, "objectID": str(i)} for i in range(15)]}))
        self.assertEqual(len(rows), 10)
        alert = classify(rows[0], NOW)
        self.assertEqual((alert["confianza"], alert["verificacion"]), ("baja", "rumor_sin_confirmar"))
        self.assertEqual(alert["urgencia"], "media")

    def test_xxe(self):
        for attack in ("<!DOCTYPE rss><rss/>", "<!ENTITY a 'abc'>", "<!DOCTYPE rss>".encode("utf-16le")):
            with self.assertRaises(ValueError):
                parsers.parse_rss_or_atom(attack)


class Boundaries(unittest.TestCase):
    def test_unsafe_hosts(self):
        for url in ("http://example.org", "https://127.0.0.1", "https://169.254.169.254",
                    "https://[::1]/", "https://x.com/post", "https://224.0.0.1"):
            with self.assertRaises(ValueError):
                net.fetch(url)
        for url in ("http://localhost.example.org", "http://127.0.0.1@evil.org",
                    "https://example.org", "http://127.0.0.2"):
            with self.assertRaises(ValueError):
                net.validate_url(url, local=True)
        self.assertEqual(net.validate_url("http://[::1]:4321/", local=True).hostname, "::1")

    def test_redirect(self):
        for target in ("http://github.com/", "https://github.com.example.org/",
                       "https://fakegithub.com/", "https://api.github.com:8443/"):
            with self.subTest(target=target), patch.object(net, "resolve") as resolve, patch.object(
                    net.http.client, "HTTPSConnection") as conn:
                response = conn.return_value.getresponse.return_value.__enter__.return_value
                response.status = 302
                response.getheader.return_value = target
                with self.assertRaises(ValueError):
                    net.fetch("https://github.com/")
                resolve.assert_called_once_with("github.com", 443, False)
                self.assertEqual(conn.call_count, 1)

    def test_public_port(self):
        with patch.object(net, "resolve") as resolve:
            with self.assertRaises(ValueError):
                net.fetch("https://github.com:8443/")
            resolve.assert_not_called()

    def test_allowed_destinations(self):
        with patch.object(net, "resolve"), patch.object(net.http.client, "HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = ""
            response.read.return_value = b"ok"
            for source in cli.SOURCES:
                self.assertEqual(net.fetch(source.url), b"ok")
            self.assertEqual(net.fetch("https://raw.githubusercontent.com:443/"), b"ok")
            self.assertEqual(net.fetch("https://example.org:8443/", payload=b"{}"), b"ok")
            self.assertEqual(net.fetch("https://localhost:4321/", local=True), b"ok")

    def test_gzip(self):
        with self.assertRaises(ValueError):
            net.unpack(gzip.compress(b"a" * (net.MAX_UNPACKED + 1)), "gzip")

    def test_quota(self):
        self.assertEqual(quota_bridge.parse_usage(json.dumps(USAGE)), {"codex": 35})
        with patch.object(quota_bridge, "fetch", side_effect=TimeoutError) as fetch:
            self.assertIsNone(quota_bridge.read_usage("https://example.org"))
            fetch.assert_not_called()
            self.assertIsNone(quota_bridge.read_usage("http://127.0.0.1:47891/usage"))
            self.assertIsNone(quota_bridge.read_usage(None))

    def test_desktop(self):
        with patch.object(notifier.shutil, "which", return_value="notify-send"), patch.object(
                notifier.subprocess, "run") as run:
            notifier.notify("desktop", "--title", "\x1b[31m<b> &\0", True, webhook=False)
            args = run.call_args.args[0]
            self.assertFalse(run.call_args.kwargs["shell"])
            self.assertEqual(args[-3:], ["--", "--title", "&lt;b&gt; &amp;"])
            self.assertIn("--urgency=critical", args)

    def test_desktop_octal(self):
        with patch.object(notifier.shutil, "which", return_value="notify-send"), patch.object(
                notifier.subprocess, "run") as run:
            notifier.notify("desktop", r"\074a", r"\074a href=&", webhook=False)
            self.assertEqual(run.call_args.args[0][-3:], ["--", "＼074a", "＼074a href=&amp;"])
            self.assertFalse(run.call_args.kwargs["shell"])

    def test_reminder(self):
        alert = example()
        seen = {alert["key"]}
        late = "2026-12-19T22:01:00Z"
        self.assertEqual(notifier.due(alert, set(), set(), NOW), "inicial")
        self.assertIsNone(notifier.due(alert, seen, set(), "2026-12-19T22:00:00Z"))
        self.assertEqual(notifier.due(alert, seen, set(), late, 35), "recordatorio")
        self.assertEqual(notifier.due(alert, seen, set(), late), "recordatorio")
        self.assertIsNone(notifier.due(alert, seen, set(), late, 100))
        self.assertIsNone(notifier.due(alert, seen, seen, late, 35))
        title, body = notifier.message(alert, late, 35, "recordatorio")
        self.assertEqual(title, "Codex · Recordatorio de reinicio")
        self.assertEqual(body.splitlines(), [
            "Plazo estimado · 21:00 CLST · 19 dic 2026",
            "En 1 h 59 min",
            "Vía AI Reset Alert",
        ])

    def test_desktop_notice_preserves_lines_and_escapes_each_line(self):
        with patch.object(notifier.shutil, "which", return_value="notify-send"), patch.object(
                notifier.subprocess, "run") as run:
            notifier.notify("desktop", "Codex · Reinicio anunciado",
                            "Hasta las 21:00 CLST\n<b> & 56 % de saldo", webhook=False, dashboard=True)
            self.assertEqual(run.call_args.args[0][-1],
                             "Hasta las 21:00 CLST\n&lt;b&gt; &amp; 56 % de saldo\nBandeja → Abrir dashboard")

    def test_reset_states(self):
        alert = example()
        _, expired = notifier.message(alert, "2026-12-20T01:00:00Z", None, "inicial")
        self.assertIn("Reinicio pendiente de confirmar", expired)
        self.assertNotIn("En ", expired)
        title, completed = notifier.message(dict(alert, phase="complete"), NOW, None, "inicial")
        self.assertEqual(title, "Codex · Reinicio confirmado")
        self.assertNotIn("Hasta las", completed)
        self.assertNotIn("saldo", completed)
        other = dict(alert, provider="antigravity")
        self.assertIn("65 % de saldo", notifier.message(other, NOW, 35, "inicial")[1])
        _, unknown = notifier.message(dict(alert, deadline_utc=None, deadline_local=None),
                                      NOW, None, "inicial")
        self.assertIn("Hora del reinicio por confirmar", unknown)
        self.assertNotIn("% de saldo", unknown)

    def test_bonus_notice_uses_short_detail_without_link(self):
        alert = dict(example(), categoria="bono_o_credito_gratis",
                     quote="Créditos disponibles. https://example.org/promo " + "a" * 160)
        title, body = notifier.message(alert, NOW, None, "inicial")
        self.assertEqual(title, "Codex · Créditos gratis")
        self.assertTrue(body.startswith("Créditos disponibles."))
        self.assertNotIn("https://", body)
        self.assertLessEqual(len(body.splitlines()[0]), 121)


    def test_christmas_dashboard(self):
        alert = example()
        title, body = notifier.message(alert, NOW, 35, "inicial")
        self.assertEqual(title, "Codex · Reinicio anunciado")
        self.assertTrue(body.startswith("Plazo estimado · 21:00 CLST · 19 dic 2026"))
        card = state._render_card(cli.export(alert))
        self.assertIn(QUOTE, card)
        self.assertIn("https://x.com/example/status/1", card)
        self.assertIn("Publicado ·", card)

    def test_updated_deadline(self):
        item = dict(example(), quote="Nuevo plazo: mañana a las 5pm PST", text="")
        alert = classify(item, NOW)
        title, body = notifier.message(alert, NOW, 100, "inicial")
        self.assertEqual(title, "Codex · Nuevo plazo de reinicio")
        self.assertIn("Plazo actualizado · 22:00 CLST", body)
        self.assertNotIn("saldo", body)
        self.assertIn("Nuevo plazo de reinicio", state._render_card(cli.export(alert)))
        self.assertEqual(notifier.reset_stage(dict(alert, quote="¿Nuevo plazo?")), "announced")

    def test_rollout_requires_explicit_evidence(self):
        alert = classify(dict(example(), quote="Reset is rolling out now.", text=""), NOW)
        title, body = notifier.message(alert, NOW, None, "inicial")
        self.assertEqual(title, "Codex · Reinicio en despliegue")
        self.assertNotIn("saldo", body)
        self.assertIn("Reinicio en despliegue", state._render_card(cli.export(alert)))
        for phrase in ("Reset is not rolling out now.", "Reset is rolling out now?", ""):
            self.assertEqual(notifier.reset_stage(dict(alert, quote=phrase)), "announced")

    def test_expiry_does_not_confirm(self):
        late = "2026-12-20T00:00:00Z"
        alert = classify(example(), late)
        self.assertEqual(notifier.message(alert, late, None, "inicial")[0], "Codex · Plazo vencido")
        row = cli.export(alert)
        row.pop("reset_stage")
        page = state.dashboard(dict(alerts=[row], generated_at=late))
        self.assertIn("Reinicio sin confirmar", page)
        self.assertNotIn("OCURRIDO", page)
        self.assertNotIn("ya ocurrieron", page)
        confirmed = classify(dict(alert, phase="complete"), late)
        self.assertIn("Reinicio confirmado", state._render_card(cli.export(confirmed)))
        self.assertNotIn("100 %", notifier.message(confirmed, late, 65, "inicial")[1])

class Updates(unittest.TestCase):
    url = "https://github.com/Esteban23-89/ai-reset-sentinel/releases/tag/v0.10.0"

    def metadata(self, url):
        return json.dumps({"tag_name": "v0.10.0", "html_url": url}).encode()

    def test_new_release(self):
        with patch.object(net, "fetch", return_value=self.metadata(self.url)) as get:
            self.assertEqual(check_for_update("0.2.0"), {
                "update_available": True, "latest": "v0.10.0", "url": self.url})
            get.assert_called_once_with(
                "https://api.github.com/repos/Esteban23-89/ai-reset-sentinel/releases/latest",
                timeout=3, max_bytes=128 * 1024, follow_redirects=False)

    def test_current(self):
        for version in ("v0.10.0", "1.0.0"):
            result = check_for_update(version, fetcher=Mock(return_value=self.metadata(self.url)))
            self.assertFalse(result["update_available"])

    def test_network_error(self):
        self.assertIsNone(check_for_update("0.2.0", fetcher=Mock(side_effect=TimeoutError)))

    def test_invalid_metadata(self):
        for raw in (self.metadata(self.url.replace("github.com", "github.com.example.org")),
                    self.metadata("javascript:alert(1)"), self.metadata(self.url + "/asset"),
                    self.metadata(self.url) + b" " * 131072, b"{}", b"invalid"):
            self.assertIsNone(check_for_update("0.2.0", fetcher=Mock(return_value=raw)))
        get = Mock()
        self.assertIsNone(check_for_update("0.2.0", "../other/repo", get))
        get.assert_not_called()

    def test_metadata_limits(self):
        with patch.object(net, "resolve"), patch.object(net.http.client, "HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "gzip"
            response.read.return_value = gzip.compress(self.metadata(self.url) + b" " * 131072)
            self.assertIsNone(check_for_update("0.2.0"))
            response.read.assert_called_once_with(131073)


class Offline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base / "state"

    def check_args(self):
        return ["check", "--fixtures-dir", str(self.base), "--state-dir", str(self.folder),
                "--notify", "stdout"]

    def test_previous_key(self):
        url = "https://airesetalert.com/en/reset/1/"
        old = parsers.event("airesetalert-codex", "Usage reset", "Usage reset", DATE, url)
        old["provider"] = "codex"
        with state.locked(self.folder) as root:
            state.write(root, "state.json", dict(history=[old], seen_keys=[old["key"]]))
        (self.base / "airesetalert-codex.html").write_text(ROW.replace(DATE, NOW))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(self.check_args()), 0)
        self.assertNotIn("inicial", output.getvalue())
        self.assertEqual(len(json.loads((self.folder / "state.json").read_text())["history"]), 1)

    def test_detail_rotation(self):
        for source in cli.SOURCES[:3]:
            (self.base / f"{source.id}.html").write_text(ROW)
        (self.base / "detail-1.html").write_text(f"<blockquote>{QUOTE}</blockquote>")
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(2):
                self.assertEqual(cli.main(self.check_args()), 0)
        history = json.loads((self.folder / "state.json").read_text())["history"]
        self.assertEqual([i.get("quote") for i in history], [QUOTE] * 3)

    def test_round_closure(self):
        (self.base / "airesetalert-codex.html").write_text(ROW)
        detail = self.base / "detail-1.html"
        detail.write_text(f'<li class="role-announce"><time datetime="{DATE}"></time><p>{QUOTE}</p></li>')
        late = "2026-12-19T22:01:00Z"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(self.check_args()), 0)
            (self.base / "now.txt").write_text(late)
            detail.write_text(f'<li class="role-complete"><time datetime="{late}"></time>'
                              '<p>Back to 100%</p></li>')
            self.assertEqual(cli.main(self.check_args()), 0)
            self.assertEqual(cli.main(self.check_args()), 0)
        history = json.loads((self.folder / "state.json").read_text())["history"]
        self.assertEqual({i["quote"] for i in history}, {QUOTE, "Back to 100%"})
        self.assertEqual({i["round_id"] for i in history}, {"1"})
        self.assertEqual(len({i["key"] for i in history}), 2)
        self.assertEqual(output.getvalue().count("Codex · Reinicio anunciado"), 1)
        self.assertEqual(output.getvalue().count("Codex · Reinicio confirmado"), 1)
        self.assertNotIn("recordatorio", output.getvalue())

    def test_future_and_source_budget(self):
        rows = "".join(ROW.replace("/1/", f"/{i}/") for i in range(100))
        (self.base / "airesetalert-codex.html").write_text(rows.replace("2026", "2099") + rows)
        (self.base / "openai-status.xml").write_text(
            RSS.replace("[Reset] Gemini", "Free credits").replace("05:41", "05:30"))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(self.check_args()), 0)
        self.assertIn("Codex · Créditos gratis", output.getvalue())
        history = json.loads((self.folder / "state.json").read_text())["history"]
        self.assertFalse(any(i["published_at"].startswith("2099") for i in history))
        self.assertEqual(len(history), 13)

    def test_delivery_checkpoint_and_cap(self):
        (self.base / "airesetalert-codex.html").write_text(
            "".join(ROW.replace("/1/", f"/{i}/") for i in range(5)))
        with patch.object(notifier, "notify", side_effect=[True, TimeoutError]), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(self.check_args()), 2)
        path = self.folder / "state.json"
        self.assertEqual(len(json.loads(path.read_text())["seen_keys"]), 1)
        with patch.object(notifier, "notify", return_value=True) as send, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(self.check_args()), 0)
            self.assertEqual(send.call_count, 3)
            self.assertEqual(cli.main(self.check_args()), 0)
            self.assertEqual(send.call_count, 4)
        self.assertEqual(len(json.loads(path.read_text())["seen_keys"]), 5)

    def test_link_lock(self):
        with state.locked(self.folder) as root:
            with self.assertRaises(BlockingIOError):
                with state.locked(self.folder):
                    self.fail()
            target = self.base / "original"
            target.write_text("{}")
            name = self.folder / "state.json"
            for create in (name.symlink_to, name.hardlink_to):
                create(target)
                with self.assertRaises(ValueError):
                    state.read(root)
                with self.assertRaises(ValueError):
                    state.write(root, "state.json", {})
                name.unlink()

    def test_cli(self):
        source = self.base / "airesetalert-codex.html"
        source.write_text(ROW)
        (self.base / "detail-1.html").write_text(f"<blockquote>{QUOTE}</blockquote>")
        (self.base / "usage.json").write_text(json.dumps(USAGE))
        args = ["check", "--fixtures-dir", str(self.base), "--state-dir", str(self.folder),
                "--notify", "stdout", "--export-cc-json"]
        with patch.object(net, "fetch", side_effect=AssertionError) as fetch, patch.object(
                notifier, "fetch", side_effect=AssertionError) as post, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(output.getvalue().count("Codex · Reinicio anunciado"), 1)
            source.unlink()
            (self.base / "now.txt").write_text("2026-12-19T22:01:00Z")
            self.assertEqual(cli.main(args), 1)
            self.assertEqual(cli.main(args), 1)
            self.assertEqual(output.getvalue().count("Codex · Recordatorio de reinicio"), 1)
            fetch.assert_not_called()
            post.assert_not_called()
        for name in ("state.json", "latest_alerts.json", "cc.json", "dashboard.html"):
            self.assertEqual((self.folder / name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        data = json.loads((self.folder / "state.json").read_text())
        self.assertIn("airesetalert-codex", data["sources_failed"])
        self.assertEqual(data["seen_keys"], data["reminded_keys"])
        alert = json.loads((self.folder / "latest_alerts.json").read_text())["alerts"][0]
        self.assertEqual(alert["severity"], "critica")
        dashboard = (self.folder / "dashboard.html").read_text()
        self.assertIn("&lt;img&gt;", dashboard)
        self.assertNotIn("<img>", dashboard)
        self.assertTrue(dashboard.endswith("</html>"))

    def test_dry(self):
        (self.base / "geminireset-rss.xml").write_text(RSS)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["check", "--fixtures-dir", str(self.base), "--dry-run",
                                       "--state-dir", str(self.folder), "--json"]), 0)
        self.assertFalse(self.folder.exists())
        self.assertEqual(json.loads(output.getvalue())["alerts"][0]["severity"], "alta")

    def test_status_render_and_sources(self):
        (self.base / "geminireset-rss.xml").write_text(RSS)
        directory = ["--state-dir", str(self.folder)]
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["check", "--fixtures-dir", str(self.base),
                                       "--notify", "none", *directory]), 0)
            self.assertEqual(cli.main(["status", "--json", *directory]), 0)
            self.assertEqual(json.loads(output.getvalue())["sources_ok"], ["geminireset-rss"])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["sources", "--no-community"]), 0)
            self.assertFalse(any(s["format"] == "json" for s in json.loads(output.getvalue())))
        self.assertEqual(cli.main(["render-html", *directory]), 0)
        with patch.object(notifier, "notify", return_value=True) as send:
            self.assertEqual(cli.main(["test-notify"]), 0)
            send.assert_called_once()

    def test_failed_delivery_retry(self):
        (self.base / "airesetalert-codex.html").write_text(HERO + ROW)
        args = ["check", "--fixtures-dir", str(self.base), "--state-dir", str(self.folder),
                "--notify", "stdout"]
        with patch.object(notifier, "notify", side_effect=[False, True]) as send, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(args), 1)
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(send.call_count, 2)

    def test_detail_budget(self):
        args = cli.arguments(["check", "--no-community"])
        with patch.object(net, "fetch", return_value=ROW) as get:
            ok, _, _ = cli.collect(args, cli.SOURCES[:3], {})
            self.assertEqual(len(ok), 3)
            self.assertEqual(sum(call.kwargs.get("timeout") == 3 for call in get.call_args_list), 2)

    def test_webhook_private(self):
        with patch.dict(os.environ, {"AI_RESET_SENTINEL_WEBHOOK_URL": "https://example.org/hook"}), \
                patch.object(notifier, "fetch", side_effect=TimeoutError) as send, \
                patch.object(notifier.shutil, "which", return_value=None):
            self.assertFalse(notifier.notify("desktop", "test", "body"))
            send.assert_called_once()
            self.assertNotIn(b"example.org", send.call_args.kwargs["payload"])

    def test_calendar_archive(self):
        (self.base / "airesetalert-codex.html").write_text(HERO + ROW)
        (self.base / "now.txt").write_text("2026-12-24T22:00:00Z")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["check", "--fixtures-dir", str(self.base), "--json",
                                       "--state-dir", str(self.folder)]), 0)
        self.assertEqual(json.loads(output.getvalue())["alerts"], [])
        self.assertEqual(len(json.loads((self.folder / "state.json").read_text())["history"]), 1)
