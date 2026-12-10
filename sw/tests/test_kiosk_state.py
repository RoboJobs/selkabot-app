import pytest

from sw.kiosk import questions as q
from sw.kiosk import strings
from sw.kiosk.state import (
    ACCEPTED,
    DECLINED,
    Act,
    Ev,
    Event,
    Kiosk,
    Screen,
    initial,
    timeout_s,
    transition,
)

STAMP = "20261211_143005"
ALL_REQUIRED = {"recording": True, "overseas_transfer": True, "age_14": True}
N_CHOICES = len(q.CHOICE_QUESTIONS)


def run(k, *events):
    actions = []
    for e in events:
        if not isinstance(e, Event):
            e = Event(*e) if isinstance(e, tuple) else Event(e)
        k, acts = transition(k, e)
        actions.extend(acts)
    return k, actions


def logs(actions, ev=None):
    found = [a.arg for a in actions if a.kind is Act.LOG]
    return [f for f in found if ev is None or f[1] == ev]


def consent_writes(actions):
    return [a.arg for a in actions if a.kind is Act.WRITE_CONSENT]


def started(clip_dir="/v/f"):
    return (
        Ev.RECORDING_STARTED,
        {"id": "s1", "stamp": STAMP, "motion": "m", "clip_dir": clip_dir},
    )


def video(stamp=STAMP):
    return (Ev.VIDEO_READY, {"stamp": stamp, "url": "https://u", "qr": "/q.png",
                             "key": "f/x.mp4"})  # fmt: skip


def at_terms():
    k, _ = run(initial(), started(), Ev.RECORDING_STOPPED)
    assert k.screen is Screen.TERMS
    return k


def answer_all(k, value=True):
    for _ in range(N_CHOICES):
        k, _ = run(k, (Ev.ANSWER, (value, {})))
    return k


# Strings ----------------------------------------------------------------------


def test_every_text_has_korean_and_english():
    for key, entry in strings.TEXTS.items():
        assert entry.get(strings.KO) and entry.get(strings.EN), key
    for item in strings.TERMS:
        for lang in strings.LANGUAGES:
            assert item.title[lang] and item.details[lang], item.title
    for question in q.QUESTIONS:
        for lang in strings.LANGUAGES:
            assert question.title[lang]
            for option in question.options:
                assert option.label[lang]


def test_terms_name_the_company_and_contacts():
    ko = " ".join(" ".join(i.details["ko"]) for i in strings.TERMS)
    en = " ".join(" ".join(i.details["en"]) for i in strings.TERMS)
    for joined in (ko, en):
        assert "hello@selkabot.com" in joined
        assert "@selkabot" in joined
        assert "7" in joined
    assert "주식회사 로보잡" in ko
    assert "Robojob Co., Ltd." in en


def test_required_keys():
    assert set(strings.REQUIRED_KEYS) == set(ALL_REQUIRED)
    assert set(strings.CONSENT_KEYS) == set(ALL_REQUIRED) | {"sns", "contact"}


# Questions --------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind,value,ok",
    [
        ("email", "Hong.Gil@Example.co.kr", True),
        ("email", "nope", False),
        ("email", "a@b", False),
        ("instagram", "@selka_bot.1", True),
        ("instagram", "has space", False),
        ("instagram", "", False),
        ("phone", "0101234", False),
    ],
)
def test_contact_valid(kind, value, ok):
    assert q.contact_valid(kind, value) is ok


def test_keypad_amount():
    assert q.keypad_amount("7000") == 7000
    assert q.keypad_amount("") is None
    assert q.keypad_amount("0500") is None
    assert q.keypad_amount("12345678") is None


def test_price_has_no_free_only_option_and_keeps_20000_plus():
    price = q.QUESTIONS[0]
    labels = [o.label["ko"] for o in price.options]
    assert "무료일 때만" not in labels
    assert "20,000원 이상" in labels
    assert price.options[-1].keypad


# The happy path ---------------------------------------------------------------


def test_accept_survey_contact_qr_thanks():
    k, acts = run(initial(), started())
    assert k.screen is Screen.RECORDING
    assert logs(acts, "session_opened")[0][2]["stamp"] == STAMP
    k, acts = run(k, Ev.RECORDING_STOPPED, video())
    assert k.screen is Screen.TERMS
    k, acts = run(k, (Ev.TERMS_ACCEPT, {**ALL_REQUIRED, "sns": True, "contact": False}))
    assert k.screen is Screen.SURVEY
    assert consent_writes(acts)[0][2] == ACCEPTED
    assert [a.arg for a in acts if a.kind is Act.RELEASE_UPLOAD] == [STAMP]
    k, acts = run(k, (Ev.ANSWER, (20000, {"fair_price_plus": True})))
    assert k.question == 1
    k = answer_all(dataclass_question(k, 1), value=False)
    assert k.screen is Screen.CONTACT
    # Contact consent was not given on the terms page: saving needs the box ticked.
    k2, acts = run(k, (Ev.CONTACT_SAVE, ("email", "a@b.co", False)))
    assert k2.screen is Screen.CONTACT and not acts
    k, acts = run(k, (Ev.CONTACT_SAVE, ("instagram", "@Me.Now", True)))
    assert k.screen is Screen.QR
    assert k.session.contact == {"kind": "instagram", "value": "me.now"}
    assert logs(acts, "qr_shown")
    k, acts = run(k, Ev.QR_DONE)
    assert k.screen is Screen.THANKS and k.session is None
    closed = logs(acts, "session_closed")[0][2]
    assert closed["outcome"] == "completed"
    rec = closed["record"]
    assert rec["answers"]["fair_price_krw"] == 20000
    assert rec["answers"]["fair_price_plus"] is True
    assert rec["consent"]["sns"] is True
    assert rec["clip_keys"] == ["f/x.mp4"]
    k, _ = run(k, Ev.TIMEOUT)
    assert k.screen is Screen.WELCOME


def dataclass_question(k, index):
    assert k.question == index
    return k


def test_survey_finished_before_the_video_waits_for_it():
    k = at_terms()
    k, _ = run(k, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    k = answer_all(k)
    k, _ = run(k, Ev.CONTACT_SKIP)
    assert k.screen is Screen.WAIT
    k, acts = run(k, video())
    assert k.screen is Screen.QR
    assert logs(acts, "qr_shown")


def test_download_failure_ends_on_the_no_video_screen():
    k = at_terms()
    k, _ = run(k, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    k = answer_all(k)
    k, _ = run(k, Ev.CONTACT_SKIP)
    k, _ = run(k, (Ev.NO_VIDEO, {"stamp": STAMP, "reason": "download failed"}))
    assert k.screen is Screen.NO_VIDEO
    k, acts = run(k, Ev.TIMEOUT)
    assert k.screen is Screen.THANKS
    assert logs(acts, "session_closed")[0][2]["record"]["no_video"] == (
        "download failed"
    )


def test_video_for_another_take_is_ignored():
    k = at_terms()
    k2, acts = run(k, video(stamp="20000101_000000"))
    assert k2 == k and not acts


def test_accept_needs_every_required_item():
    k = at_terms()
    k2, acts = run(k, (Ev.TERMS_ACCEPT, {**ALL_REQUIRED, "age_14": False}))
    assert k2 == k and not acts


# Decline and abandon ----------------------------------------------------------


def test_decline_keeps_the_video_local_and_still_offers_the_survey():
    k = at_terms()
    k, acts = run(k, video(), (Ev.TERMS_DECLINE, {"recording": False}))
    assert k.screen is Screen.DECLINED
    assert consent_writes(acts)[0][2] == DECLINED
    assert not [a for a in acts if a.kind is Act.RELEASE_UPLOAD]
    assert k.last_video is None  # "Show QR again" never shows a declined video
    k, _ = run(k, Ev.DECLINED_SURVEY)
    k = answer_all(k)
    k, acts = run(k, Ev.CONTACT_SKIP)
    assert k.screen is Screen.THANKS
    assert logs(acts, "session_closed")[0][2]["outcome"] == "declined"


def test_declined_back_returns_to_the_terms():
    k = at_terms()
    k, _ = run(k, (Ev.TERMS_DECLINE, {}), Ev.DECLINED_BACK)
    assert k.screen is Screen.TERMS
    k, acts = run(k, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    assert consent_writes(acts)[0][2] == ACCEPTED


def test_walking_away_from_the_terms_is_a_decline():
    k = at_terms()
    k, acts = run(k, Ev.TIMEOUT)
    assert k.screen is Screen.WELCOME and k.session is None
    assert consent_writes(acts)[0][2] == DECLINED
    assert logs(acts, "session_closed")[0][2]["outcome"] == "abandoned:terms"


def test_walking_away_mid_survey_keeps_answers_and_still_shows_the_qr():
    k = at_terms()
    k, _ = run(k, video(), (Ev.TERMS_ACCEPT, ALL_REQUIRED), (Ev.ANSWER, (1000, {})))
    k, acts = run(k, Ev.TIMEOUT)
    assert k.screen is Screen.QR
    k, acts = run(k, Ev.TIMEOUT)
    closed = logs(acts, "session_closed")[0][2]
    assert closed["outcome"] == "abandoned:survey"
    assert closed["record"]["answers"] == {"fair_price_krw": 1000}


def test_next_recording_closes_the_open_session():
    k = at_terms()
    k, acts = run(k, (Ev.RECORDING_STARTED, {"id": "s2", "stamp": "20261211_150000",
                                             "clip_dir": "/v/f"}))  # fmt: skip
    closed = logs(acts, "session_closed")[0]
    assert closed[0] == "s1" and closed[2]["outcome"] == "abandoned:next_recording"
    assert consent_writes(acts)[0][1] == STAMP
    assert k.session.id == "s2" and k.screen is Screen.RECORDING


def test_recording_failure_closes_the_session():
    k, _ = run(initial(), started())
    k, acts = run(k, (Ev.RECORDING_FAILED, "camera busy"))
    assert k.screen is Screen.WELCOME and k.session is None
    assert logs(acts, "session_closed")[0][2]["outcome"] == "no_recording"


def test_operator_reset_and_app_close():
    k = at_terms()
    k, acts = run(k, Ev.RESET)
    assert k.screen is Screen.WELCOME
    assert logs(acts, "session_closed")[0][2]["outcome"] == "abandoned:operator_reset"
    k = at_terms()
    k, acts = run(k, Ev.CLOSE)
    assert logs(acts, "session_closed")[0][2]["outcome"] == "abandoned:app_closed"


# Survey navigation ------------------------------------------------------------


def test_skip_back_and_contact_back():
    k = at_terms()
    k, _ = run(k, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    k, acts = run(k, Ev.SKIP)
    assert k.session.answers == {"fair_price_krw": None}
    assert logs(acts, "answer")[0][2]["skipped"] is True
    k, _ = run(k, Ev.BACK)
    assert k.question == 0
    k, _ = run(k, Ev.BACK)
    assert k.question == 0
    k = answer_all(k)
    k, _ = run(k, Ev.BACK)
    assert k.screen is Screen.SURVEY and k.question == N_CHOICES - 1


def test_contact_consent_from_the_terms_page_is_enough():
    k = at_terms()
    k, _ = run(k, (Ev.TERMS_ACCEPT, {**ALL_REQUIRED, "contact": True}))
    k = answer_all(k)
    k, acts = run(k, (Ev.CONTACT_SAVE, ("email", "a@b.co", False)))
    assert logs(acts, "contact")[0][2]["contact"]["value"] == "a@b.co"


def test_invalid_contact_is_not_saved():
    k = at_terms()
    k, _ = run(k, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    k = answer_all(k)
    k2, acts = run(k, (Ev.CONTACT_SAVE, ("email", "nope", True)))
    assert k2 == k and not acts


# Survey-only sessions, language, QR replay ------------------------------------


def test_new_customer_runs_a_survey_only_session():
    k, acts = run(initial(), (Ev.NEW_CUSTOMER, "s9"))
    assert k.screen is Screen.SURVEY and k.session.survey_only
    k = answer_all(k)
    k, acts = run(k, Ev.CONTACT_SKIP)
    assert k.screen is Screen.THANKS
    assert logs(acts, "session_closed")[0][2]["outcome"] == "survey_only"
    assert not consent_writes(acts)


def test_language_switch_is_logged_and_reset_per_session():
    k = at_terms()
    k, acts = run(k, (Ev.LANGUAGE, "en"))
    assert k.lang == "en" and logs(acts, "language")
    k, acts = run(k, (Ev.LANGUAGE, "en"))
    assert not acts
    k, acts = run(k, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    assert logs(acts, "terms_answered")[0][2]["language"] == "en"
    k, _ = run(k, started())
    assert k.lang == "ko"


def test_show_qr_again():
    k, _ = run(initial(), Ev.SHOW_QR)
    assert k.screen is Screen.WELCOME  # nothing to show yet
    k = at_terms()
    k, _ = run(k, video(), (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    k = answer_all(k)
    k, _ = run(k, Ev.CONTACT_SKIP, Ev.QR_DONE, Ev.TIMEOUT)
    assert k.screen is Screen.WELCOME
    k, _ = run(k, Ev.SHOW_QR)
    assert k.screen is Screen.QR and k.last_video.url == "https://u"
    k, _ = run(k, Ev.QR_DONE)
    assert k.screen is Screen.WELCOME
    # Never over a customer who is using the screen.
    k = at_terms()
    k = Kiosk(**{**k.__dict__, "last_video": k.last_video})
    k2, _ = run(k, Ev.SHOW_QR)
    assert k2.screen is Screen.TERMS


def test_every_screen_change_is_logged():
    k = at_terms()
    k, acts = run(k, (Ev.TERMS_DECLINE, {}))
    assert logs(acts, "screen")[0][2] == {"screen": "declined"}


def test_timeouts():
    assert timeout_s(Screen.TERMS, 60, 90) == 60
    assert timeout_s(Screen.QR, 60, 90) == 90
    assert timeout_s(Screen.RECORDING, 60, 90) is None
    assert timeout_s(Screen.WELCOME, 60, 90) is None


def test_closing_the_window_mid_survey_abandons_the_session():
    k = at_terms()
    k, acts = run(k, Ev.WINDOW_CLOSED)
    assert k.screen is Screen.WELCOME and k.session is None
    assert logs(acts, "session_closed")[0][2]["outcome"] == "abandoned:window_closed"
    assert consent_writes(acts)[0][2] == DECLINED


def test_closing_the_window_on_the_qr_completes_the_session():
    k = at_terms()
    k, _ = run(k, video(), (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    k = answer_all(k)
    k, _ = run(k, Ev.CONTACT_SKIP)
    assert k.screen is Screen.QR
    k, acts = run(k, Ev.WINDOW_CLOSED)
    assert k.screen is Screen.WELCOME and k.session is None
    assert logs(acts, "session_closed")[0][2]["outcome"] == "completed"
    k, acts = run(k, Ev.WINDOW_CLOSED)  # an operator replay closed: nothing to log
    assert k.screen is Screen.WELCOME and not logs(acts, "session_closed")
