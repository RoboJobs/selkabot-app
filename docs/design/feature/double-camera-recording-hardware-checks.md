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

| Check | Date | Result | Notes |
|---|---|---|---|
| 0 HERO13 table | | | rows removed: |
| a FPV only | | | |
| b pre-roll + motion | | | measured offset error: s |
| c unplug TPV | | | |
| d Stop during TPV start | | | |
| e HERO13 preview while recording | | | keep pause: yes/no |
| f swapped roles | | | |
| g reported models | | | HERO13 reports: |
