"""Saved-screen pagination: page 1 can report one page while the screen has many.

Seen 2026-12-07 on screen 3540392: page 1 listed only page 1 in its pagination block, but
page 2 reported 12 pages. The walk must not stop after page 1, must dedupe by symbol, and
must stop when Screener serves the last page again for a page number past the end.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.engines.screener.client import screener_client as sc  # noqa: E402


class _Root:
    """Stand-in for a parsed page: knows its page number, has no title or table markup."""

    def __init__(self, page):
        self.page = page

    def select_one(self, _selector):
        return None

    def find(self, _name):
        return None


class _FakeClient(sc.ScreenerClient):
    """Serves canned pages through fetch_html; parsing is stubbed out."""

    def __init__(self, pages, total_pages_by_page):
        self.base_url = "https://www.screener.in"
        self._pages = pages  # page number -> list of symbols
        self._totals = total_pages_by_page  # page number -> total_pages reported
        self.requested = []

    def fetch_html(self, url, scope="default"):
        page = int(url.split("page=")[1].split("&")[0])
        self.requested.append(page)
        return (page, None)


def _patch_parser(monkeypatch, client):
    def parse_html(html):
        return _Root(html)  # the fake "html" is the page number

    def parse_data_table(root):
        symbols = client._pages.get(root.page, [])
        return {"columns": ["Company", "_symbol"],
                "rows": [{"Company": s, "_symbol": s} for s in symbols]}

    def parse_pagination(root):
        return {"current_page": 1, "total_pages": client._totals.get(root.page, 1)}

    monkeypatch.setattr(sc.P, "parse_html", parse_html)
    monkeypatch.setattr(sc.P, "parse_data_table", parse_data_table)
    monkeypatch.setattr(sc.P, "parse_pagination", parse_pagination)


def test_walks_past_page_one_even_when_page_one_reports_one_page(monkeypatch):
    pages = {1: ["A", "B"], 2: ["C", "D"], 3: ["E"]}
    totals = {1: 1, 2: 3, 3: 3}  # page 1 under-reports, as the live site did
    client = _FakeClient(pages, totals)
    _patch_parser(monkeypatch, client)

    res = client.get_screen_details(1, "x", include_all_pages=True, max_pages=40)

    assert res.ok
    assert [r["_symbol"] for r in res.data["rows"]] == ["A", "B", "C", "D", "E"]
    assert res.warnings == []


def test_stops_when_last_page_is_served_again(monkeypatch):
    pages = {1: ["A"], 2: ["B"], 3: ["C"]}
    totals = {1: 1, 2: 3, 3: 3}
    # Page 4 and onward return page 3 again: no new symbols, so the walk must stop.
    client = _FakeClient({**pages, 4: ["C"], 5: ["C"]}, {**totals, 4: 3, 5: 3})
    _patch_parser(monkeypatch, client)

    res = client.get_screen_details(1, "x", include_all_pages=True, max_pages=40)

    assert [r["_symbol"] for r in res.data["rows"]] == ["A", "B", "C"]
    assert max(client.requested) == 4  # stopped right after the repeat page


def test_warns_when_screen_has_more_pages_than_the_cap(monkeypatch):
    pages = {p: [f"S{p}"] for p in range(1, 6)}
    totals = {1: 1, 2: 9, 3: 9, 4: 9, 5: 9}
    client = _FakeClient(pages, totals)
    _patch_parser(monkeypatch, client)

    res = client.get_screen_details(1, "x", include_all_pages=True, max_pages=3)

    assert len(res.data["rows"]) == 3
    assert any("capped at 3" in w for w in res.warnings)
