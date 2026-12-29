# FR5 folding pedestal, revision 7

Branch `feature/moveit2-integration` · 28 December 2026 · geometry prototype

**Keep the wheel centers at 550 mm. Hold powered operation pending measured
reactions, joint testing and a verified restraint plan.** The 900 mm option
in `24c778e` was a conservative footprint choice, never a measured minimum.
The first concept is preserved in `a157f67`.

**Keep all factory Ø9 holes.** Use the supplied toe L and seat T
plates unchanged. Each root L needs one Ø9 hole in the elbow. The two
factory holes fasten to the stub and the new hole carries the M8 rail
pivot. See the [installation detail](#devicemart-drawing-audit).

| Operating pose | Transport pose |
| --- | --- |
| ![Deployed pedestal with four translucent acrylic panels and controller](pedestal-deployed.png) | ![Arms folded against the mast](pedestal-packed.png) |
| 1,100 mm wheel pitch, 1,180 mm rail span | 612 mm across, 1,191 mm high including wheels |

## Removable covers and controller

The `Removable` group inside `Deployed` links four original
`acrylic_cover.FCStd` panels and the original `ControlBOx.FCStd`.
Hide that group to inspect the frame. The old positions intersected
the root plates, toe pivots and braces. The new positions reuse all
five shapes unchanged. The original assembly remains hidden for reference.

![Southwest controller bay with the near panel hidden](pedestal-controller.png)

All four 5 mm panels repeat the southwest placement at 90° intervals.
The midpoint of each lower inside edge retains the 399.64 mm diagonal
offset from the hand-positioned `AcrylicSW`. The edge rests on two
rail tops at Z40. At 69.936° above horizontal, the middle of the
upper inside edge meets the 80 × 80 mast corner at Z979.31.

| Lower edge on the rail | Upper edge against the mast |
| --- | --- |
| ![Lower acrylic corner resting on the rail](pedestal-cover-rail.png) | ![Acrylic panels meeting at the mast](pedestal-cover-mast.png) |

FreeCAD measured **3.43 mm of edge contact per rail** and one point
of contact on the mast per panel, with no solid overlap. The nominal
0.097 mm gap between adjacent top corners leaves little room for
manufacturing variation. Check the actual extrusion corner radii,
rail overlap and panel edges together before relying on this fit.

The 350 × 300 × 100 mm controller slopes down 30°
toward the southwest. Its inboard lower edge is at radius 67 and
Z150. Its lowest point is 81 mm above the nominal floor.

| Deployed pair | Minimum nominal clearance |
| --- | ---: |
| Panel to toe plate | 18.11 mm |
| Adjacent panel edges at top | 0.097 mm |
| Controller to mast | 10.43 mm |
| Controller to southwest panel | 5.46 mm |

**Geometry trial only.** Contacts alone do not retain the panels. The controller
is a plain box. Neither the panel retainers nor a controller support
is modeled or priced. Verify permissible orientation, connectors,
cable bends, cooling, support, removal access and floor clearance
with the actual hardware. The load analysis below still uses the
bare stand. Weigh the accessories and include their offset mass
before using it to assess the equipped stand.

The [FreeCAD fit check](../../../hw/pedestal_accessories.FCMacro)
checks all eight rail contacts and four mast contacts, then tests
straight outward panel extraction in each quadrant and box
removal before folding. In the model the box moves 103 mm southwest
and 59.47 mm down along its incline. Its inboard lower edge stays
at radius 170 while dropping to Z67 as the box levels. The box
then slides another 500 mm outward. The check bounds the tilt
between samples and includes the floor and caster sweep envelopes.
It excludes hands, cabling, mounts and the external cradle. All
five objects are removed for `Packed`.

## Retrofit decision

Revision 7 uses M8 × 120 mm partial-thread bolts at all 12 joints.
The four upper bolts come out for folding. The model assumes 13 mm
flats for the bolt head and locknut. Bring a spanner and a socket
that fit the purchased hardware.

Each 40 × 80 seat has a 4 mm flat between it and the mast to clear the corners
of the stock T plates. This shifts the brace, toe and release 4 mm
outward while keeping the original brace length and 550 mm wheel radius.
The current axes are (205, 20), (424, 80) and (104, 400) in radial and
Z coordinates. The backing adds four pieces. Using the two existing
toe mounts removes eight bolt sets and eight packing washers.

Revision 6 removed the two transverse rods, their two crush tubes
and the corresponding Ø16.1 cross-bores from the mast and four seats.
The upper and lower DC40 angle pairs now retain each seat on their
own. Treat this as a bracket-only trial pending slip and reversal tests.
The 12 pivot sleeves remain. That change saved ₩24,000 in hardware.

Revision 5 replaced the 80 × 80 seats in `26d5533` with 40 × 80 stock.
Folded width dropped from 692 to 612 mm. The deployed wheel centers
stay at radius 550 mm.

This is a revision to the **pre-cut** plan. A rail already cut to 365
in revision 4 is too short. Four replacement lengths of 405 plus
kerf could consume the remaining budget. Confirm available stock first.

The design retains the commercial parts approach. Build from Korean stock extrusions,
angle and flat brackets, partial-thread bolts, tubes and locknuts. This is a **cut-and-drill retrofit**. Only eight bracket holes need drilling.
The extrusions and caster plates still need machining. No cast-to-order or welded parts.
No supplier has rated this assembly for robot service.

[Purchasing worksheet](pedestal-bom.csv) · [motion analysis](pedestal-loads.csv) · [FEM and load paths](#motion-driven-fem--29-december-2026)

| Cost for one conversion | KRW |
| --- | ---: |
| Priced parts including profile stock and tax allowance | 127,215 |
| Other stock, hardware and retention allowances | 249,400 |
| Shipping allowance | 40,000 |
| Batch machining allowance | 180,000 |
| Assembly at 5 hours × ₩40,000 | 200,000 |
| Reserve | 100,000 |
| **Total** | **896,615** |

This leaves **₩103,385** below ₩1M after reserve. Keep the reserve and
require machining plus assembly below ₩483,385 if the other lines hold.
The four release bolts, locknuts, spacers and eight washers total
₩16,000 in allowances. Reusing the sleeve specification and dropping
the clevis hardware reduces the estimate by ₩35,520. Replacement
locknuts for subsequent folding cycles are outside the initial BOM.
Allow ₩3,000 per backing pending a local cut-stock quote. Prices
include tax where stated. Confirm tax, freight,
minimum cuts and stock at checkout. Excludes robot, controller, cradle,
test equipment and qualification. No purchase orders or firm shop quotes.

Reuse the existing 1100 mast, robot plate, five QM4050F and the eight
4080 members. Before ordering, verify the old bore locations, slot
pitch, remaining sound length and alignment. Each straight 600 must
yield 142 + 405 plus kerf. Each diagonal needs a sound 520.83 long
point, including its end allowance. Keep at least one good 45° mitre.
If a blank fails inspection, [Ajin 4080](https://e-ajin.com/product/4080%EC%A4%91%EB%9F%89100mm/38/)
at ₩3,790 per 100 mm adds about ₩25,014 per 600 including a 10%
allowance. Five replacements exceed the headroom. Buying
all stock new adds about ₩200,112 for eight 600 blanks, ₩62,920 for
the mast and ₩64,350 for [five casters](https://www.imarket.co.kr/mobile/p/1038597715)
bringing the total to about ₩1.224M before the mounting plate.

### Hardware count for one stand

Count `Deployed` once. `Packed` omits the four removed bolt sets. In the
[BOM](pedestal-bom.csv), multiply `qty` by `unit_krw` and sum all rows.
Zero-cost lines identify reused parts, pieces cut from purchased stock
or hardware already priced in a kit. Confirm prices, actual shank
lengths, bolt grade and pack quantities before ordering.

| Pivot | M8 × 120 bolt | M8 locknut | Thrust washers | Spacer | Wear sleeve |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ToeBolt` | 4 | 4 | 8 | 4 | 4 |
| `RootBolt` | 4 | 4 | 8 | 4 | 4 |
| `Release` | 4 | 4 | 8 | 4 | 4 |

Each CAD axle groups the bolt, both washers, spacer and locknut
as simplified solids. Threads are omitted. The [ISO 4014 class 10.9 M8 × 120 example](https://eshop.wurth.nl/Hexagon-bolt-with-shank-ISO-4014-steel-109-zinc-plated-blue-passivated-A2K-SCR-HEX-ISO4014-109-WS13-A2K-M8X120/010508%20120.sku/en/US/EUR/)
has 22 mm of nominal thread. The near washer, 89 mm cheek span and
0.1 mm allowance put the far cheek at 90.7 mm under the head, within
the nominal 98 mm shank. Two 1.6 mm washers, a 12 mm nut-side spacer,
0.2 mm total end float and an 8 mm locknut leave 7.6 mm protruding.
Check actual shank, runout, smooth bearing, class 10 nut engagement
and end float. Keep the pivot free to rotate. Only the four upper
`Release` fastener sets come off. Their sleeves stay in the brace.

- The L plates use 16 root and 16 toe [DBST 8 bolt/nut sets](https://www.devicemart.co.kr/goods/view?no=31585).
  Leave both holes in each downward root wing and the lower upright
  hole on each toe open. The T plates add 16 low-head screws and 16
  slot nuts. All 48 fixing locations have 0.5 mm packing.
- The 32 [DC40 kits](https://e-ajin.com/product/detail.html?cate_no=36&display_group=1&product_no=405)
  require 64 M8 fixings. The assumed interfaces are 40 slot nuts,
  16 seat end inserts and 8 tapped crown holes. Confirm the supplied
  screws suit each interface and replace incompatible hardware.
- The hub and shoes use 36 countersunk M8 screws into 32 slot nuts
  and 4 mast inserts. All five caster plates use 20 M6 screws total
  into tapped holes. Confirm insert compatibility with the real end
  bores and check thread engagement before drilling.
- The linked robot plate is blank in CAD. The worksheet assumes tapped
  holes for the crown and four FR5 fasteners. Verify both patterns,
  plate thickness, material and interference on the existing plate.
  The [FR5 manual §3.4.1.2](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/installation.html)
  specifies four M8 bolts of class 8.8 or higher. Two Ø8 locating pins
  are budgeted for precision positioning. Confirm robot variant.

With the assembly open, run [pedestal_bom.FCMacro](../../../hw/pedestal_bom.FCMacro)
through FreeCAD MCP. It checks the 56 material lines using the 125
deployed objects, hole counts and the assembly assumptions above.
The remaining four lines cover services and reserve. The check
cannot establish fit or load ratings for unmodeled hardware.

### Where the 32 DC40 brackets go

![Orange DC40 pairs at the stub, above and below the brace seat, and under the robot plate](pedestal-dc40.png)

From left to right, the three details show the base, brace seat and
robot plate. The orange parts are fixed 90° connections to the mast.
The view hides the moving arms and other hardware to expose the joints.
In FreeCAD, expand `Deployed` and then `East`, `North`, `West` or
`South`. Each group contains these four objects, with numeric suffixes
on the repeated arms.

| Object | Position on mast | Z range in mm | DC40s across four arms |
| --- | --- | ---: | ---: |
| `RootAngle` | On top of the fixed stub | 40–78 | 8 |
| `SeatLower` | Under the 40 × 80 brace seat | 282–320 | 8 |
| `SeatUpper` | On top of the brace seat | 480–518 | 8 |
| `CrownAngle` | Under the robot mounting plate | 1062–1100 | 8 |

Each 72 mm wide CAD object represents two side-by-side brackets with
fixings on 40 mm centers. FreeCAD MCP verified that all 16 objects
touch the mast and the intended mating part without solid overlap.
The pair is a simplified model. Confirm the individual casting dimensions
and kit contents before ordering. Count only one assembly pose.

## Why a short radius can work

The load that matters is the resultant at the floor. With four pad centers
on the axes at radius R, the no-tip condition is
`abs(Mx) + abs(My) ≤ N R`, where N is total floor normal force. This
assumes level rigid ground, nonnegative reactions, adequate friction and
pads directly below the swivel axes. The weakest edge is R/√2 = 389 mm
from center. A central fifth pad cannot enlarge this polygon.

The previous stand was screened at 32.04 kg with assumed pivot masses.
Its worst nominal calculation needed 591 mm at 3 kg payload. Choosing
900 mm gave roughly 1.5 times that number. That ratio was discretionary.
A shorter, differently equipped pedestal requires its own calculation.

### Seven stored trajectories

[Full results](pedestal-loads.csv) use 14,817 planned samples at 2 ms.
These are commands, not measured joint logs or base forces. The 0.25
transit default in `motion_service.py` is for moving to the start or home.
It does not establish shot playback speed. No changes to execution or ROS.

| Motion | Peak TCP m/s | Fastest joint °/s | Required R, 1 kg | Required R, 3 kg |
| --- | ---: | ---: | ---: | ---: |
| br2tl_land | 2.14 | 155 | 381 | 462 |
| br2tl_port | 2.05 | 170 | 416 | 501 |
| up_down_land | 1.68 | 155 | 268 | 319 |
| up_down_port | 1.83 | 120 | 344 | 395 |
| updownup_br2tl_port | 2.23 | 224 | 505 | 589 |
| updownup_land | 1.68 | 155 | 268 | 319 |
| updownup_port | 1.83 | 120 | 344 | 395 |

Radii are mm with a 32.2 kg stand and 20 ms derivative half-window.
Column maxima can occur at different times. Across all seven motions,
the effect of stretching the entire time history uniformly is as follows.

| Fraction of file speed | Worst R, 1 / 3 kg | Minimum required capacity of most loaded pad, 1 / 3 kg |
| --- | ---: | ---: |
| Static gravity only | 217 / 266 mm | 153 / 201 N |
| 50% | 263 / 322 mm | 184 / 238 N |
| 75% | 327 / 396 mm | 223 / 285 N |
| 90% | 409 / 475 mm | 285 / 339 N |
| 100% | 505 / 589 mm | 357 / 427 N |

At 3.164 s in the combined portrait shot the 3 kg model needs 589 mm
for equilibrium. It exceeds 550 for 68 ms. The peak support demand
corresponds to about 319 N·m summed absolute floor moment at 540 N.
The gravity contribution alone is 45 N·m at that instant. Signed vector
addition matters. Acceleration of the links high above the floor drives
the excursion. A short loss of contact does not predict a visible overturn.
Rocking, joint settling or a loose foot could all make noise. None can
be identified from the sound alone.

A 40 ms derivative half-window gives 499 / 583 mm and 62 ms outside
at 3 kg. A 28 kg stand gives 549 / 638 mm. Adding 5 kg centered low
to the nominal stand gives 461 / 540 mm but increases vertical loads.
A doubled-inertia sensitivity case gives 1033 / 1210 mm. It does not
simulate a real stop. No row constitutes a safe speed setting.

**Pad load can govern before tipping.** Opposing reactions must differ
by the corresponding floor moment divided by R. The maximum of those
two absolute differences is a lower bound on the heaviest reaction.
The photo's QM40 value of 35 kg per wheel corresponds to 343 N.
In the 1 kg case even the lower bound reaches 357 N. Confirm the exact
QM40(50) F foot rating separately from its rolling rating. A negative
trial reaction under the equal-spring model indicates loss of contact,
after which the linear distribution is invalid. Measure all five pads.
Loading the center more can unload a perimeter foot.

## DeviceMart drawing audit

FreeCAD MCP imported [PBL40 L](../../../hw/PBL40_3d.STEP) and
[PBT40 T](../../../hw/PBT40_3d.STEP) as one valid solid each.
Each plate is 4 mm thick with 35 mm wide arms, Ø9 mm through holes
(R4.5), R3 plan corners and R1 outer face rounds. The flat face rests
against the packing. The assembly embeds copies. Each bracket records its
`SourceSTEP` and `Machining` in FreeCAD. Both source files stay intact.

| Stock drawing | Footprint | Factory hole centers in mm |
| --- | --- | --- |
| [DSB 105105-8 L](https://www.devicemart.co.kr/data/editor/goods/1/2011/10/31569_15794786915964.png) | 90 × 90 mm | From the outside elbow along the legs, (17.5, 52.5), (17.5, 77.5), (52.5, 17.5), (77.5, 17.5). No elbow hole. |
| [DSB 75105-8 T](https://www.devicemart.co.kr/data/editor/goods/1/2011/10/31568_15794786290133.png) | 90 tall × 70 mm | From the lower mast-side corner, (17.5, 12.5), (17.5, 77.5), (57.5, 45). Crossbar pitch 65 and tab offset 40. |

![Root L, toe L and seat T plates viewed from the side](pedestal-brackets.png)

From left to right, root, toe and seat. Orange marks the only new
hole. All white holes retain the factory Ø9 diameter.

![Deployed stub, inverted root L and stock toe L with axle heads in green](pedestal-installed.png)

| Plates | Factory M8 mounts at (radius, Z) in deployed mm | Pivot at (radius, Z) | Work per plate |
| --- | --- | --- | --- |
| 8 root L | (145, 20), (170, 20) | (205, 20) | Drill one Ø9 elbow hole |
| 8 toe L | (459, 20), (484, 20) | (424, 80) | None |
| 8 seat T | (64, 367.5), (64, 432.5) | (104, 400) | None |

**Root.** Put the elbow over the moving rail. Locate its hole 17.5 mm
from each outside edge, at the intersection of the two leg centerlines.
The last factory mount sits 12 mm from the stub end at radius 182.
Check actual slot nut length and end support. The unused wing points down, with open
holes at (205, −15) and (205, −40). This clears the
controller, which interfered with an upward wing in this position.
The lowest edge at Z−52.5 is **28.5 mm above the rolling floor**.
Check thresholds and cradle clearance before transporting.

**Toe.** Use both factory rail holes 25 mm apart and the upper upright
hole for the axle. Leave (424, 55) open. There is no elbow fixing.

**Seat.** With no backing, adjacent T plates overlap by 311 mm³.
The 4 × 80 × 160 mm aluminium backing behind each seat gives
3.66 mm plate separation and 11.50 mm between the adjacent plate
and modeled screw head. This avoids all eight edge trims. The backing
bears against the mast in compression. Check for lateral migration,
retention while unloaded and loss of face contact on reversal.

FreeCAD MCP reopened the saved assembly and verified 24 plates per
pose against the positioned STEP solids, including the single root
cut. The check covers hole centers, thickness, diameters and solid
geometry. Confirm real tolerances on a sample. The Ajin DC40 angles
remain simplified envelopes.

### Straight plate trial at the root

The straight plate alternative was declined. The unused wing now
points down. Each plate needs two separated M8 attachments to the fixed stub and one
round pivot bore for the moving rail. With only one stub attachment
per plate, a slip in the clamp lets the plate rotate around that bolt.

The [DeviceMart 3575-8](https://www.devicemart.co.kr/goods/view?no=24011)
[drawing](https://www.devicemart.co.kr/data/editor/goods/1/2010/05/24011_15794785144277.png)
shows a 75 × 35 × 4 mm strip with two 9 × 18 mm slots on 40 mm
centers. An Ø8 shank fits the slots, but the two slots cannot provide
two independent stub mounts and a third fixed pivot center. Keep
the L brackets. The earlier 80/20 40-4306 trial left only 0.10 mm
of clearance over the hub.

## Commercial parts and load transfer

1. **Fixed seat.** Buy 700 mm of [Ajin heavy 4080](https://e-ajin.com/product/4080%EC%A4%91%EB%9F%89100mm/38/)
   and cut four 160 blocks. Attach each between two pairs of
   [DC40 angles](https://e-ajin.com/front/php/category.php?cate_no=36)
   with one pair above and one below. Leave the mast and seat
   profiles undrilled across their width.
   Align angle fixings with the end bores at radius 64 and verify
   insert fit and thread engagement. Verify contact on both faces of the backing
   for compression. The upper angle pair resists upward movement
   and the lower pair resists downward movement. The CAD shows each angle pair as one
   wide envelope. The retrofit uses 32 individual angles across
   seats, stubs and crown. Verify M8 grip and hardware substitutions.
2. **Release.** Two [DSB 75105-8 T plates](https://www.devicemart.co.kr/goods/view?no=31568)
   on each seat flank the mitred brace. [Drawing](https://www.devicemart.co.kr/data/editor/goods/1/2011/10/31568_15794786290133.png)
   shows 4 thick, 35 wide, 90 × 70, 65 between mounts and 40 to
   the tab hole. Keep all factory Ø9 holes as supplied. The smooth Ø8 shank
   of the M8 × 120 bolt passes through both plates and the sleeve.
   Fit 16 [M8 button screws](https://kr.misumi-ec.com/pdf/fa/2018/p2_225_002_p2_227_001.pdf)
   and matching slot nuts. Allow at most 4.5 mm head projection and
   Ø16 diameter. Check access, reduced head capacity and slot fit.
   On the release bolt, install a washer on each side and a 12 mm spacer under the class 10
   prevailing-torque nut. Check the actual stack, supplier retention
   requirements and reuse limits before each refit.
3. **Root and toe.** Use two [DSB 105105-8 L plates](https://www.devicemart.co.kr/goods/view?no=31569)
   per joint with two M8 mounts per plate. Budget 32 [DBST 8 sets](https://www.devicemart.co.kr/goods/view?no=31585). Check adjacent T-heads at 25 mm pitch,
   the actual extrusion slot and the outer stub end margin.
4. **Machining.** Drill just the eight Ø9 root elbow holes in the
   bracket set. Deburr and protect exposed edges. Fit 12 wear tubes
   through the moving profiles, nominal OD16, ID8.2, length 80. Prove retention
   and local crush capacity at the grooves. Cut the rail heel relief
   as in the macro. Drill the 276 square hub and four 80 square shoes
   from 10 plate. Use 40 square flush M8 and 42 square tapped M6 rotated
   45° for the caster. Reuse original adapters only if fully compatible.

The vertical mitre bears directly on the 4080 block. FreeCAD measured
2,216 mm² of brace end material and about 1,835 mm² overlapping the
slotted seat in a 0.01 mm virtual indentation. At 500 N wheel load the
nominal horizontal contact pressure is 0.34 MPa if uniformly seated.
Use marking blue and permanent shims to verify real contact. The
vertical component and reversal still load the bolt, plates, fasteners
and slot lips. Clearance permits some yaw play. This is **not** a
preloaded zero-backlash joint. The bottom plate ties all stubs together.

[Original FATH sourcing](https://www.tme.com/us/en-us/details/fa-093g40an/accessories-for-profiles/fath/093g40an/)
was $276.64 for 16 at $17.29 each. A [Korean 40-series adjustable
bracket](https://www.devicemart.co.kr/goods/view?no=12530536) was
₩14,960 including tax. Its [drawing](https://www.devicemart.co.kr/goods/download?id=12530536&rank=1)
shows 29 mm offset and a different joint arrangement. Sixteen would
cost ₩239,360 before mating parts. It is not a verified FATH equivalent.
The stock L and T plates together cost ₩50,160 before bolts and machining.

### Root hinge clearance review

![Folded base cut at Z115 with all eight fixed L plates in orange and upright rails in teal](pedestal-root-clearance.png)

The M8 mounts at radii 145 and 170 fix each orange `RootLL` and
`RootLR` pair to the stub. The unused wing points down. The teal rail
swings up between the plates about the axle at radius 205, Z20.
The `ToeLL` and `ToeLR` pair travels with the rail. This cutaway
shows the four root hinges up to Z115.

FreeCAD MCP measured the saved solids with their parent placements
applied. All eight plates occupy the same positions in both poses.
Show only one of `Deployed` and `Packed` at a time. The two groups
contain separate copies of the same hardware.

| Root plate pairs | Pairs checked per pose | Minimum gap in both poses |
| --- | ---: | ---: |
| Left and right at one hinge | 4 | 81.00 mm |
| Adjacent arms at 90° | 16 | 125.28 mm |
| Opposite arms at 180° | 8 | 265.00 mm |

Each moving arm extends at most 73.8 mm sideways including the toe
axle. This leaves at least 58.7 mm to an adjacent root plate and
185.1 mm to the opposite plate along the two tested paths.

The tight fits are **within each hinge**. The 81 mm opening leaves
0.50 mm on each side of a centered 80 mm rail throughout lift. The
stub ends at radius 182. The two corners of the relieved heel reach
inward by up to √(20² + 9²) mm from the axle. The minimum heel gap
is 1.068 mm at 24.23° and 65.77°, versus 3 mm at either endpoint.
An unrelieved square heel would overlap the stub by 5.28 mm at 45°.
Check the chamfer, actual stock width, bolt clamping, shim thickness
and plate parallelism on one unloaded hinge before making four.
These are nominal dimensions with no allowance for flex or tolerances.

For a read-only repeat, open `hw/pedestal.FCStd` and run
[`pedestal_root_clearance.FCMacro`](../../../hw/pedestal_root_clearance.FCMacro)
through FreeCAD MCP. It checks thickness, bore centers and radii on all
24 plates per pose, plus root and toe hardware alignment. It tests both
paths below at 0.25° steps with a travel allowance between samples.
Each moving envelope stays inside its own 90° sector, so the arms can
be at different stages. Conservative moving-arm separation bounds
are 17.86 mm adjacent and 105.26 mm opposite. These bounds assume the
54 mm caster swivel radius and removed release bolts. They exclude hands,
loose restraints and movement outside the described paths.

### Folding trial

![Upper M8 release at the seat in the deployed model](pedestal-release.png)

![Guided path, one arm isolated](pedestal-guided.png)

Preferred compact path, one arm at a time. Support the isolated stand in
a cradle, remove the covers and controller and independently support or
remove the robot. Unload the wheel and release bolt. Support the diagonal.
Hold the bolt head and remove the nut, spacer and outer washer. Pull
the bolt and head-side washer out toward the head. Store the loose
parts together. Leave the sleeve in the brace and both lower axles
installed. Lift the rail while guiding the free end of the brace upward and slightly outward. Keep fingers away from the ears,
mitre and hinges. Secure the brace to the rail and strap the rail upright
before releasing another arm. Reverse to deploy, seat each face and check
nut retention, thread engagement and free movement. Check all feet before removing the support.

The checked path starts with **12° of brace swing before raising the rail**.
This retains the previously tested motion. For
each degree of rail lift add 123/90° of relative brace swing, ending at
135°. This describes a possible path, not a synchronizing mechanism.
The wheel envelope temporarily reaches 617 mm radius. The most elevated
brace corner reaches Z748. Two people should trial this in a fixture.
Allow hand space, restrict access and prevent the rail falling.

![Separate swing and lift](pedestal-fold.png)

For separate movements swing the brace out to horizontal and support
it while raising the rail. It reaches about 925 mm radius before lifting.
Use a restraint between brace and rail. There is no built-in latch.
Both sequences require a stable cradle, never the center caster alone.

**Planning estimate.** With tools ready, allow 30–60 seconds per
arm to undo and store hardware, 15–25 seconds to guide and 10–15
seconds to secure. That gives roughly 4–7 minutes to fold. Allow
5–9 minutes to unfold, refit and check all four bolts. These estimates
exclude the robot, cradle, covers, controller and levelling. Time ten
trials with the selected locknuts before scheduling a setup.

FreeCAD MCP checked both paths at 1° lift intervals, the separate
135° swing at 1° increments, 54 mm radius caster swivel envelopes,
stock envelopes and endpoint solid intersections. With the accessories
removed, a 125 mm axial pull clears the release bolt. Straight Ø24 mm
tool envelopes extending 140 mm outside each cheek clear both adjacent
arms at their deployed and folded endpoints. Check socket depth, handle
swing, hand access, loose hardware and actual removal time on a prototype.

## Motion-driven FEM · 29 December 2026

**Inspect the brace toe, its M8 axle and the support feet first.**
The frame can transfer the calculated loads through the modeled joints
when the feet remain in equilibrium. The hardware still needs verification.
The lower brace end clears the rail by **11.72 mm** and the stub clears
the rail by **3 mm**. These joints rely on their axles, sleeves, side
plates and slot fixings. Only the upper brace end has nominal face contact
with the seat. That face can transmit compression. Separation, backlash
and slip on reversal remain open issues.

[Motion viewer](pedestal-fem/explorer.html) ·
[FreeCAD FEM results](../../../hw/pedestal_fem.FCStd) ·
[Frame and support sweep](pedestal-fem/motions.csv) ·
[Simultaneous forces and moments](pedestal-fem/events.csv) ·
[Plate results](pedestal-fem/plates.csv) · [Bolt results](pedestal-fem/bolts.csv)

Open the local HTML file in a browser. Choose a motion and payload, then
use the slider or select a peak. The viewer scales the three shank
solutions linearly with axial brace force. The native FreeCAD file has
seven independent local FEM analyses. Expand a group and double-click
its Results object in the FEM workbench to inspect von Mises stress
or displacement. Show only one case at a time. They use local coordinates
and are not positioned as a combined assembly.

### Where the load goes

The largest support demand occurs in `updownup_br2tl_port`. At **3.126 s**
and 3 kg payload the north brace carries 661 N compression. Its horizontal
and vertical components are 467 N each. The upper seat can bear the
horizontal component when flush. The vertical component still loads
the release and seat hardware. At the bottom, the toe assembly carries
the entire brace resultant in this model. The 126 mm outboard rail
section bends between the toe and the foot. The root hinge carries the
remaining force and the out-of-plane moments.

| Simultaneous reaction at 3.126 s | East | North | West | South | Center |
| --- | ---: | ---: | ---: | ---: | ---: |
| Upward force, N | 126.5 | 425.3 | 0 | 0 | 2.8 |
| Brace compression, N | 174.4 | 661.0 | −36.9 | −36.9 | — |

Negative compression means tension from the unloaded leg's weight.
At **3.164 s**, the resultant needs 589.4 mm of radius. **34 samples
(68 ms) have no static equilibrium** at the actual 550 mm footprint.
The viewer leaves structural results blank there. No tensile floor
reactions were permitted. This flags potential rocking. The model cannot
predict whether a short excursion causes overturning, recontact impact
or visible movement. Even at 1 kg, the 357 N peak pad reaction exceeds
the photograph's 343 N single-wheel reference. Confirm the exact
levelling-foot ratings, actual contact positions and which feet carry load.

| Largest value across solved samples | 1 kg | 3 kg |
| --- | ---: | ---: |
| Perimeter reaction, N | 357 | 425 |
| Brace compression / toe axle load, N | 552 | 661 |
| Root axle transverse force, N | 329 | 384 |
| Root out-of-plane moment, N·m | 14.4 | 21.6 |
| Upper mast normal stress, MPa | 6.23 | 7.30 |
| Lower mast normal stress, MPa | 4.37 | 5.28 |
| Outer rail normal stress, MPa | 3.79 | 4.46 |
| Fixed stub normal stress, MPa | 1.95 | 2.64 |
| Inner rail normal stress, MPa | 1.66 | 1.93 |
| Brace axial stress, MPa | 0.50 | 0.60 |
| Plate XY displacement relative to hub reference, mm | 1.13 | 1.50 |
| Plate tilt, degrees | 0.092 | 0.115 |

The upper mast peak is in `br2tl_port` at 1.192 s for 3 kg. Upper mast
bending governs among the extrusions. The thin plates and bolts see
higher local stress. Compare each with its own material and fatigue
data. Different peaks in these tables need not occur simultaneously.

### Local stress and joint sensitivity

![Von Mises stress on the supplier plates and under three M8 sleeve contact patterns](pedestal-fem/stress.png)

| CalculiX case | Applied force | Coarse / fine peak von Mises, MPa | Location |
| --- | ---: | ---: | --- |
| Root L, largest cheek force | 356 N | 15.1 / 15.2 | Added pivot bore |
| Toe L, 65% of brace force | 430 N | 59.8 / 59.3 | Inside elbow fillet |
| Seat T, seated, 65% of vertical force | 304 N | 21.9 / 22.7 | Upper tab fillet |
| Seat T, no face bearing, 65% of resultant | 430 N | 30.7 / 31.4 | Upper tab fillet |
| Ø8 shank, two 8 mm end bands | 661 N | 43.2 / 43.1 | Between bands |
| Ø8 shank, uniform across 80 mm | 661 N | 148.6 / 148.1 | Midspan |
| Ø8 shank, middle 8 mm only | 661 N | 266.6 / 265.6 | Midspan |

The 3 kg toe and T cases use the north brace at 3.126 s. The root
case uses the east hinge at 3.196 s. Its two cheeks resolve radial and
vertical shear plus a couple across 85 mm. The in-plane load on the
more heavily loaded cheek is 344 N out and 91 N down. This selects
the largest force magnitude. A different direction can also govern
local stress. Out-of-plane prying is excluded.

A seat gap raises the selected T plate peak by about 39%. For the toe
bolt, the bearing distribution changes bending much more than mesh
refinement. The 1 kg peak brace force gives approximately 36, 124 and
222 MPa for the same three bearing patterns. The 3 kg uniform result
agrees within 1% with the simple beam estimate of 148 MPa. The short
middle contact case approaches the 279 MPa point-load estimate. These
are prescribed contact patterns, not measurements or guaranteed limits.
An upper release carrying the full diagonal force could see similar
bending. The root axle also sees a moment and needs its own contact test.

**Other joints worth checking.** A rigid eight-fixing crown calculation
at the CAD axes (±64, ±20) and (±20, ±64) mm gives up to 469 N uplift
on one fixing at 3.252 s in `br2tl_land` with 3 kg payload. It assumes
equal stiffness, distributes vertical force and both bending moments
and omits direct mast bearing. This separate estimate does not establish
DC40 capacity. At the peak toe event, 65% of a 467 N component gives
304 N. The simple two-bolt toe model below gives about 340 N peak per
fixing for axial brace loading. Clearance, side load and preload loss
could change that distribution.

### Model, checks and limits

- **Full stand.** A 3D frame finite-element solver runs inside FreeCAD
  via [pedestal_fem.FCMacro](../../../hw/pedestal_fem.FCMacro). It uses
  14 two-node Euler–Bernoulli beam elements, four axial trusses, rigid
  offsets to the pivot, foot and plate axes, and transverse hinge releases.
  Member end forces give maximum absolute axial plus bending normal stress.
  Torsion is reported separately. Stepped joints, fasteners, hub, seat and
  crown compliance are idealized. The model omits local hole weakening,
  slot lips and torsional warping. Each current CAD profile has five
  disconnected solids. Meshing those as one continuum would misrepresent
  the webs. Use [HFS8-8080](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2770.pdf)
  and [HFS8-4080](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2768.pdf)
  proxies with areas 1,691 and 1,109 mm², bending inertias 1,291,000
  and 198,000 / 719,000 mm⁴. Assumed torsion constants are 600,000
  and 100,000 mm⁴. E = 69 GPa, ν = 0.33. Verify against real stock.
- **Excitation.** For each 2 ms sample with a complete ±20 ms window,
  apply the simultaneous six components of the robot-on-stand wrench
  using the same nominal DH geometry, masses and acceleration model
  as the earlier motion screen. This yields 29,354 quasi-static cases
  across both payloads. Link spin inertia, control transients, resonance,
  stop loads and impacts are outside the model. CAD axes assume zero
  mounting yaw. The 32.2 kg stand estimate is lumped as 5.2 kg at the
  hub, 6 at seat height, 3 at the top and 4.5 per arm (0.8 stub,
  1.5 toe, 1.2 wheel, 1 seat). Weigh the equipped assembly.
- **Supports.** Enumerate non-collinear sets of compressed vertical
  springs at Z−81, with zero reaction at lifted feet. Default stiffness
  is an assumed 1,000 N/mm each. Iterate horizontal reactions to
  balance shear and yaw while minimizing the sum of shear squared
  divided by pad normal load. This is a load-sharing assumption.
  Friction and lateral compliance are unmeasured. Resolve motion
  relative to the center foot XY and hub yaw reference. The four-foot
  case deliberately clears the center. Other sensitivity runs use
  250 or 4,000 N/mm feet, 10,000 N/mm joint springs, or ¼ torsion
  stiffness. For the combined 3 kg shot, foot stiffness alone changes
  peak plate movement from 0.78 to 4.35 mm. Reducing torsional stiffness
  raises estimated yaw from 0.14° to 0.56°. Measure motion before
  relying on camera stability predictions.
- **Local FEM.** [pedestal_solids.FCMacro](../../../hw/pedestal_solids.FCMacro)
  uses Gmsh 4.13.1 and CalculiX 2.22. The finished STEP-derived plates
  use quadratic C3D10 tetrahedra at 2.5 and 1.5 mm maximum size.
  Fix the two mounting bore surfaces and apply a normalized half-cosine
  bearing traction at the pivot. The Ø8 smooth grip uses
  [C3D20R quadratic bricks](https://www.feacluster.com/CalculiX/ccx_2.18/doc/ccx/node32.html)
  with 6 and 10 elements across the diameter. Apply self-balanced radial
  pressures on two 4 mm cheek bands and the selected sleeve bands.
  Six constraints suppress rigid motion. Assume elastic steel at
  E = 205 GPa, ν = 0.30. Material grades, threads, interference, friction,
  preload, plasticity and actual sleeve contact have not been verified.
  Report extrapolated nodal von Mises peaks. The two mesh levels differ
  by less than 4% on these cases. Boundary-condition uncertainty is larger.
- **Checks.** Total force and moment residuals across solved cases
  were below 0.001 N and 0.1 N·mm. A separate rail moment balance
  including foot shear, shoe offset and dead weight reproduced the
  nominal frame brace forces within 0.001 N. These are numerical checks.
  No physical test or safe working load follows from them.
- **Repeat.** Use FreeCAD MCP headless with FreeCADCmd 1.0.2, NumPy,
  SciPy, Matplotlib, FEM, Gmsh and CalculiX. Open `hw/pedestal.FCStd`
  and execute `exec((Path(doc.FileName).parent/'pedestal_fem.FCMacro').read_text(), {})`
  with `doc` bound to the assembly and `Path` imported from pathlib.
  Close the separate results document before regenerating. The full run
  writes the tables, viewer, image and native results. Interactive macro
  runs use the existing bolt CSV and refresh only the frame study and
  viewer. The native file contains results and meshes. The macros retain
  the load and constraint definitions.

**Before powered testing**, check the seat face contact with marking
blue, measure axle play and sleeve bearing along the width, inspect
the toe fillet and slot fixings, and check all five pad reactions in a
restrained fixture under known loads. Compare measured tilt, rotation
and load sharing to the model. Resolve the manufacturer's
[installation requirements](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/installation.html)
and the release gates below with a qualified engineer.

## Engineering assumptions and repeatability

Keep `PBL40_3d.STEP`, `PBT40_3d.STEP` and `QM4050F.STEP` beside
`hw/pedestal.FCStd`. Open the assembly in FreeCAD 1.0.2. Through FreeCAD MCP run
the following. Inspect before saving. The first macro replaces Deployed
and Packed. The second rewrites the linked CSV. Keep the constants in
both macros synchronized if dimensions change.

```python
from pathlib import Path
folder = Path(App.getDocument("pedestal").FileName).parent
for name in ("folding_pedestal.FCMacro", "pedestal_loads.FCMacro"):
    exec((folder / name).read_text(), {})
```

Reopening verified 125 / 116 CAD objects and five casters each. The plate
remains linked at Z1100–1110. Rolling floor is Z−81. The object count includes
paired fastener groups and split cheek plates. The original assembly
remains hidden. For the separate ROS update, use the new deployed
placements and keep the removable objects separate from the frame mesh.

- Use [FAIRINO table 2.4-5](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/robot_brief_introduction.html)
  link masses totaling 20.91 kg and local centers. Repository V5 nominal
  d4 is 130 vs manual 102 mm. Maximum recorded TCP position difference
  was 2.096 mm. Use payload at TCP, symmetric base and centered wheel
  pads. Retain 32.2 kg as the stand comparison case. The four new
  backing plates alone add 0.553 kg at 2,700 kg/m³. Smaller axles,
  different sleeves and fewer fasteners also change mass. Weigh the
  complete stand before using the motion results for acceptance.
- Combine each link's gravity and central-difference acceleration into
  forces and moments about the plate and floor. Uniform speed changes
  multiply inertial terms by speed fraction squared. Zero window denotes
  static. Raw 20/40 ms windows omit endpoints. No link spin inertia,
  compliant contact, transition, cable pull or emergency stop model.
- Use [HFS8-8080](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2770.pdf)
  and [HFS8-4080](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2768.pdf)
  section assumptions, I = 1,291,000 and 198,000 mm⁴, E = 69 GPa.
  At 3 kg the ideal cantilever mast deflection estimate reaches 1.34 mm
  excluding joints. The largest nominal corner bending range is 17.43 MPa.
  CSV rainflow sensitivity counts open ends as half cycles and converts
  ranges to equivalent 10 MPa cycles using assumed slope 3. No fatigue
  life without actual detail curves, duty cycles and local strain data.
- For a 500 N vertical wheel reaction the ideal 45° brace components
  are 500 × 345/279 = 618 N each. A full 874 N resultant gives
  8.70 MPa nominal double shear on a solid Ø8 shank and 13.66 MPa
  bearing on two 4 mm cheeks. Treating the axle as a simply supported
  beam across 85 mm gives **370 MPa bending** under a central point
  load or **196 MPa** distributed over 80 mm. At 343 N the two values
  are 254 and 134 MPa. Sleeve contact and bolt strength need testing.
  The Ø8 shank in Ø9 holes has 0.5 mm nominal radial clearance plus
  0.1 mm in the sleeve. Check lash, impact, ovalization and retention
  under reversal, including the release bolt when contact opens.
- The 126 mm overhang gives 6.36 MPa nominal rail bending. A gross
  35 × 4 tab taking 65% of the horizontal component gives 19.7 MPa
  in-plane bending at a 40 mm lever. At 500 N the active seat angle
  pair takes up to 618 N in the ideal model, 309 N each if shared
  equally or 402 N at 65% share. Check local bearing, prying, slot
  tear-out, backing retention, mast slip and contact under reversal.
- [Preload sensitivity](https://standards.nasa.gov/system/files/tmp/2025%20-01-05%20NASA-STD-5020B%20Final%20-Revalidated.pdf)
  uses F = T/(Kd). A hypothetical M8 fixing at 12 N·m and K = 0.15–0.25
  gives 6–10 kN. At 65% retained preload and μ = 0.2 the low case
  gives 780 N friction per fixing. This calculation concerns the
  clamped mounts only. Do not apply it to the rotating axles.
- **Two toe mounts per cheek.** The bolt axis is 47.5 mm inboard and 60 mm
  above the mount centroid. Under pure axial brace load a 65% share
  gives 402 N out and 402 N down at 500 N wheel reaction. The moment
  is 402 × (60 − 47.5) = 5.02 N·m. Combining direct shear with the
  couple across the 25 mm pitch gives 449 N peak per fixing. Reversing
  both components preserves that magnitude. If components can vary
  independently, the sum-of-magnitudes bound gives 43.20 N·m and
  **1,939 N per fixing**, exceeding the 780 N friction estimate.
  This bound is a sensitivity case. Test actual off-axis demand, slip
  and retained preload in a restrained fixture before powered use.

### Release gates

Fixture one unloaded sector. Verify actual pivot travel and retention,
hand clearance, witness marks, play and preload after 100 folds. Check
slot slip, pivot sleeve fit, axle bending and load reversals under restraint.
Weigh and locate the actual tool, measure synchronized floor reactions,
base wrench and mast displacement under a qualified test plan including
stops. Compare pad limits, slip, lift and yaw against the actual floor.
Resolve restraint and [FAIRINO installation requirements](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/installation.html)
including five times robot weight and ten times axis-one torque before
approval. The FEM study is preliminary. Physical validation and fatigue-life qualification remain open.
