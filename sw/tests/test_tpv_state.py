"""Tests for the TPV camera state machine (sw/camera/tpv_state.py)."""

import pytest

from sw.camera.tpv_state import (
    Act,
    Action,
    Cmd,
    Ev,
    Event,
    Tpv,
    TpvState,
    can_cancel_preroll,
    can_preroll,
    can_reconnect,
    can_reset,
    fpv_suffix,
    initial,
    status_text,
    transition,
)

S = TpvState


def run(t, *events):
    """Feed events in order; return the final Tpv and every action."""
    actions = []
    for e in events:
        if isinstance(e, Ev):
            e = Event(e)
        t, acts = transition(t, e)
        actions.extend(a.kind for a in acts)
    return t, actions


def idle():
    t, _ = run(initial(True)[0], Event(Ev.DONE, Cmd.CONNECT))
    return t


def done(cmd):
    return Event(Ev.DONE, cmd)


def failed(cmd, reason="boom"):
    return Event(Ev.FAILED, (cmd, reason))


def deadline(cmd):
    return Event(Ev.DEADLINE, cmd)


# -- startup and connection ---------------------------------------------------


def test_unconfigured_tpv_is_disabled_and_ignores_everything():
    t, actions = initial(False)
    assert t.state is S.DISABLED and actions == []
    t2, acts = run(t, Ev.PREROLL_PRESSED, Ev.FPV_START_REQUESTED, Ev.FPV_STOPPED)
    assert t2 == t and acts == []
    assert status_text(t) == "" and fpv_suffix(t) == ""


def test_configured_tpv_connects_at_startup():
    t, actions = initial(True)
    assert t.state is S.CONNECTING and actions == [Action(Act.CONNECT)]
    t, _ = run(t, done(Cmd.CONNECT))
    assert t.state is S.IDLE and t.in_flight is None
    assert status_text(t, "TPV HERO13") == "TPV HERO13 ready"


def test_failed_connect_offers_reconnect():
    t, _ = run(initial(True)[0], failed(Cmd.CONNECT, "no camera at 172.21.123.51"))
    assert t.state is S.FAILED and can_reconnect(t)
    assert "no camera" in status_text(t)
    t, actions = run(t, Ev.RECONNECT_PRESSED)
    assert t.state is S.CONNECTING and actions == [Act.CONNECT]


def test_connect_deadline_is_unknown_and_offers_reset_not_reconnect():
    t, _ = run(initial(True)[0], deadline(Cmd.CONNECT))
    assert t.state is S.UNKNOWN and t.in_flight is Cmd.CONNECT
    assert not can_reconnect(t) and can_reset(t)
    t, actions = run(t, Ev.RESET_PRESSED)
    assert actions == [Act.ABANDON, Act.CONNECT] and t.state is S.CONNECTING


def test_late_connect_after_deadline_still_lands():
    t, _ = run(initial(True)[0], deadline(Cmd.CONNECT), done(Cmd.CONNECT))
    assert t.state is S.IDLE


def test_stale_result_from_an_abandoned_worker_is_ignored():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, deadline(Cmd.START), Ev.CANCEL_PRESSED)
    # Stop is queued behind the stuck start; its own deadline settles the take.
    t, actions = run(t, deadline(Cmd.STOP))
    assert Act.TAKE_DISCARDED in actions and not t.in_take
    t, _ = run(t, Ev.RESET_PRESSED)
    assert t.in_flight is Cmd.CONNECT
    t2, acts = run(t, done(Cmd.START))  # the old worker finally answers
    assert t2 == t and acts == []


# -- pre-roll -----------------------------------------------------------------


def test_preroll_starts_tpv_only_and_shows_recording_after_confirmation():
    t, actions = run(idle(), Ev.PREROLL_PRESSED)
    assert actions == [Act.START, Act.SCHEDULE_PREROLL_TIMEOUT]
    assert t.state is S.STARTING and status_text(t) == "TPV starting…"
    assert can_cancel_preroll(t) and not can_preroll(t)
    t, _ = run(t, done(Cmd.START))
    assert t.state is S.RECORDING and status_text(t) == "● TPV pre-roll"


def test_start_is_sent_with_the_preroll_flag():
    _, acts = transition(idle(), Event(Ev.PREROLL_PRESSED))
    assert acts[0] == Action(Act.START, True)
    t, _ = run(idle())
    _, acts = transition(t, Event(Ev.FPV_START_REQUESTED))
    assert acts == [Action(Act.START, False)]


def test_cancel_preroll_stops_and_discards_only_after_the_camera_answers():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, done(Cmd.START))
    t, actions = run(t, Ev.CANCEL_PRESSED)
    assert actions == [Act.CANCEL_PREROLL_TIMEOUT, Act.STOP]
    assert t.state is S.STOPPING and t.in_take  # not reported cancelled yet
    t, actions = run(t, done(Cmd.STOP))
    assert actions == [Act.TAKE_DISCARDED] and t.state is S.IDLE and not t.in_take


def test_cancel_while_start_pending_queues_stop_behind_start():
    t, actions = run(idle(), Ev.PREROLL_PRESSED, Ev.CANCEL_PRESSED)
    assert actions[-1] is Act.STOP and t.stop_queued and t.state is S.STARTING
    assert status_text(t) == "TPV stopping…"
    t, _ = run(t, done(Cmd.START))
    assert t.state is S.STOPPING and t.in_flight is Cmd.STOP
    t, actions = run(t, done(Cmd.STOP))
    assert actions == [Act.TAKE_DISCARDED]


def test_preroll_timeout_cancels_like_the_button():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, done(Cmd.START))
    t, actions = run(t, Ev.PREROLL_TIMEOUT, done(Cmd.STOP))
    assert actions == [Act.STOP, Act.TAKE_DISCARDED]


def test_failed_preroll_start_is_discarded():
    t, actions = run(idle(), Ev.PREROLL_PRESSED, failed(Cmd.START, "SD card full"))
    assert actions[-1] is Act.TAKE_DISCARDED
    assert t.state is S.IDLE and "SD card full" in status_text(t)


def test_cannot_cancel_once_fpv_joined():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, done(Cmd.START), Ev.FPV_START_REQUESTED)
    assert not can_cancel_preroll(t)
    t2, acts = run(t, Ev.CANCEL_PRESSED)
    assert t2 == t and acts == []


# -- a take with pre-roll -----------------------------------------------------


def test_preroll_then_fpv_take_settles_after_both_stop():
    t, actions = run(
        idle(),
        Ev.PREROLL_PRESSED,
        done(Cmd.START),
        Ev.FPV_START_REQUESTED,
        Ev.FPV_STARTED,
    )
    assert Act.CANCEL_PREROLL_TIMEOUT in actions
    assert status_text(t) == "● TPV recording" and fpv_suffix(t) == " · TPV recording"
    t, actions = run(t, Ev.FPV_STOPPED)
    assert actions == [Act.STOP] and t.state is S.STOPPING
    t, actions = run(t, done(Cmd.STOP))
    assert actions == [Act.TAKE_SETTLED] and not t.in_take and t.state is S.IDLE


def test_failed_fpv_start_keeps_the_preroll_running():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, done(Cmd.START), Ev.FPV_START_REQUESTED)
    t, actions = run(t, Ev.FPV_START_FAILED)
    assert actions == [] and t.state is S.RECORDING and can_cancel_preroll(t)


# -- a take without pre-roll ----------------------------------------------------


def test_fpv_start_starts_tpv_without_waiting():
    t, actions = run(idle(), Ev.FPV_START_REQUESTED)
    assert actions == [Act.START] and t.state is S.STARTING and not t.preroll
    assert fpv_suffix(t) == " · TPV starting…"


def test_stop_while_tpv_start_pending_queues_stop_behind_start():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, Ev.FPV_STARTED)
    t, actions = run(t, Ev.FPV_STOPPED)
    assert actions == [Act.STOP] and t.stop_queued
    t, actions = run(t, done(Cmd.START), done(Cmd.STOP))
    assert actions == [Act.TAKE_SETTLED]


def test_failed_fpv_start_stops_and_discards_the_tpv_recording():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, done(Cmd.START))
    t, actions = run(t, Ev.FPV_START_FAILED, done(Cmd.STOP))
    assert actions == [Act.STOP, Act.TAKE_DISCARDED]


def test_tpv_start_failure_never_touches_the_fpv_take():
    t, actions = run(idle(), Ev.FPV_START_REQUESTED, failed(Cmd.START, "busy"))
    assert actions == [Act.START, Act.TAKE_SETTLED]
    assert fpv_suffix(t) == " · TPV NOT recording"
    t, actions = run(t, Ev.FPV_STARTED, Ev.FPV_STOPPED)
    assert actions == []  # nothing left to stop


def test_tpv_not_ready_means_fpv_only_take():
    t, _ = run(initial(True)[0])  # still connecting
    t, actions = run(t, Ev.FPV_START_REQUESTED, Ev.FPV_STOPPED)
    assert actions == [] and not t.in_take


# -- deadlines, late results, lost connection -------------------------------------


def test_start_deadline_is_unknown_and_the_late_answer_is_applied():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, deadline(Cmd.START))
    assert t.state is S.UNKNOWN and fpv_suffix(t) == " · TPV state unknown"
    t, _ = run(t, done(Cmd.START))
    assert t.state is S.RECORDING


def test_late_start_after_fpv_stopped_is_stopped_at_once():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, deadline(Cmd.START), Ev.FPV_STOPPED)
    assert t.stop_queued
    t, actions = run(t, done(Cmd.START), done(Cmd.STOP))
    assert actions == [Act.TAKE_SETTLED]


def test_stop_deadline_settles_the_take_and_the_late_stop_still_lands():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, done(Cmd.START), Ev.FPV_STOPPED)
    t, actions = run(t, deadline(Cmd.STOP))
    assert actions == [Act.TAKE_SETTLED] and t.state is S.UNKNOWN and not t.in_take
    assert not can_reconnect(t) and can_reset(t)
    t, actions = run(t, done(Cmd.STOP))
    assert t.state is S.IDLE and actions == []


def test_failed_stop_leaves_state_unknown():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, done(Cmd.START), Ev.FPV_STOPPED)
    t, actions = run(t, failed(Cmd.STOP, "timeout"))
    assert t.state is S.UNKNOWN and actions == [Act.TAKE_SETTLED]


def test_connection_lost_during_take_settles_it_as_failed():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, done(Cmd.START))
    t, actions = run(t, Event(Ev.CONNECTION_LOST, "USB unplugged"))
    assert actions == [Act.TAKE_SETTLED] and t.state is S.FAILED
    assert "USB unplugged" in status_text(t)


def test_duplicate_deadline_is_ignored():
    t, _ = run(idle(), Ev.FPV_START_REQUESTED, deadline(Cmd.START))
    t2, acts = run(t, deadline(Cmd.START))
    assert t2 == t and acts == []


# -- reconnect / reset rules --------------------------------------------------------


def test_reconnect_and_reset_are_refused_while_fpv_records():
    t, _ = run(initial(True)[0], failed(Cmd.CONNECT), Ev.FPV_START_REQUESTED)
    assert not can_reconnect(t) and not can_reset(t)
    t2, acts = run(t, Ev.RECONNECT_PRESSED, Ev.RESET_PRESSED)
    assert t2 == t and acts == []
    t, _ = run(t, Ev.FPV_STOPPED)
    assert can_reconnect(t)


def test_reconnected_camera_joins_the_next_take_only():
    t, _ = run(initial(True)[0], failed(Cmd.CONNECT), Ev.FPV_START_REQUESTED)
    t, _ = run(t, Ev.FPV_STOPPED, Ev.RECONNECT_PRESSED, done(Cmd.CONNECT))
    assert t.state is S.IDLE and not t.in_take
    t, actions = run(t, Ev.FPV_START_REQUESTED)
    assert actions == [Act.START]


def test_reconnect_refused_during_preroll():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, Event(Ev.CONNECTION_LOST, "x"))
    # Lost connection settles (discards) the pre-roll; reconnect is then allowed.
    assert can_reconnect(t)


# -- preview and download -------------------------------------------------------


def test_preview_toggle_only_when_idle_and_one_at_a_time():
    t, actions = run(idle(), Event(Ev.PREVIEW_REQUESTED, False))
    assert actions == [Act.SET_PREVIEW] and t.in_flight is Cmd.PREVIEW
    assert not can_preroll(t)
    t2, acts = run(t, Event(Ev.PREVIEW_REQUESTED, True))
    assert t2 == t and acts == []
    t, _ = run(t, done(Cmd.PREVIEW))
    assert can_preroll(t)


def test_preview_refused_while_recording():
    t, _ = run(idle(), Ev.PREROLL_PRESSED, done(Cmd.START))
    t2, acts = run(t, Event(Ev.PREVIEW_REQUESTED, True))
    assert t2 == t and acts == []


def test_download_runs_after_the_take_settled():
    t, _ = run(
        idle(), Ev.FPV_START_REQUESTED, done(Cmd.START), Ev.FPV_STOPPED, done(Cmd.STOP)
    )
    t, actions = run(t, Ev.DOWNLOAD_REQUESTED)
    assert actions == [Act.DOWNLOAD] and t.state is S.DOWNLOADING
    assert not can_preroll(t)
    t, _ = run(t, failed(Cmd.DOWNLOAD, "reset"))
    assert t.state is S.IDLE and can_preroll(t)


@pytest.mark.parametrize("state", [S.STARTING, S.RECORDING, S.UNKNOWN, S.FAILED])
def test_download_refused_unless_idle(state):
    t = Tpv(state)
    t2, acts = transition(t, Event(Ev.DOWNLOAD_REQUESTED))
    assert t2 == t and acts == []
