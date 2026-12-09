# Hardware checks: double camera recording (Phase 7)

Phase 7 of `double-camera-recording.md`. Everything up to Phase 6 is tested
with fakes. These checks need the real HERO10 and HERO13, and can only be done
at the rig. Do them in order. Write each result in the table at the end. If a
check fails, keep `--verbose` logs of that run.

Before you start:
- Both cameras are charged and have an SD card with free space. USB-C cables
  go to the PC. Each camera is set to USB connection mode **GoPro Connect**.
- Find each camera's serial number under *Preferences → About → Camera Info*
  on the camera, or with the lookup below with one camera plugged in at a time:

  ```bash
  uv run python -c "import asyncio; from sw.camera.gopro_camera import discover_serials; print(asyncio.run(discover_serials(4.0)))"
  ```

- Put the HERO13's serial (the last 3 digits are enough) in
  `sw/livestream_config.json` → `tpv_camera.serial`.

## 0. HERO13 mode table (required before trusting `tpv_camera.video_mode`)

```bash
uv run python -m sw.camera_probe --model hero13 --serial <HERO13 serial>
```

- Expected: every row is accepted. For each row it rejects, remove that row from
  `sw/camera/hero13_table.py`. When the table is fully accepted, remove the
  "NOT YET VERIFIED" note.
- Check that `tpv_camera.video_mode` (4K 60 Wide by default) is accepted.

## a. FPV only, with no TPV camera

```bash
uv run python -m sw.livestream --no-tpv --verbose
```

- The window looks and works as before the feature: one preview, no Pre-roll
  button, no TPV row.
- Record one take with a motion. Files: `<stamp>_fpv_<GX>_original.mp4`,
  `…_watermarked.mp4`, `…_qr.png` and `<stamp>_take.json` (status
  `complete`, no `tpv` key). The upload and QR code work as before.

## b. Both cameras: pre-roll, then Start with a motion

```bash
uv run python -m sw.livestream --verbose
```

1. Both previews appear, captioned FPV and TPV. The TPV row reads
   `TPV HERO13 …<serial> ready`.
2. Resize the window, tall then wide: the previews switch between stacked and
   side by side.
3. Press **Pre-roll start**. The TPV row shows `● TPV HERO13 … pre-roll 00:0x`,
   and the HERO13 is recording.
4. Clap once in view of **both** cameras. This marks the moment for the sync
   check.
5. A few seconds later, press **Start recording** (with a motion). The FPV
   camera and the robot run as usual. Clap again.
6. When it stops, check that the FPV file is downloaded, watermarked and given
   a QR code first. The TPV file `<stamp>_tpv_<GX>_original.mp4` is downloaded
   after it.
7. Check `<stamp>_take.json`:
   - `status: complete`;
   - `cameras.tpv.preroll: true`, with `outcome: recorded` and `complete: true`;
   - `sync.tpv_offset_s` ≈ how many seconds the TPV clip starts before the FPV
     clip;
   - `sync.tpv_trim_s` = `tpv_offset_s - preroll_keep_s`.
8. **Sync check:** find the second clap in both clips (in Shotcut or with
   `ffprobe` + audio). Then: (TPV clap time) − (FPV clap time) should be about
   `tpv_offset_s`. Write the difference down. A difference under ~0.1 s is good.
   A larger one tells the follow-up PR how much the audio sync must correct.
9. Check that the TPV file was **not** uploaded (only `_watermarked.mp4` files
   are uploaded).

## c. TPV camera unplugged during a take

1. Start a take with both cameras.
2. Unplug the HERO13's cable while recording.
3. Expected: the FPV recording, motion, download, watermark and QR code finish
   normally. The TPV row ends up in `not available` or `state unknown`. The
   manifest has the FPV part complete, and `cameras.tpv.outcome` is `failed` or
   `unknown`, with a `stop_error`.
4. Plug the HERO13 back in, then press **Reconnect TPV** (or **Reset TPV**). It
   works only between takes. The next take uses both cameras again.

## d. Stop while the TPV start is still pending

Hard to hit by hand. Shorten the start deadline to make it likely: set
`tpv_camera.deadlines_s.start` to `0.5` and start a take while the HERO13 is
busy (for example, right after a mode change). Expected: Stop never waits for
the TPV camera. The FPV take finishes, and the TPV status settles
(`ready` or `state unknown`). Put the deadline back to `5` afterwards.

## e. HERO13 preview during recording

Set `tpv_camera.pause_preview_while_recording` to `false` and record a take.
- If the TPV preview keeps running during the recording and comes back after
  it, the HERO13 doesn't have the HERO10's preview bug. Keep `false` if you want
  to watch the robot while recording.
- If the preview dies and only a camera power cycle brings it back, set it
  back to `true`.

## f. Swapped roles

```bash
uv run python -m sw.livestream --fpv-model hero13 --fpv-serial <HERO13> --tpv-model hero10 --tpv-serial <HERO10>
```

- The window's mode rows show the HERO13's modes. A take works with both
  cameras. The manifest has `cameras.fpv.model: hero13` and
  `cameras.tpv.model: hero10`.
- Configuring the wrong model on purpose (e.g. `--fpv-model hero10` for the
  HERO13) must make the connect fail with a clear "is a HERO13" message, if
  that camera reports its model (check g).

## g. What each camera reports as its model

Run with `--verbose` and look for the model check at connect:
- HERO10: the camera info request is expected to fail (404), so the configured
  model is trusted.
- HERO13: write down the reported `model_name`. If it isn't "HERO13 Black",
  add it to `info_names` for `hero13` in `sw/camera/models.py`.

## Results

Run on 2026-12-09 by driving the real `LivestreamApp` from a script, with
HERO10 C3461326359827 (FPV) and HERO13 C3531324799910 (TPV, firmware
H24.01.02.10.00). The robot was not moved: no motion was selected. Uploads
and watermarking were skipped.

| Check | Result | Notes |
|---|---|---|
| 0 HERO13 table | pass after fixes | The HERO13 rejects 2.7K below 240 fps, and Linear+HL with HyperSmooth off. The table is now 4K 30/60/120, 2.7K 240, 1080 30/60/120/240, Wide/Linear: 16/16 accepted by the probe. Through the app's backend with zoom 0 and 20 %: 32/32. 2026-12-10: 5.3K added at 30/60 fps (Wide/Linear, zoom 0 and 20 %: 8/8); the camera refuses 5.3K 120. |
| a FPV only | pass | Connects in ~1 s, the shutter answers in 0.4 s, the download finishes 4.4 s after Stop. The manifest is `complete`, with no `tpv` key. The preview pauses during the recording and comes back. |
| b pre-roll + Start | pass (no motion, no clap) | The pre-roll starts 1.6 s after the button press; Start joins the take. FPV download 4.4 s after Stop, TPV 11.2 s. The manifest is `complete`: `tpv_offset_s` 3.70, `tpv_trim_s` 1.20. **Sync not measured**: no clap, and the HERO10 clips are silent (see the findings below). |
| c TPV link lost | pass after fix | Simulated by taking the HERO13's USB network down (`nmcli device disconnect`) mid-take. The FPV take finished normally. The TPV Stop got no answer, so the state became `unknown` and the take settled. **Reset TPV** reconnected in 7.5 s once the link was back. The manifest now marks the TPV `unknown` with a `stop_error` (fixed). |
| d Stop during TPV start | pass | Stop was pressed while the TPV camera was `starting`. The FPV camera stopped and downloaded in 2.9 s. The queued TPV Stop ran after the HERO13 confirmed its start; both files downloaded; `complete`. |
| e HERO13 preview while recording | no live preview | With pausing off, the HERO13 stops its own preview while recording, and it comes back after the take with no power cycle. Keep `pause_preview_while_recording: true`. |
| f swapped roles | pass after fix | The HERO10 always streams its preview to 8554, so as TPV it collided with the FPV preview (fixed: the HERO10's role gets 8554). Then both previews, files and the manifest (`fpv: hero13`, `tpv: hero10`) are correct. A HERO13 configured as `hero10` is refused: "fpv_camera.model is hero10 but the camera on C3531324799910 is a HERO13 Black". |
| g reported models | done | The HERO13 reports "HERO13 Black". The HERO10's info request fails within 0.1 s (logged by the SDK), so its configured model is trusted. |

### Findings that need the operator

- **The HERO10 records silent audio.** It reports `MEDIA_MOD_STATE:
  MICROPHONE_ONLY`, which means it records from a Media Mod or mic adapter,
  not from its own mics. Its clips from Dec 7 had sound. Check what is
  attached to the HERO10, or its audio settings. Without FPV audio, the
  follow-up PR cannot sync the clips by audio.
- **HyperSmooth is off on both cameras**, so the HERO10's Linear+HL modes are
  rejected. They work again with HyperSmooth on.
- **The HERO13 answers the start command in ~1.3 s** (the HERO10 in ~0.4 s).
  That widens `tpv_offset_window_s` to about ±0.85 s. The midpoint estimate
  still needs the clap check of b to measure its error.
- **The HERO13 plays no start beep when recording is started over USB**
  (firmware H24.01.02.10.00, checked by ear on 2026-12-10): it beeps when it
  connects and when the recording stops, but not when it starts, whatever the
  beep volume, robot, TPV camera or keep-alives. The HERO10 does beep at the
  start. So the HERO10 stays the FPV camera, whose beeps warn the people near
  the robot. No Open GoPro command makes the camera beep on demand.
- **The HERO13 can drop off the USB network** (seen once, during a recording):
  it stayed on USB but lost its network link, so Stop timed out; a power cycle
  brought it back.
- b with a motion: pass (2026-12-10, take `20261210_024542`, motion
  `updownup_land`, HERO13 FPV + HERO10 TPV): both clips recorded and
  downloaded, the manifest is `complete`, `motion_offset_s` 0.486.
- Still to do at the rig: the clap sync measurement (needs sound on both
  cameras; the HERO10 records sound again since its Media Mod was removed).
