from contextlib import contextmanager
from functools import partial
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urljoin, urlsplit, unquote

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
PREFIX = "/ma-dev.github.io/"
PAGES = sorted(SITE.rglob("*.html"))


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@contextmanager
def serve():
    with TemporaryDirectory() as directory:
        (Path(directory) / "ma-dev.github.io").symlink_to(SITE, target_is_directory=True)
        handler = partial(QuietHandler, directory=directory)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}" + PREFIX
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []
        self.ids = set()

    def handle_starttag(self, tag, attributes):
        for key, value in attributes:
            if key in ("href", "src") and value:
                self.references.append(value)
            if key == "id" and value:
                self.ids.add(value)


def verify_links():
    documents = {}
    for page in PAGES:
        parsed = Links()
        parsed.feed(page.read_text(encoding="utf-8"))
        documents[page.resolve()] = parsed
    for page, parsed in documents.items():
        source = "https://example.invalid" + PREFIX + page.relative_to(SITE).as_posix()
        for reference in parsed.references:
            url = urlsplit(urljoin(source, reference))
            if url.scheme not in ("http", "https") or url.netloc != "example.invalid":
                continue
            assert url.path.startswith(PREFIX), (page, reference)
            target = SITE / unquote(url.path[len(PREFIX):])
            if target.is_dir():
                target = target / "index.html"
            assert target.is_file(), (page, reference)
            if url.fragment and target.suffix == ".html":
                assert unquote(url.fragment) in documents[target.resolve()].ids, (page, reference)


def visit(page, url):
    errors = []
    def on_error(error):
        errors.append(str(error))
    page.on("pageerror", on_error)
    try:
        response = page.goto(url, wait_until="load")
        assert response and response.ok, url
        assert page.locator("h1").count() == 1, url
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), url
        for img in page.locator("img").all():
            img.scroll_into_view_if_needed()
            img.evaluate("(img) => img.decode()")
            assert img.get_attribute("alt"), url
        assert not errors, (url, errors)
    finally:
        page.remove_listener("pageerror", on_error)


def check_demos(page, base):
    visit(page, base + "demos/syncbridge.html")
    page.locator("#all").click()
    assert page.locator("#rows .delivered").count() == 3
    assert page.locator("#rows .dead").count() == 1
    page.get_by_role("button", name="Replay").click()
    assert page.locator("#rows .queued").count() == 1
    page.locator("#all").click()
    assert page.locator("#rows .dead").count() == 1
    page.locator("#reset").click()
    assert page.locator("#rows .queued").count() == 4

    visit(page, base + "demos/cutovercheck.html")
    assert "BLOCKED" in page.locator("#status").inner_text()
    assert page.locator("#issues tr").count() == 5
    page.locator("#clean").click()
    assert "READY" in page.locator("#status").inner_text()
    assert page.locator("#issues tr").count() == 0
    page.locator("#sample").click()
    assert page.locator("#issues tr").count() == 5


def run():
    with serve() as base, sync_playwright() as playwright:
        with playwright.chromium.launch() as browser:
            # The print stylesheet produces the downloadable résumé.
            desktop = browser.new_page(viewport={"width": 1440, "height": 1000})
            desktop.goto(base + "resume.html")
            pdf = SITE / "assets" / "Mujtaba_Ali_Resume.pdf"
            desktop.pdf(path=pdf, prefer_css_page_size=True, print_background=False)
            assert pdf.stat().st_size > 1000
            desktop.close()
            verify_links()
            for width in (1440, 390, 320):
                page = browser.new_page(viewport={"width": width, "height": 900})
                for html in PAGES:
                    visit(page, base + html.relative_to(SITE).as_posix())
                check_demos(page, base)
                page.close()
        for engine in (playwright.firefox, playwright.webkit):
            with engine.launch() as browser:
                for width in (1440, 390):
                    page = browser.new_page(viewport={"width": width, "height": 900})
                    for path in ("index.html", "projects/index.html", "projects/syncbridge.html", "about.html", "resume.html"):
                        visit(page, base + path)
                    check_demos(page, base)
                    page.close()
    print(f"Checked {len(PAGES)} HTML pages, internal links, responsive layouts and demo scenarios.")


if __name__ == "__main__":
    run()
