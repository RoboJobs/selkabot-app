"""The video preview before the terms: PROCESSING -> PREVIEW -> TERMS."""

from sw.kiosk.state import (
    DECLINED,
    Act,
    Ev,
    Event,
    Screen,
    initial,
    timeout_s,
    transition,
)

STAMP = "20261211_143005"
PATH = "/v/f/20261211_143005_watermarked.mp4"
ALL_REQUIRED = {"recording": True, "overseas_transfer": True, "age_14": True}


def run(k, *events):
    actions = []
    for e in events:
        if not isinstance(e, Event):
            e = Event(*e) if isinstance(e, tuple) else Event(e)
        k, acts = transition(k, e)
        actions.extend(acts)
    return k, actions


def kinds(actions, kind):
    return [a.arg for a in actions if a.kind is kind]


def logs(actions, ev):
    return [a.arg for a in actions if a.kind is Act.LOG and a.arg[1] == ev]


def started():
    return (
        Ev.RECORDING_STARTED,
        {"id": "s1", "stamp": STAMP, "motion": "m", "clip_dir": "/v/f"},
    )


def rendered(stamp=STAMP):
    return (Ev.VIDEO_RENDERED, {"stamp": stamp, "path": PATH})


def at_processing():
    k, _ = run(initial(preview=True), started(), Ev.RECORDING_STOPPED)
    assert k.screen is Screen.PROCESSING
    return k


def at_preview():
    k, acts = run(at_processing(), rendered())
    assert k.screen is Screen.PREVIEW and k.playing
    return k, acts


def test_without_preview_the_terms_follow_the_recording():
    k, _ = run(initial(), started(), Ev.RECORDING_STOPPED)
    assert k.screen is Screen.TERMS


def test_render_done_plays_the_video_then_continue_goes_to_the_terms():
    k, acts = at_preview()
    assert kinds(acts, Act.PLAY) == [PATH]
    assert k.session.rendered == PATH
    assert logs(acts, "video_rendered") and logs(acts, "preview_played")
    k, acts = run(k, Ev.PLAYER_EXITED)
    assert k.screen is Screen.PREVIEW and not k.playing
    assert not kinds(acts, Act.STOP_PLAYER)
    k, acts = run(k, Ev.PREVIEW_DONE)
    assert k.screen is Screen.TERMS
    assert not kinds(acts, Act.STOP_PLAYER)  # nothing is playing


def test_the_operator_replays_and_stops_the_video():
    k, _ = at_preview()
    k, acts = run(k, Ev.PLAY)  # while playing: restart from the beginning
    assert [a.kind for a in acts if a.kind in (Act.PLAY, Act.STOP_PLAYER)] == [
        Act.STOP_PLAYER,
        Act.PLAY,
    ]
    k, acts = run(k, Ev.STOP_PLAYER)
    assert kinds(acts, Act.STOP_PLAYER) == [None] and not k.playing
    k, acts = run(k, Ev.STOP_PLAYER)  # already stopped: nothing to do
    assert not kinds(acts, Act.STOP_PLAYER)
    k, acts = run(k, Ev.PLAY)
    assert kinds(acts, Act.PLAY) == [PATH] and k.playing
    assert len(logs(acts, "preview_played")) == 1


def test_continue_while_the_video_plays_stops_it():
    k, _ = at_preview()
    k, acts = run(k, Ev.PREVIEW_DONE)
    assert k.screen is Screen.TERMS and not k.playing
    assert kinds(acts, Act.STOP_PLAYER) == [None]


def test_a_render_that_ends_after_the_terms_is_only_recorded():
    k, _ = run(at_processing(), Ev.TIMEOUT)
    assert k.screen is Screen.TERMS
    k, acts = run(k, rendered())
    assert k.screen is Screen.TERMS and not kinds(acts, Act.PLAY)
    assert k.session.rendered == PATH


def test_a_render_for_another_take_is_ignored():
    k, acts = run(at_processing(), rendered("20261211_000000"))
    assert k.screen is Screen.PROCESSING and not acts


def test_a_failed_render_goes_straight_to_the_terms():
    k, _ = run(at_processing(), (Ev.NO_VIDEO, {"stamp": STAMP, "reason": "x"}))
    assert k.screen is Screen.TERMS and k.session.no_video == "x"


def test_walking_away_from_the_preview_is_abandoned_and_not_uploaded():
    k, _ = at_preview()
    k, acts = run(k, Ev.TIMEOUT)  # while the video plays: never cut off
    assert k.screen is Screen.PREVIEW and not acts
    k, _ = run(k, Ev.PLAYER_EXITED)
    k, acts = run(k, Ev.TIMEOUT)
    assert k.screen is Screen.WELCOME and k.session is None
    assert logs(acts, "session_closed")[0][2]["outcome"] == "abandoned:preview"
    assert kinds(acts, Act.WRITE_CONSENT)[0][2] == DECLINED


def test_leaving_the_preview_any_other_way_stops_the_video():
    for event in (
        started(),
        Ev.RESET,
        Ev.WINDOW_CLOSED,
        Ev.CLOSE,
        (Ev.NEW_CUSTOMER, "s9"),
    ):
        k, _ = at_preview()
        k, acts = run(k, event)
        assert k.screen is not Screen.PREVIEW, event
        assert kinds(acts, Act.STOP_PLAYER) == [None], event
        assert not k.playing, event


def test_a_failed_player_is_logged():
    k, _ = at_preview()
    k, acts = run(k, (Ev.PLAYER_EXITED, "vlc not found"))
    assert not k.playing
    assert logs(acts, "player_failed")[0][2] == {"error": "vlc not found"}


def test_the_rest_of_the_session_is_unchanged():
    k, _ = at_preview()
    k, acts = run(k, Ev.PREVIEW_DONE, (Ev.TERMS_ACCEPT, ALL_REQUIRED))
    assert k.screen is Screen.SURVEY
    assert kinds(acts, Act.RELEASE_UPLOAD) == [STAMP]


def test_preview_timeouts():
    assert timeout_s(Screen.PROCESSING, 60, 90) == 600
    assert timeout_s(Screen.PREVIEW, 60, 90) == 60
    assert timeout_s(Screen.PREVIEW, 60, 90, playing=True) is None
