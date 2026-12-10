import json
import stat
from datetime import datetime, timedelta, timezone

import pytest

from sw.kiosk import consent
from sw.kiosk import journal as j

KST = timezone(timedelta(hours=9))


class Clock:
    def __init__(self, start=datetime(2026, 12, 11, 14, 30, 0, tzinfo=KST)):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock():
    return Clock()


def test_each_event_is_one_line_on_disk_right_away(tmp_path, clock):
    journal = j.Journal(tmp_path, clock=clock)
    assert journal.append("s1", "session_opened", stamp="20261211_143000")
    path = tmp_path / "journal" / "2026-12-11.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert line["session"] == "s1"
    assert line["ev"] == "session_opened"
    assert line["stamp"] == "20261211_143000"
    assert line["seq"] == 1
    assert line["t"].startswith("2026-12-11T14:30:00.000")


def test_file_is_private(tmp_path, clock):
    j.Journal(tmp_path, clock=clock).append("s1", "x")
    mode = (tmp_path / "journal" / "2026-12-11.jsonl").stat().st_mode
    assert stat.S_IMODE(mode) == 0o600


def test_new_day_starts_a_new_file(tmp_path, clock):
    journal = j.Journal(tmp_path, clock=clock)
    journal.append("s1", "a")
    clock.advance(24 * 3600)
    journal.append("s2", "b")
    names = sorted(p.name for p in (tmp_path / "journal").iterdir())
    assert names == ["2026-12-11.jsonl", "2026-12-12.jsonl"]


def test_korean_text_is_stored_readably(tmp_path, clock):
    j.Journal(tmp_path, clock=clock).append("s1", "answer", q="x", value="네")
    assert "네" in (tmp_path / "journal" / "2026-12-11.jsonl").read_text("utf-8")


def test_a_torn_line_loses_only_itself(tmp_path, clock):
    journal = j.Journal(tmp_path, clock=clock)
    journal.append("s1", "answer", q="q1", value=1)
    path = journal.path_for(clock())
    # A crash in the middle of writing the second line.
    with path.open("a", encoding="utf-8") as f:
        f.write('{"seq": 2, "session": "s1", "ev": "ans')
    # The app restarts and keeps writing.
    j.Journal(tmp_path, clock=clock, run="second").append(
        "s1", "answer", q="q2", value=2
    )
    lines = j.read_lines(path)
    assert [line.get("q") for line in lines] == ["q1", "q2"]


def test_failed_write_is_kept_and_retried(tmp_path, clock, monkeypatch):
    journal = j.Journal(tmp_path, clock=clock)
    real = j._append_line
    calls = {"fail": True}

    def flaky(path, text):
        if calls["fail"]:
            raise OSError("disk unavailable")
        real(path, text)

    monkeypatch.setattr(j, "_append_line", flaky)
    assert not journal.append("s1", "first")
    assert not journal.ok
    assert "disk unavailable" in journal.last_error
    calls["fail"] = False
    assert journal.append("s1", "second")
    assert journal.ok
    evs = [line["ev"] for line in j.read_lines(journal.path_for(clock()))]
    assert evs == ["first", "second"]


def test_read_all_merges_copies_without_duplicates(tmp_path, clock):
    a, b = tmp_path / "a", tmp_path / "b"
    journal = j.Journal(a, clock=clock, run="r1")
    journal.append("s1", "one")
    clock.advance(1)
    journal.append("s1", "two")
    (b / "journal").mkdir(parents=True)
    (b / "journal" / "2026-12-11.jsonl").write_text(
        (a / "journal" / "2026-12-11.jsonl").read_text("utf-8"), "utf-8"
    )
    assert [line["ev"] for line in j.read_all([a, b])] == ["one", "two"]


def test_rebuild_a_session_that_never_closed(tmp_path, clock):
    journal = j.Journal(tmp_path, clock=clock)
    journal.append("s1", "session_opened", stamp="20261211_143000", motion="m")
    journal.append("s1", "terms_answered", accepted=True, consent={"sns": False})
    journal.append("s1", "answer", q="fair_price_krw", value=20000,
                   extra={"fair_price_plus": True})  # fmt: skip
    journal.append("s1", "contact", contact={"kind": "email", "value": "a@b.co"},
                   consent=True)  # fmt: skip
    rec = j.rebuild_sessions(j.read_all([tmp_path]))["s1"]
    assert rec["outcome"] == "open"
    assert rec["stamp"] == "20261211_143000"
    assert rec["terms_accepted"] is True
    assert rec["answers"] == {"fair_price_krw": 20000, "fair_price_plus": True}
    assert rec["contact"]["value"] == "a@b.co"


def test_session_closed_record_wins(tmp_path, clock):
    journal = j.Journal(tmp_path, clock=clock)
    journal.append("s1", "session_opened")
    journal.append("s1", "screen", screen="terms")
    journal.append("s1", "session_closed", outcome="completed",
                   record={"answers": {"liked": True}})  # fmt: skip
    rec = j.rebuild_sessions(j.read_all([tmp_path]))["s1"]
    assert rec["outcome"] == "completed"
    assert rec["answers"] == {"liked": True}
    assert rec["screens"][0]["screen"] == "terms"


# Consent files -----------------------------------------------------------------


def test_stamp_of():
    assert consent.stamp_of("20261211_143005_fpv_GX010123_watermarked.mp4") == (
        "20261211_143005"
    )
    assert consent.stamp_of("holiday.mp4") is None


def test_upload_allowed_follows_the_consent_file(tmp_path):
    video = tmp_path / "20261211_143005_fpv_GX010123_watermarked.mp4"
    assert consent.upload_allowed(video)  # no file: recorded before the feature
    consent.write_consent(tmp_path, "20261211_143005", consent.PENDING)
    assert not consent.upload_allowed(video)
    consent.write_consent(tmp_path, "20261211_143005", consent.DECLINED)
    assert not consent.upload_allowed(video)
    consent.write_consent(tmp_path, "20261211_143005", consent.ACCEPTED, sns=True)
    assert consent.upload_allowed(video)
    data = consent.read_consent(consent.consent_path(tmp_path, "20261211_143005"))
    assert data["sns"] is True
    assert not list(tmp_path.glob("*.tmp"))


def test_unreadable_consent_blocks_the_upload(tmp_path):
    consent.consent_path(tmp_path, "20261211_143005").write_text("{bro", "utf-8")
    assert not consent.upload_allowed(tmp_path / "20261211_143005_fpv_x.mp4")


def test_unknown_status_is_refused(tmp_path):
    with pytest.raises(ValueError):
        consent.write_consent(tmp_path, "20261211_143005", "maybe")
