import csv
from datetime import datetime, timedelta, timezone

from sw.kiosk import journal as j
from sw.kiosk import report
from sw.kiosk import state as st

KST = timezone(timedelta(hours=9))
ALL_REQUIRED = {"recording": True, "overseas_transfer": True, "age_14": True}


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 11, 14, 0, 0, tzinfo=KST)

    def __call__(self):
        self.now += timedelta(seconds=5)
        return self.now


def play(journal, *events):
    k = st.initial()
    for e in events:
        k, acts = st.transition(
            k, st.Event(*e) if isinstance(e, tuple) else st.Event(e)
        )
        for a in acts:
            if a.kind is st.Act.LOG:
                session, ev, fields = a.arg
                journal.append(session, ev, **fields)
    return k


def answers(*values):
    return [(st.Ev.ANSWER, (v, extra)) for v, extra in values]


def test_report_from_journal(tmp_path):
    journal = j.Journal(tmp_path, clock=Clock())
    start = {"id": "s1", "stamp": "20261211_140000", "clip_dir": "/v"}
    play(
        journal,
        (st.Ev.RECORDING_STARTED, start),
        st.Ev.RECORDING_STOPPED,
        (st.Ev.LANGUAGE, "en"),
        (st.Ev.TERMS_ACCEPT, {**ALL_REQUIRED, "sns": True}),
        *answers(
            (20000, {"fair_price_plus": True}),
            (True, {}),
            ("20s", {}),
        ),  # fmt: skip
        (
            st.Ev.VIDEO_READY,
            {"stamp": "20261211_140000", "url": "u", "qr": "q", "key": "event/a.mp4"},
        ),  # fmt: skip
        st.Ev.QR_DONE,
    )
    start2 = {"id": "s2", "stamp": "20261211_141000", "clip_dir": "/v"}
    play(
        journal,
        (st.Ev.RECORDING_STARTED, start2),
        st.Ev.RECORDING_STOPPED,
        (st.Ev.TERMS_DECLINE, {}),
        st.Ev.DECLINED_SURVEY,
        *answers((7000, {"fair_price_other": True}), (False, {})),
    )  # killed mid-survey: never closed
    # A session from an earlier event, when the survey also asked these two
    # questions and for a contact: the report still shows them.
    journal.append("s3", "session_opened", stamp="20261211_142000")
    journal.append(
        "s3", "terms_answered", accepted=True,
        consent={**ALL_REQUIRED, "contact": True},
    )  # fmt: skip
    journal.append("s3", "answer", q="visit_robot_studio", value=False, extra={})
    journal.append("s3", "answer", q="business_interest", value=True, extra={})
    journal.append(
        "s3", "contact", contact={"kind": "email", "value": "shop@example.com"},
        consent=True,
    )  # fmt: skip
    journal.append("s3", "session_closed", outcome="completed", record={})
    sessions = report.load_sessions([tmp_path])
    assert [s["session"] for s in sessions] == ["s1", "s2", "s3"]
    survey_csv, contacts_csv = report.write_reports(sessions, tmp_path / "out")
    with survey_csv.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["outcome"] == "completed"
    assert rows[0]["language"] == "en"
    assert rows[0]["fair_price_krw"] == "20000"
    assert rows[0]["fair_price_plus"] == "yes"
    assert rows[0]["consent_sns"] == "yes"
    assert rows[0]["liked"] == "yes" and rows[0]["age_group"] == "20s"
    assert rows[0]["left_contact"] == "no"
    assert rows[0]["clip_key"] == "event/a.mp4"
    assert "shop@example.com" not in survey_csv.read_text("utf-8-sig")
    assert rows[1]["outcome"] == "open"
    assert rows[1]["terms_accepted"] == "no"
    assert rows[1]["fair_price_krw"] == "7000"
    assert rows[1]["liked"] == "no"
    assert rows[2]["visit_robot_studio"] == "no"
    assert rows[2]["business_interest"] == "yes"
    assert rows[2]["left_contact"] == "yes"
    assert rows[2]["consent_contact"] == "yes"  # a consent no longer asked
    assert rows[0]["consent_contact"] == ""
    with contacts_csv.open(encoding="utf-8-sig") as f:
        contacts = list(csv.DictReader(f))
    assert contacts == [
        {"session": "s3", "started": contacts[0]["started"], "kind": "email",
         "value": "shop@example.com", "business_interest": "yes"}
    ]  # fmt: skip
    text = report.summary(sessions)
    assert "Sessions: 3" in text
    assert "Accepted the terms: 2/3 (67%)" in text
    assert "Fair price: median" in text
    assert "Customers per day: 2026-12-11 3" in text
