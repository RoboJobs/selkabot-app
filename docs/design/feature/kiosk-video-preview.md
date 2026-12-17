# Design: show the customer their video before the terms

> Status: v2, 2026-12-12, decisions from the first review in §9.
> Implemented 2026-12-12, phases 1-3 (`sw/kiosk/player.py`, `state.py`,
> `window.py`, `controller.py`, `sw/livestream.py`). Turn it on with
> `"preview": true` in the `kiosk` block. Still to do by hand: a dry run on
> the touch screen.
> Builds on `kiosk-consent-and-survey.md`.
>
> Goal: when the recording stops, the customer screen shows a "your Selkabot
> video is being generated" animation. Once the video is rendered, it plays
> full screen in VLC. The customer (or operator) can pause, stop and replay
> it. Only after they have seen it does the screen move on to
> terms → questionnaire → QR.

---

## 1. How it works today

```
 customer screen:  RECORDING ─▶ TERMS ─▶ SURVEY ─▶ (WAIT) ─▶ QR ─▶ THANKS
 post-processor:              render ──────▶ held until consent ─▶ upload ─▶ VIDEO_READY
```

`Ev.RECORDING_STOPPED` goes straight to TERMS (`sw/kiosk/state.py`). The
survey fills the render time. After rendering, `PostProcessor._process` checks
the consent file. While the consent is still `pending`, it hands the clip to
`_on_upload_held`, and `RELEASE_UPLOAD` uploads it once the terms are accepted.

## 2. The new sequence

```
 customer screen:  RECORDING ─▶ PROCESSING ─▶ PREVIEW ─▶ TERMS ─▶ SURVEY ─▶ (WAIT) ─▶ QR ─▶ THANKS
                                   │  render done │   ▲ VLC plays the local file
                                   │              └── Continue (operator replays)
                                   └─ render failed ─▶ TERMS (no video, as today)
 post-processor:              render ─▶ VIDEO_RENDERED ─▶ held until consent ─▶ upload ─▶ VIDEO_READY
```

- **PROCESSING** (new): the window opens when the recording stops, with a
  rotating loading circle and "셀카봇 영상을 만들고 있어요…" / "Your Selkabot video is
  being generated…". It has no buttons. The language button stays.
- **PREVIEW** (new): when the render is done, VLC starts at once, full screen,
  on the local rendered file (`clip.watermarked`). It shows the same video the
  QR would link to, with fade-in, watermark and the two-camera cut. The
  operator controls playback (§3). When VLC exits, the customer is back on
  the PREVIEW screen, which has two big buttons:
  - **다시 보기 / Watch again**: plays the video again from the beginning.
  - **계속 / Continue**: goes to TERMS. From there on, everything is as today.
- If the render fails (`NO_VIDEO`) while on PROCESSING, the screen goes
  straight to TERMS. The session then runs as it does today when there is no
  video: survey, then the "no video" screen.

The upload still waits for consent, exactly as today. Showing the video
locally needs no consent, because nothing leaves the laptop. So the
consent-file gate, `sync_uploads` and the journal don't change.

## 3. Playing the video with VLC

Plain VLC as a separate process. There is no embedded player in the Tk
window.

```
vlc --fullscreen --play-and-exit --no-video-title-show \
    --qt-fullscreen-screennumber=<n> <path>/<stamp>_..._watermarked.mp4
```

- **Full screen**: `--fullscreen`. `--qt-fullscreen-screennumber` picks the
  monitor (the touch screen), set in the config (§6).
- **Pause / play / stop**: VLC's own controls. In full screen, a touch or
  mouse move shows the control bar (play/pause, stop, seek). Keyboard:
  `Space` pauses, `S` stops, `Esc` leaves full screen.
- **Replay**: the operator's **Play video** button starts it again from the
  beginning; **Stop video** closes it (§5). The operator controls playback.
  The customer can also replay it with Watch again.
- **When it ends**: `--play-and-exit` closes VLC at the end of the video, or
  when Stop is pressed. Then the PREVIEW screen with its buttons is visible
  again. No VLC window is left behind on the screen.
- The app starts VLC with `subprocess.Popen` and checks every 500 ms with
  `root.after` whether it has exited. It never waits on it, so the Tk thread
  never blocks. Only one VLC runs at a time: starting a new one, leaving
  PREVIEW, or Start/Reset/close first terminates the running one.
- If VLC fails to start (not installed, bad file), the error is logged, the
  operator sees it in red, and PREVIEW shows its buttons, so the customer can
  still continue.

## 4. State machine changes (`sw/kiosk/state.py`)

New screens `PROCESSING` and `PREVIEW`. New events and action:

| Event / action | Arg | Meaning |
|---|---|---|
| `Ev.VIDEO_RENDERED` | `{stamp, path}` | the local rendered file exists |
| `Ev.PLAY` | — | Watch again (customer) or Play video (operator) |
| `Ev.PLAYER_EXITED` | — | VLC closed (end, stop, or killed) |
| `Ev.PREVIEW_DONE` | — | Continue (customer) |
| `Act.PLAY` | path | start VLC on the file |
| `Act.STOP_PLAYER` | — | terminate VLC if it runs |

Transitions:

- `RECORDING_STOPPED`: RECORDING → PROCESSING (was → TERMS).
- `VIDEO_RENDERED` with matching stamp: stores the path in the session, logs
  `video_rendered`. On PROCESSING → PREVIEW + `Act.PLAY`.
- `NO_VIDEO` on PROCESSING → TERMS (and `no_video` is set as today).
- `PLAY` on PREVIEW → `Act.PLAY`, logs `preview_played` (counts replays).
- `PREVIEW_DONE` on PREVIEW → `Act.STOP_PLAYER`, TERMS.
- Leaving PREVIEW any other way (Start, New customer, Reset, window closed,
  app close) adds `Act.STOP_PLAYER`.
- `VIDEO_READY` (after upload) is unchanged.

Timeouts (`timeout_s`):

- **PROCESSING**: 600 s, like WAIT today (the render may wait up to 300 s
  for the TPV clip). On timeout → TERMS, so the customer is never stuck.
- **No timer** on PREVIEW, TERMS, DECLINED, SURVEY, WAIT or QR (since
  2026-12-12, see §9): they move at the customer's and operator's pace. The
  operator's **Reset screen** ends a session; one that never accepted the
  terms is then not uploaded. Only PROCESSING (600 s), NO_VIDEO (10 s) and
  THANKS (3 s) still time out. The `qr_timeout_s` and `idle_timeout_s`
  config keys are gone (old configs still load).

## 5. App changes (`sw/livestream.py`)

- `PostProcessor` gets an `on_rendered(clip)` callback, called on the Tk
  thread right after the render succeeds and before the consent check. The
  app turns it into `VIDEO_RENDERED {stamp, path=clip.watermarked}` for the
  take's first clip (the same clip whose QR the kiosk shows today).
- With `--no-upload` the video is still rendered, so the preview works too.
  The session then ends with the "no video" (no QR) screen, as today.
- A small `VideoPlayer` class (`sw/kiosk/player.py`) wraps the `Popen` and
  the polling, and calls `kiosk.event(PLAYER_EXITED)`.
- Operator row: **Play video** and **Stop video** next to Reset screen /
  Show QR again. The status line shows "playing" while VLC runs.

## 6. Config

```json
"kiosk": {
  "enabled": true,
  "preview": true,
  "vlc_screen": null,
  "vlc_args": []
}
```

- `preview: false` brings back today's flow (RECORDING → TERMS).
- The loading circle is drawn on a Tk `Canvas`: a ring with a bright arc
  that turns every 40 ms (`root.after`). There is no image file to ship.
- `vlc_screen`: the monitor number for full screen; `null` (default) lets VLC
  choose. VLC always plays full screen. `vlc_args`: extra flags, e.g.
  `["--no-audio"]` or `["--loop"]`.

## 7. Effect on time per customer

Today the render overlaps the survey. With this change, the customer waits
for the render on PROCESSING, watches the video, and only then does the
terms and survey. The survey then overlaps only the upload. Each customer
takes about **render time + video length** longer. At ~1000 customers over
3 days, measure the render time on the event laptop before deciding. The
journal will record `processing` and `preview` durations, so the report can
show the real cost.

## 8. Tests and phases (one commit each, tests green)

1. **State**: new screens, events and timeouts in `state.py`, with tests for
   every path: render ok / failed / timeout, replay, continue, abandon on
   PREVIEW, and Start/Reset while VLC plays (must emit `STOP_PLAYER`).
   Strings in ko/en.
2. **Player + processing screen**: `player.py` (tested with a fake `Popen`),
   the loading circle and the PREVIEW screen in `window.py`.
3. **App wiring**: `on_rendered`, the player in `livestream.py`, the operator
   buttons, the config keys. Then a dry run on the touch screen: one take
   watched twice and accepted, one where the operator presses Start mid-video.

## 9. Decisions

Review of 2026-12-12:
- Loading screen: a plain rotating circle, no GIF.
- Only the operator controls playback (Play video / Stop video, plus VLC's
  own controls). The customer screen has only **Continue** (Watch again was added the same day, see below).
- Walking away on PREVIEW counts as abandoned: no consent, no upload.
  (Replaced on the same day, below.)
- The video always plays full screen in VLC.

At the event, 2026-12-12: two customers who agreed out loud lost the terms
screen to the 60 s idle timer, and their takes were not uploaded (both were
uploaded by hand). So no screen a person works through has a timer any more:
video, terms, questionnaire, waiting for the upload and QR all wait for the
customer or the operator's Reset screen.

Also 2026-12-12: the customer can replay the video too, with **다시 보기 /
Watch again** on the PREVIEW screen (same as the operator's Play video).
