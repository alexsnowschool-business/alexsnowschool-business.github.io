"""
Tests for ProgressLogger and WikidataArtists.resolve_many progress/caching.
No network: the Wikidata lookup is faked and the clock is controlled.
Run with: python3 test/test_progress.py   (or pytest)
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.utils.progress import ProgressLogger, format_duration  # noqa: E402
from src.utils.wikidata_artists import WikidataArtists  # noqa: E402


class Capture:
    def __init__(self):
        self.lines = []

    def info(self, msg):
        self.lines.append(msg)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_format_duration():
    assert format_duration(75) == "1:15"
    assert format_duration(3725) == "1:02:05"
    assert format_duration(-3) == "0:00"


def test_logs_every_n_with_percent_and_eta():
    log, clock = Capture(), Clock()
    p = ProgressLogger(log, "Stage", 100, every=25, every_seconds=9999, clock=clock)
    for _ in range(25):
        clock.t += 2
        p.advance()
    assert len(log.lines) == 1
    # 25 done in 50s -> 75 left at 2s each = 150s
    assert log.lines[0] == "Stage: 25/100 (25%) | elapsed 0:50 | ETA 2:30"


def test_heartbeat_logs_when_items_are_slow():
    log, clock = Capture(), Clock()
    p = ProgressLogger(log, "Stage", 100, every=50, every_seconds=60, clock=clock)
    clock.t = 90
    p.advance(1)
    assert len(log.lines) == 1 and "1/100" in log.lines[0]


def test_detail_and_completion_logged_once():
    log, clock = Capture(), Clock()
    p = ProgressLogger(log, "Stage", 2, every=1, clock=clock)
    p.advance(1, "a")
    p.advance(1, "b")
    p.finish()  # already logged the completed state -> no duplicate
    assert len(log.lines) == 2
    assert log.lines[-1].endswith("| b") and "2/2 (100%)" in log.lines[-1]


def make_resolver(outcomes):
    r = WikidataArtists(cache_file=Path(tempfile.mkdtemp()) / "wd.json")

    def fake_lookup(name):
        outcome = outcomes[name]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    r._lookup = fake_lookup
    return r


def test_resolve_many_caches_counts_and_does_not_cache_failures():
    profile = {"name": "Claude Monet", "qid": "Q296", "years": "1840–1926", "country": "France", "movement": "Impressionism"}
    r = make_resolver({"Claude Monet": profile, "Tony Benn": None, "Flaky Name": RuntimeError("boom")})
    out = r.resolve_many(["Claude Monet", "Tony Benn", "Flaky Name", "Claude Monet"])
    assert out["Claude Monet"] == profile and out["Tony Benn"] is None and out["Flaky Name"] is None
    saved = r.cache_file.read_text(encoding="utf-8")
    assert "claude monet" in saved and "tony benn" in saved and "flaky name" not in saved  # failure retried next run

    # A second run only looks up what is not cached (the failed name).
    calls = []
    r._lookup = lambda n: (calls.append(n), None)[1]
    r.resolve_many(["Claude Monet", "Tony Benn", "Flaky Name"])
    assert calls == ["Flaky Name"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
