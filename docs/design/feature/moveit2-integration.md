# FR5 folding pedestal, revision 6

Branch `feature/moveit2-integration` · 28 December 2026 · geometry prototype

**Keep the wheel centers at 550 mm. Hold powered operation pending measured
reactions, joint testing and a verified restraint plan.** The 900 mm option
in `24c778e` was a conservative footprint choice, never a measured minimum.
The first concept is preserved in `a157f67`.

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

Each 5 mm panel starts at Z110, with its inner lower edge 357 mm
from the mast axis along a diagonal. The top edge is 290 mm closer
to the axis. The 350 × 300 × 100 mm controller slopes down 30°
toward the southwest. Its inboard lower edge is at radius 67 and
Z150. Its lowest point is 81 mm above the nominal floor.

| Deployed pair | Minimum nominal clearance |
| --- | ---: |
| Panel to crown angle | 9.02 mm |
| Adjacent panel edges | 14.85 mm |
| Controller to diagonal brace | 9.66 mm |
| Controller to southwest panel | 10.36 mm |

**Geometry trial only.** The panels have open seams. The controller
is a plain box. Neither the panel retainers nor a controller support
is modeled or priced. Verify permissible orientation, connectors,
cable bends, cooling, support, removal access and floor clearance
with the actual hardware. The load analysis below still uses the
bare stand. Weigh the accessories and include their offset mass
before using it to assess the equipped stand.

The [FreeCAD fit check](../../../hw/pedestal_accessories.FCMacro)
tests straight outward panel extraction in each quadrant, then box
removal before folding. In the model the box moves 103 mm southwest
and 59.47 mm down along its incline. Its inboard lower edge stays
at radius 170 while dropping to Z67 as the box levels. The box
then slides another 500 mm outward. The check bounds the tilt
between samples and includes the floor and caster sweep envelopes.
It excludes hands, cabling, mounts and the external cradle. All
five objects are removed for `Packed`.

## Retrofit decision

Revision 6 removes the two transverse rods, their two crush tubes
and the corresponding Ø16.1 cross-bores from the mast and four seats.
The upper and lower DC40 angle pairs now retain each seat on their
own. Treat this as a bracket-only trial pending slip and reversal tests.
The 12 pivot sleeves remain. The change saves ₩24,000 in hardware.

Revision 5 replaced the 80 × 80 seats in `26d5533` with 40 × 80 stock.
Each block projects 40 from the mast and keeps an 80-wide brace face.
Both pivot axes move inward by 40. The root is at (205, 20), the toe
at (420, 80) and the release at (100, 400) in radial and Z coordinates.
The diagonal translates without recutting. Folded width drops from
692 to 612. The deployed wheel centers stay at radius 550.

This is a revision to the **pre-cut** plan. A rail already cut to 365
in revision 4 is too short. Four replacement lengths of 405 plus
kerf could consume the remaining budget. Confirm available stock first.

The design retains the commercial parts approach. Build from Korean stock extrusions,
angle and flat brackets, partial-thread bolts, tubes and removable
clevis pins. This is a **cut-and-drill retrofit**. The plates need
reaming and the stock needs machining. No cast-to-order or welded parts.
No supplier has rated this assembly for robot service.

[Purchasing worksheet](pedestal-bom.csv) · [motion analysis](pedestal-loads.csv)

| Cost for one conversion | KRW |
| --- | ---: |
| Priced parts including profile stock and tax allowance | 199,223 |
| Other stock, hardware and retention allowances | 226,200 |
| Shipping allowance | 40,000 |
| Batch machining allowance | 180,000 |
| Assembly at 5 hours × ₩40,000 | 200,000 |
| Reserve | 100,000 |
| **Total** | **945,423** |

This leaves **₩54,577** below ₩1M after reserve. Keep the reserve and
require machining plus assembly below ₩434,577 if the other lines hold.
Seat stock saves ₩10,857 before allowing an extra ₩5,024 for hardware.
The batch price must cover the eight edge trims. Tax-inclusive listings are used where available. Confirm tax, freight,
minimum cuts and stock at checkout. Excludes robot, controller, cradle,
test equipment and qualification. No purchase orders or firm shop quotes.

Reuse the existing 1100 mast, robot plate, five QM4050F and the eight
4080 members. Before ordering, verify the old bore locations, slot
pitch, remaining sound length and alignment. Each straight 600 must
yield 142 + 405 plus kerf. Each diagonal needs a sound 520.83 long
point, including its end allowance. Keep at least one good 45° mitre.
If a blank fails inspection, [Ajin 4080](https://e-ajin.com/product/4080%EC%A4%91%EB%9F%89100mm/38/)
at ₩3,790 per 100 mm adds about ₩25,014 per 600 including a 10%
allowance. Three replacements exceed the headroom. Buying
all stock new adds about ₩200,112 for eight 600 blanks, ₩62,920 for
the mast and ₩64,350 for [five casters](https://www.imarket.co.kr/mobile/p/1038597715)
before a new plate. A new build would exceed ₩1.27M on this basis.

### Hardware count for one stand

Use `Deployed` once. The folded copy reuses the same parts. In the
[BOM](pedestal-bom.csv), multiply `qty` by `unit_krw` and sum all rows.
Zero-cost lines identify reused parts, pieces cut from purchased stock
or hardware already priced in a kit. The new estimate replaces the
₩35,000 miscellaneous line with ₩56,600 of explicit allowances.
Splitting the existing axle allowance adds no cost. Allowances are
planning estimates. Confirm actual kit contents, sizes and prices.

| Pivot | M10 × 120 bolt | M10 locknut | Thrust washers | Spacer | Wear sleeve |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ToeBolt` | 4 | 4 | 8 | 4 | 4 |
| `RootBolt` | 4 | 4 | 8 | 4 | 4 |

Each CAD axle combines the bolt and a simplified nut envelope.
Allow one external washer on each side and a nut-side spacer per
axle. A [120 mm partial-thread example](https://eshop.wuerth.de/Hexagon-bolt-with-shank-DIN-931-steel-88-plain-SCR-HEX-DIN931-88-WS17-M10X120/005110%20120.sku/en/US/EUR/)
has 26 mm nominal thread. Check the actual shank, runout, locknut
engagement and end float against the 89 mm outside cheek span before
choosing spacer thickness. Check real head and nut corners through
the fold. The separate four release assemblies use clips and sleeves.

- The L plates use 16 root and 24 toe [DBST 8 bolt/nut sets](https://www.devicemart.co.kr/goods/view?no=31585).
  The unused hole above each horizontal stub takes no bolt. The
  T plates add 16 low-head screws and 16 slot nuts. All 56 fixing
  locations have 0.5 mm packing.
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
through FreeCAD MCP. It checks the 55 material lines using the 125
deployed objects, hole counts and the assembly assumptions above.
The remaining four lines cover services and reserve. The check
cannot establish fit or load ratings for unmodeled hardware.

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

## Commercial parts and load transfer

1. **Fixed seat.** Buy 700 mm of [Ajin heavy 4080](https://e-ajin.com/product/4080%EC%A4%91%EB%9F%89100mm/38/)
   and cut four 160 blocks. Attach each between two pairs of
   [DC40 angles](https://e-ajin.com/front/php/category.php?cate_no=36)
   with one pair above and one below. Leave the mast and seat
   profiles undrilled across their width.
   Align angle fixings with the end bores at radius 60 and verify
   insert fit and thread engagement. Verify full seat-to-mast contact
   for compression. The upper angle pair resists upward movement
   and the lower pair resists downward movement. The CAD shows each angle pair as one
   wide envelope. The retrofit uses 32 individual angles across
   seats, stubs and crown. Verify M8 grip and hardware substitutions.
2. **Release.** Two [DSB 75105-8 T plates](https://www.devicemart.co.kr/goods/view?no=31568)
   on each seat flank the mitred brace. [Drawing](https://www.devicemart.co.kr/data/editor/goods/1/2011/10/31568_15794786290133.png)
   shows 4 thick, 35 wide, 90 × 70, 65 between mounts and 40 to
   the tab hole. Open the tab bore to suit the measured Ø10 pin.
   **Trim 8 mm along the mast-side edge of each T plate** to clear
   the adjoining face. The original strip would intersect its neighbor.
   The remaining edge distance to the hole center is 9.5 mm, leaving
   only 5 mm of ligament. Check tear-out and deburr the cut edge.
   Replace the 16 seat T-bolts with [M8 button screws](https://kr.misumi-ec.com/pdf/fa/2018/p2_225_002_p2_227_001.pdf)
   and matching slot nuts. Allow at most 4.5 mm head projection and
   Ø16 diameter. Check access, reduced head capacity and slot fit.
   [Nasa Korea 4135](https://www.nasakorea.co.kr/goods/goods_view.php?goodsNo=4135)
   lists SUS304 10×100 for ₩6,340 + ₩11,090. Its
   [drawing](https://cdn-saas-web-116-52.cdn-nhncommerce.com/nasakotr1901_godomall_com/data/editor/goods/1dd7b97773e9b145.jpg)
   places a Ø3.2 cross-hole 4.5 from the end. The 89 stack leaves
   6.5 to the hole center. Select retaining washers, tether and a
   compatible R-clip. The clip and operator hand are outside the model.
3. **Root and toe.** Use two [DSB 105105-8 L plates](https://www.devicemart.co.kr/goods/view?no=31569)
   per pivot. [Drawing](https://www.devicemart.co.kr/data/editor/goods/1/2011/10/31569_15794786915964.png)
   dimensions must be confirmed against delivered parts. The model
   assumes 90 × 90 × 4 and 25 + 35 hole spacing. Use two mounts per
   root cheek, three per toe. Set their 0.5 setback with packing.
   [DBST 8](https://www.devicemart.co.kr/goods/view?no=31585) is
   a price reference for 40 mounting sets. Verify 25 spacing accepts
   adjacent T-heads and the actual slot. Do not substitute incompatible
   slot nuts. Use [partial-thread M10 bolts](https://sunjinbolt.com/product/%EA%B3%A0%EC%9E%A5%EB%A0%A5cr%EC%9C%A1%EA%B0%81%EB%B3%BC%ED%8A%B8-m10/45/)
   with verified smooth shank spanning both cheeks, thrust washers,
   spacers and prevailing-torque nuts. Keep threads out of shear
   planes. Do not squeeze the moving member. Price and length unconfirmed.
4. **Machining.** Each of the 24 flat plates starts with Ø9 holes.
   Match-ream one pivot bore per plate, nominal Ø10.1 after checking
   the stock pins. Protect exposed edges. Fit 12 wear tubes through
   the moving profiles, nominal OD16, ID10.2, length 80. Prove retention
   and local crush capacity at the grooves. Cut the rail heel relief
   as in the macro. Drill the 276 square hub and four 80 square shoes
   from 10 plate. Use 40 square flush M8 and 42 square tapped M6 rotated
   45° for the caster. Reuse original adapters only if fully compatible.

The vertical mitre bears directly on the 4080 block. FreeCAD measured
2,216 mm² of brace end material and about 1,835 mm² overlapping the
slotted seat in a 0.01 mm virtual indentation. At 500 N wheel load the
nominal horizontal contact pressure is 0.34 MPa if uniformly seated.
Use marking blue and permanent shims to verify real contact. The
vertical component and reversal still load the pin, plates, fasteners
and slot lips. Clearance permits some yaw play. This is **not** a
preloaded zero-backlash joint. The bottom plate ties all stubs together.

[Original FATH sourcing](https://www.tme.com/us/en-us/details/fa-093g40an/accessories-for-profiles/fath/093g40an/)
was $276.64 for 16 at $17.29 each. A [Korean 40-series adjustable
bracket](https://www.devicemart.co.kr/goods/view?no=12530536) was
₩14,960 including tax. Its [drawing](https://www.devicemart.co.kr/goods/download?id=12530536&rank=1)
shows 29 mm offset and a different joint arrangement. Sixteen would
cost ₩239,360 before mating parts. It is not a verified FATH equivalent.
The stock L and T plates together cost ₩50,160 before pins and machining.

### Root hinge clearance review

![Folded base cut at Z115 with all eight fixed L plates in orange and upright rails in teal](pedestal-root-clearance.png)

The two M8 mounts at radii 145 and 170 fix each orange `RootLL` and
`RootLR` pair to its horizontal stub. Only the teal rail swings up
between them about the axle at radius 205, Z20. The upper unused
leg of the L stays upright. The `ToeLL` and `ToeLR` pair travels with
the rail. The view above cuts the rails and mast at Z115 and hides the
upper assembly to expose all four hinges.

FreeCAD MCP measured the saved solids with their parent placements
applied. All eight plates occupy the same positions in both poses.
Show only one of `Deployed` and `Packed` at a time. The two groups
contain separate copies of the same hardware.

| Root plate pairs | Pairs checked per pose | Minimum gap in both poses |
| --- | ---: | ---: |
| Left and right at one hinge | 4 | 81.00 mm |
| Adjacent arms at 90° | 16 | 117.38 mm |
| Opposite arms at 180° | 8 | 255.00 mm |

The closest adjacent corners are at (127.5, 44.5) and (44.5, 127.5)
in plan. Each moving arm extends at most 73 mm sideways, including
the toe axle. This leaves at least 54.5 mm to an adjacent root plate.
The opposite arm stays at least 176 mm from that plate.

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
through FreeCAD MCP. It verifies the saved arm placements and checks
both paths below at 0.25° steps with a travel allowance between samples.
Each moving envelope stays inside its own 90° sector, so the arms can
be at different stages. Conservative moving-arm separation bounds
are 12.2 mm adjacent and 97.2 mm opposite. These bounds assume the
54 mm caster swivel radius and released pins. They exclude hands,
loose restraints and movement outside the described paths.

### Folding trial

![Guided path, one arm isolated](pedestal-guided.png)

Preferred compact path, one arm at a time. Support the isolated stand in
a cradle, remove the covers and controller and independently support or
remove the robot. Unload the wheel and pin. Support the diagonal before
withdrawing the tethered pin. Lift the rail while guiding the free end of
the brace upward and slightly outward. Keep fingers away from the ears,
mitre and hinges. Secure the brace to the rail and strap the rail upright
before releasing another arm. Reverse to deploy, seat each face and check
positive pin retention. Check all feet before removing the support.

The checked path starts with **12° of brace swing before raising the rail**.
This retains the previously tested motion. For
each degree of rail lift add 123/90° of relative brace swing, ending at
135°. This describes a possible path, not a synchronizing mechanism.
The wheel envelope temporarily reaches 617 mm radius. The most elevated
brace corner reaches Z744. Two people should trial this in a fixture.
Allow hand space, restrict access and prevent the rail falling.

![Separate swing and lift](pedestal-fold.png)

For separate movements swing the brace out to horizontal and support
it while raising the rail. It reaches about 921 mm radius before lifting.
Use a restraint between brace and rail. There is no built-in latch.
Both sequences require a stable cradle, never the center caster alone.

**Timing estimate only.** Per arm allow 10–20 seconds to unclip
and extract the pin, 15–25 seconds to guide and 10–15 seconds to
secure. Approximate total 2.5–4 minutes. Allow 4–6 minutes to
unfold, align, reinstall pins and verify the clips. Excludes handling
the robot, cradle, covers and controller and levelling. Time ten trials.

FreeCAD MCP checked the two paths at 1° lift intervals, the separate
135° swing in 1° increments, pin withdrawal against adjacent endpoint
states, 54 radius swivel cylinders, stock envelopes and endpoint
solid intersections. Check actual hardware heads, pin extraction,
clip access, straps, angular play and hand clearance on a prototype.

## Engineering assumptions and repeatability

Open `hw/pedestal.FCStd` in FreeCAD 1.0.2. Through FreeCAD MCP run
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
remains linked at Z1100–1110. Rolling floor is Z−81. The larger object count includes paired fastener groups and split cheek plates. Hidden original
assembly retained. For the separate ROS update, use the new deployed
placements and keep the removable objects separate from the frame mesh.

- Use [FAIRINO table 2.4-5](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/robot_brief_introduction.html)
  link masses totaling 20.91 kg and local centers. Repository V5 nominal
  d4 is 130 vs manual 102 mm. Maximum recorded TCP position difference
  was 2.096 mm. Use payload at TCP, symmetric base and centered wheel
  pads. Starting from the revision 5 estimate of 32.6 kg, the CAD
  volume change removes 0.501 kg of steel and restores 0.129 kg
  of aluminium at assumed densities of 7,850 and 2,700 kg/m³.
  Use 32.2 kg for screening until the stand is weighed.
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
- For 500 N vertical wheel reaction the ideal 45° brace components are
  500 × 345/275 = 627 N each. Resultant 887 N gives 5.65 MPa nominal
  double shear on a solid Ø10 pin, and 11.1 MPa bearing on two 4 mm
  cheeks. A central point load over 85 mm gives **192 MPa bending**
  vs 102 MPa if spread over 80 mm. The pin's actual yield, notch,
  wear, clearance and cycle ratings matter more than simple shear.
  The 130 mm overhang gives 6.57 MPa nominal rail bending. A gross
  35 × 4 tab taking 65% of the horizontal component gives 20 MPa
  in-plane bending at a 40 mm lever. Check local holes, fillets,
  out-of-plane loading, prying, bearing and slot tear-out separately.
- In that same 500 N case, assigning the entire vertical component to
  one seat angle pair gives 627 N per pair, 314 N each if shared
  equally or 408 N at 65% share. These are demands before prying
  and impact. No through-tie shares them. Check seat separation,
  vertical slip in the mast slots and retained preload after reversals
  in a restrained fixture. The angle capacity remains unverified.
- [Preload sensitivity](https://standards.nasa.gov/system/files/tmp/2025%20-01-05%20NASA-STD-5020B%20Final%20-Revalidated.pdf)
  uses F = T/(Kd). Hypothetical M8, 12 N·m and K = 0.15–0.25 produce
  6–10 kN per screw. With 65% retained, μ = 0.2 and 65/35 toe sharing,
  friction at minimum assumed preload is 780 N per fixing. The
  absolute sum of moment contributions about a toe cheek's three
  mounting screws is bounded by 36.02 N·m at 500 N. Unequal sharing
  and slip under yaw still need fixture measurements. This is not a
  tightening recommendation. The DSB plates are commercial static
  connectors repurposed as cheeks, without verified dynamic ratings.

### Release gates

Fixture one unloaded sector. Verify actual pivot travel and retention,
hand clearance, witness marks, play and preload after 100 folds. Check
slot slip, pivot sleeve fit, pin bending and load reversals under restraint.
Weigh and locate the actual tool, measure synchronized floor reactions,
base wrench and mast displacement under a qualified test plan including
stops. Compare pad limits, slip, lift and yaw against the actual floor.
Resolve restraint and [FAIRINO installation requirements](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/installation.html)
including five times robot weight and ten times axis-one torque before
approval. No physical, fatigue-life or FEM validation has been completed.
