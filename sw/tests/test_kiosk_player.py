import subprocess

import pytest

from sw.kiosk.player import VideoPlayer, player_env, vlc_command


class FakeProc:
    def __init__(self, cmd, **_kw):
        self.cmd = cmd
        self.code = None
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = -15

    def wait(self, timeout=None):
        return self.code


class Clock:
    def __init__(self):
        self.pending = []

    def schedule(self, _ms, fn):
        self.pending.append(fn)

    def tick(self):
        pending, self.pending = self.pending, []
        for fn in pending:
            fn()


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "20261211_143005_watermarked.mp4"
    path.write_bytes(b"x")
    return path


def make(clock, exits, procs):
    def popen(cmd, **kw):
        procs.append(FakeProc(cmd, **kw))
        return procs[-1]

    return VideoPlayer(clock.schedule, exits.append, popen=popen)


def test_vlc_plays_full_screen_and_exits_at_the_end():
    cmd = vlc_command("/v/a.mp4", screen=1, extra=["--no-audio"])
    assert cmd[0] == "vlc" and cmd[-1] == "/v/a.mp4"
    for flag in ("--fullscreen", "--play-and-exit", "--no-one-instance"):
        assert flag in cmd
    assert "--qt-fullscreen-screennumber=1" in cmd and "--no-audio" in cmd
    assert not any("screennumber" in a for a in vlc_command("/v/a.mp4"))


def test_a_natural_exit_is_reported_once(video):
    clock, exits, procs = Clock(), [], []
    player = make(clock, exits, procs)
    player.play(video)
    assert player.playing
    clock.tick()
    assert not exits and clock.pending  # still playing: looks again later
    procs[0].code = 0
    clock.tick()
    assert exits == [None] and not player.playing and not clock.pending


def test_stop_and_replay_report_nothing_for_the_old_player(video):
    clock, exits, procs = Clock(), [], []
    player = make(clock, exits, procs)
    player.play(video)
    player.play(video)  # replay: the first VLC is closed first
    assert procs[0].terminated and not procs[1].terminated
    clock.tick()
    assert not exits and player.playing
    player.stop()
    assert procs[1].terminated and not player.playing
    clock.tick()
    assert not exits


def test_a_missing_file_is_an_error(tmp_path):
    clock, exits, procs = Clock(), [], []
    with pytest.raises(OSError):
        make(clock, exits, procs).play(tmp_path / "gone.mp4")
    assert not procs


def test_a_stuck_vlc_is_killed(video):
    class Stuck(FakeProc):
        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            if timeout is not None and self.code is None:
                raise subprocess.TimeoutExpired("vlc", timeout)
            return self.code

        def kill(self):
            self.code = -9

    player = VideoPlayer(Clock().schedule, lambda _error: None, popen=Stuck)
    player.play(video)
    proc = player._proc
    player.stop()
    assert proc.code == -9


def test_a_vlc_that_crashes_is_reported_as_an_error(video):
    clock, exits, procs = Clock(), [], []
    player = make(clock, exits, procs)
    player.play(video)
    procs[0].code = 134  # SIGABRT: e.g. Qt could not start
    clock.tick()
    assert exits == ["VLC exited with code 134"]


def test_vlc_does_not_get_opencvs_qt():
    """opencv-python points Qt at its own bundled copy on import; VLC's Qt then
    aborts before showing anything."""
    cv2 = "/app/.venv/lib/python3.12/site-packages/cv2"
    env = player_env({
        "QT_QPA_PLATFORM_PLUGIN_PATH": f"{cv2}/qt/plugins",
        "QT_QPA_FONTDIR": f"{cv2}/qt/fonts",
        "LD_LIBRARY_PATH": f"{cv2}/../../lib64:/opt/lib",
        "DISPLAY": ":0",
    })  # fmt: skip
    assert env == {"LD_LIBRARY_PATH": "/opt/lib", "DISPLAY": ":0"}
    env = player_env({"LD_LIBRARY_PATH": f"{cv2}/../../lib64:", "QT_QPA_FONTDIR": "/f"})
    assert env == {"QT_QPA_FONTDIR": "/f"}  # not opencv's: kept


def test_the_app_starts_vlc_without_opencvs_qt(video, monkeypatch):
    import cv2  # noqa: F401  (sets the variables, as in the app)

    seen = {}

    def popen(cmd, env=None, **_kw):
        seen.update(env)
        return FakeProc(cmd)

    VideoPlayer(Clock().schedule, lambda _e: None, popen=popen).play(video)
    assert not any("cv2" in v for v in seen.values())
