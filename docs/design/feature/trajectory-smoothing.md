# Smooth robot motion at high frame rates

Branch: `feature/trajectory-smoothing`. Builds on `fairino-python-basic-control.md` and `fairino-control-2.md` (playback = controller Lua program, one `ServoJ` per row).

## Problem
Recorded at 240 fps on the GoPro and slowed down, the arm's motion looks chopped (uneven steps) rather than continuous. At normal speed it looks fine. The planned path itself is smooth (quintic/raised-cosine joint channels), so the roughness comes from how the path is discretized, commanded or executed, or from the camera and mount.

## Pipeline as it stands (where smoothness can be lost)
1. **Plan**: `joint_path.py` (joint mode) or `path.py` (cartesian) sample analytic channels at `sample_period_ms` (was 8 for every motion, D4). C2-continuous by construction.
2. **Wrist leveling** (joint mode, `validate.level_joint_path`): J4–J6 are solved per sample by least squares against controller FK. Each solve is independent, which could add per-sample noise.
3. **Speed** (`lua_program.resample(rows, ovl)`): for ovl < 100 the rows are **linearly** interpolated to more points at the same period. That makes velocity piecewise constant between the original rows, with a kink at every original row.
4. **Playback**: `ServoJ(P[i], E, 0, 0, cmdT=period, filterT=0, gain=0)` per row in Lua. Each call takes its cmdT (measured). How the controller interpolates *within* cmdT is undocumented: a staircase or linear ramp every 8 ms is a candidate source of chop.
5. **Camera**: GoPro 240 fps (4.17 ms per frame), with or without its stabilization; a camera about 400 mm from the flange can vibrate.

## Measurements (2026-12-06, `br2tl_land`, real controller IK/FK, no motion)
- At 2 ms the motion validates with every check passing: 2811 rows; validation takes 228 s (64 s at 8 ms, all FK RPC calls).
- The 2 ms rows equal the 8 ms rows at shared times within 2e-5°. The peak joint acceleration is unchanged (J2 686 vs 686 deg/s²), so the 16× finite-difference amplification shows **no wrist-solve noise**. The high-frequency residual (row minus Savitzky–Golay 21/3 fit) is below 5e-4° on every joint. **Step 2 is not a source of chop.**
- **The ovl linear resample distorts the motion**: at ovl 70 the J2 peak acceleration of the played rows is 441 (8 ms) / 469 (2 ms) deg/s², against 686 × 0.7² = 336 expected from time scaling. The +30–40 % comes from velocity kinks at each original row (every 11.4 ms at ovl 70, a 88 Hz disturbance).

## Strategy (test in this order, one variable at a time)
| # | Hypothesis | Change | Test |
|---|---|---|---|
| S1 | 8 ms ServoJ targets are too coarse; the controller steps or ramps between them | `sample_period_ms: 2` (allowed: 2/4/8), cmdT = 0.002 | Play at **ovl 100**, record 240 fps, compare with the 8 ms program. Check `luaplay`'s program duration equals the plan, i.e. Lua keeps up at 500 Hz. |
| S2 | Linear resampling for ovl < 100 adds velocity kinks | Bake the speed in before sampling: time-scale the keyframes (as `fit --write` does) and sample analytically, or resample with a C2 spline instead of linear interpolation | Same motion at ovl 70 (linear) vs a design scaled to the same duration and played at ovl 100 |
| S3 | ServoJ's own filter is off (`filterT = 0`) | Try a small `filterT` (e.g. 0.01–0.05 s) and record the added lag | Video and timing |
| S4 | The commanded path is smooth but the arm or mount vibrates | None in software | Record the moving arm with a second camera fixed in the world; log actual joints from the state packet during play and compare them with the commanded rows (steps in the actual signal vs steps only in the video) |
| S5 | Camera artifacts (stabilization, rolling shutter, frame timing) | Stabilization off; fixed shutter | A static scene with the arm still, then a slow constant-speed pan |

**An objective metric** instead of judging slowed-down video by eye: global image motion per frame (phase correlation between consecutive 240 fps frames) gives a speed signal; chop shows up as frame-to-frame speed alternation and as spectral peaks. 125 Hz (8 ms) aliases to 115 Hz at 240 fps; 88 Hz (ovl 70 kinks) appears as-is.

## Status
- S1 in progress (2026-12-06): every design is set to `sample_period_ms: 2`. All six (`br2tl_land` 2811 rows, `br2tl_port` 2501, `updownup_land` 1701, `updownup_port` 1501, `up_down_horizontal` 851, `up_down_portrait` 751) validate with every check passing against the real controller and are compiled. Peak speeds and accelerations are unchanged from 8 ms. (Published later the same day; see below.) Open risk: the Lua program is 4× longer (`br2tl_land` at ovl 70 ≈ 4015 rows); 1271 rows is the largest verified so far.
- **Lua program size limit (2026-12-07).** `motionctl play br2tl_land --ovl 10 --ip 192.168.58.2` at 2 ms wrote `motion_br2tl_land_2ms.lua` with **28101 rows (1,659,980 bytes, about 1.66 MB; 56.2 s at ovl 10)**. The transfer succeeded, but registering it failed: `LuaUpLoadUpdate` returned `[-1, 'LUA FILE SIZE IS TOO LARGE!']`. Neither the SDK manual nor the protocol manual documents the limit. Known to register and run: the published 8 ms `br2tl_land` at ovl 70 (1005 rows, about 60 KB) and the 1271-row `up_down_horizontal` at ovl 20 (about 77 KB). So the limit is somewhere between about 77 KB and 1.66 MB. **4 ms runs, same day:** `br2tl_land` at ovl 5 (28101 rows, about 1.66 MB) and at **ovl 10 (14051 rows, 830,113 bytes)** were both refused with the same error. That narrows the limit to **between about 77 KB and 830 KB**. **8 ms runs:** ovl 5 (14061 rows, about 830 KB) was refused. **Ovl 10 (7031 rows, 415,472 bytes) registered and played:** the program ran 55.93 s for 56.24 s planned (start at t = 0.32 s, total elapsed 56.25 s), with no faults. **The limit is between 415,472 and about 830,000 bytes.** It is set by bytes, not by rows or period: the refused 4 ms / ovl 10 file had 14051 rows, and the refused 8 ms / ovl 5 file had 14061. So the slowest literal-row playback of `br2tl_land` is ovl 10 at 8 ms, about ovl 20 at 4 ms, or about ovl 40 at 2 ms. Bisect only if needed: the next useful size is about 620 KB. The size is about 59 bytes per row, and rows = design samples × 100 / ovl, so the file grows with 1/period × 1/ovl. Next try: `br2tl_land` at 4 ms (1406 samples, about 83 KB at ovl 100, about 830 KB at ovl 10). Durable fix under consideration: store the rows as 8 ms knots and interpolate them in Lua at 2 ms (Catmull-Rom; 704 knots, about 41 KB at any ovl, max 0.00013° from the validated 2 ms rows).
- **All six motions published at 2 ms (2026-12-07).** Each was re-validated and compiled at `sample_period_ms: 2`, then published to the real robot. `motionctl list --check` reports every controller file OK (controller MD5 matches `motion.json`):

  | Motion | Format | ovl | Rows played | Duration (design) | Controller file | Lua size |
  |---|---|---|---|---|---|---|
  | `br2tl_land` | landscape | 90 | 3123 | 6.24 s (5.62 s) | `/fruser/motion_br2tl_land_2ms.lua` | about 185 KB |
  | `br2tl_port` | portrait | 90 | 2779 | 5.56 s (5.00 s) | `/fruser/motion_br2tl_port_2ms.lua` | about 169 KB |
  | `up_down_land` | landscape | 100 | 851 | 1.70 s (1.70 s) | `/fruser/motion_up_down_land_2ms.lua` | about 49 KB |
  | `up_down_port` | portrait | 100 | 751 | 1.50 s (1.50 s) | `/fruser/motion_up_down_port_2ms.lua` | about 42 KB |
  | `updownup_land` | landscape | 100 | 1701 | 3.40 s (3.40 s) | `/fruser/motion_updownup_land_2ms.lua` | about 99 KB |
  | `updownup_port` | portrait | 90 | 1668 | 3.33 s (3.00 s) | `/fruser/motion_updownup_port_2ms.lua` | about 93 KB |

  Every program is well under the size limit (at most about 185 KB, against an accepted 415 KB). The motions at ovl 90 are still resampled linearly from the 2 ms rows (S2 open). The pre-suffix 8 ms programs (`/fruser/motion_NAME.lua`) may still be on the controller; no `motion.json` references them any more. **Next:** record the 2 ms publishes at 240 fps in the app and compare them with the earlier 8 ms footage (S1 verdict).
- **Published motions are redeployable (2026-12-07, issue #12).** `validated.json` and the published Lua program are committed in each motion's folder; `motionctl deploy` re-uploads them after checking the robot matches (see `fairino-python-basic-control.md`, § Which files are committed). The six 2 ms programs were backfilled: each was regenerated from its `validated.json` at the approved ovl and is byte-identical to the build file that was published. About 4.8 MB in all.
- Program names carry the period (2026-12-07): `upload`/`play`/`publish` write `build/motion_NAME_<P>ms.lua` and the controller stores `/fruser/motion_NAME_<P>ms.lua` (`schema.program_file_name`). The 8 ms and 2 ms programs of a motion can coexist on the controller for A/B tests. Published `motion.json` files with the old unsuffixed name still load.
- The controller accepts **one SDK connection at a time**. An overlapping connection gets no realtime state (`GetActualTCPNum` returns the ctypes `Field`, so `check_active_tool` fails), and here it left the controller needing a power cycle. `FR5.active_tool` now waits up to `poll_s` for a state packet and raises a clear error otherwise.
