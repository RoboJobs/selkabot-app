# FR5 folding pedestal, revision 3

Branch `feature/moveit2-integration` · 28 December 2026 · geometry prototype

**Keep the wheel centers at 550 mm. Hold powered operation pending measured
reactions, joint testing and a verified restraint plan.** The 900 mm option
in `24c778e` was a conservative footprint choice, never a measured minimum.
The first concept is preserved in `a157f67`.

| Operating pose | Transport pose |
| --- | --- |
| ![Four radial arms, fixed upper sockets](pedestal-deployed.png) | ![Arms folded against the mast](pedestal-packed.png) |
| 1,100 mm wheel pitch, 1,180 mm rail span | 572 mm across, 1,191 mm high including wheels |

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
| br2tl_land | 2.14 | 155 | 368 | 448 |
| br2tl_port | 2.05 | 170 | 403 | 485 |
| up_down_land | 1.68 | 155 | 259 | 309 |
| up_down_port | 1.83 | 120 | 333 | 382 |
| updownup_br2tl_port | 2.23 | 224 | 488 | 571 |
| updownup_land | 1.68 | 155 | 259 | 309 |
| updownup_port | 1.83 | 120 | 333 | 382 |

Radii are mm with a 34 kg stand and 20 ms derivative half-window.
Column maxima can occur at different times. Across all seven motions,
the effect of stretching the entire time history uniformly is as follows.

| Fraction of file speed | Worst R, 1 / 3 kg | Minimum required capacity of most loaded pad, 1 / 3 kg |
| --- | ---: | ---: |
| Static gravity only | 210 / 258 mm | 153 / 201 N |
| 50% | 255 / 311 mm | 184 / 238 N |
| 75% | 316 / 383 mm | 223 / 285 N |
| 90% | 395 / 460 mm | 285 / 339 N |
| 100% | 488 / 571 mm | 357 / 427 N |

At 3.164 s in the combined portrait shot the 3 kg model needs 571 mm
for equilibrium. It exceeds 550 for 50 ms. The peak support demand
corresponds to about 319 N·m summed absolute floor moment at 558 N.
The gravity contribution alone is 45 N·m at that instant. Signed vector
addition matters. Acceleration of the links high above the floor drives
the excursion. A short loss of contact does not predict a visible overturn.
Rocking, joint settling or a loose foot could all make noise. None can
be identified from the sound alone.

A 40 ms derivative half-window gives 483 / 564 mm and 42 ms outside
at 3 kg. A 28 kg stand gives 549 / 638 mm. Adding 5 kg centered low
to the nominal stand gives 447 / 525 mm but increases vertical loads.
A doubled-inertia sensitivity case gives 998 / 1170 mm. It does not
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

## What replaces the sliders

The old green blocks were supposed to use captive M8 bolts in T-nuts.
The CAD had clearance holes, no sliding bearings, no anti-binding
provision and no validated contact preload. The pins would still have
carried vertical force. Revision 3 deletes those slides.

- Four **fixed receivers** clamp against the mast. Each opposing pair
  is bridged by four Ø16 OD, Ø9 ID fitted tubes, 92 long, through the
  80 mast and seated 6 deep in each 12 plate. M8 ties preload the stack.
  X and Y rows are staggered at Z440/580 and 460/600. Fit and finish
  the tubes flush or slightly below the clamping shoulders. Proud tubes
  would prevent face contact. Check bore ligaments on the actual section.
- The vertical mitre bears on its seat in compression. FreeCAD gives
  2,216 mm² nominal profile material. At a 500 N wheel reaction the
  horizontal component is about 487 N, or 0.22 MPa averaged over that
  area if fully seated. Use marking blue, permanent shims and line-boring
  to establish repeatability. A clearance pin cannot preload the face.
- The vertical component goes through the Ø20 crush sleeve, Ø12 pull
  pin and both 6 mm ears into the receiver and tube bearing. Tension
  also depends on the pin. The side cheeks limit lateral travel only
  after 0.5 mm nominal side clearance closes. They cannot guarantee
  yaw stiffness. Check actual reversal play, welds and fretting.
- The 276 × 276 × 10 hub replaces the center shoe, tying all four
  stubs to the mast below the top angles. Its underside carries the
  fifth caster. The wide plate provides a second load path at each root.
  The pivot-to-slot interfaces still rely on preload. No credit for
  perfect friction, pin rigidity or bolt-free torque transmission.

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

| Rail lift | 0° | 15° | 30° | 45° | 60° | 75° | 90° |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Brace pin radius | 82 | 118 | 139 | 148 | 148 | 142 | 135 |
| Brace pin Z | 498 | 633 | 750 | 844 | 911 | 947 | 950 |

The sample path rotates the brace clockwise relative to the rail by
1.5 times the rail lift. There is no physical synchronizer. Two people
should trial the path on a restrained sector first. A full-swivel caster
envelope reaches 616 mm temporarily. Reserve hand space beyond that.

![Alternate two-step path, one arm isolated](pedestal-fold.png)

For independent movements swing the diagonal out 135° onto the 10 mm
travel pad, restrain it, then lift the pair 90°. Allow about 1.18 m radial
clearance plus hand space. The caster **stays** on the rail. Neither
method permits freestanding transport on the center wheel.

**Estimated time, unmeasured.** For a supported stand allow 5–10 s
to release, 15–25 s to guide and 10–15 s to secure per arm. Four arms
take 2–3.5 min. Allow 3–5 min to unfold, align and check locks.
Cradle placement, robot handling, accessories, cable management and
levelling are additional. Time ten complete physical cycles before
planning staffing or promising setup time.

FreeCAD MCP checked both paths at 1° rail increments, separate 1° brace
steps on the two-step path, filled stock envelopes, 54 mm caster swivel
radius, withdrawal space against both adjacent endpoint states, and
deployed and packed solid intersections. The compact path peaks at
Z1016.4 on the brace. The simplified pivot back plates have 2 mm clearance
at 90°. Check actual hinge internals, fastener heads, retaining cables,
hand access, tolerances, pivot friction and caster adjustment in hardware.

## Korea purchasing estimate

One complete new stand, including robot plate and five casters, excluding
robot, electronics, covers, cradle, shipping, duties and VAT. Rounded
planning exchange rate ₩1,450/USD, not a live FX quote. Low and high
allowances are budgeting assumptions where bids are missing.

| Item | Quantity / basis | KRW thousands |
| --- | --- | ---: |
| [Ajin 8080](https://e-ajin.com/front/php/category.php?cate_no=24&sort_method=4) | 1.1 m at ₩5,200 per 100 mm | 57.2 |
| [Ajin 4080](https://e-ajin.com/product/4080%EC%A4%91%EB%9F%89100mm/38/) | 5 m with waste at ₩3,790 per 100 mm | 189.5 |
| [QM 40(50) F](https://www.imarket.co.kr/mobile/p/1038597715) | 5 at ₩11,700 | 58.5 |
| [FATH via TME US](https://www.tme.com/us/en-us/details/fa-093g40an/accessories-for-profiles/fath/093g40an/) | 16 × $17.29 at 10+, $276.64 | 401.1 |
| Four finished receivers | allowance, includes ears and welding | 160–320 |
| Hub, four shoes, top plate, profile machining | allowance | 150–300 |
| Four retained pins and four bushes | allowance | 80–180 |
| Eight angles, eight fitted ties, inserts and fasteners | allowance | 140–260 |
| Travel pads, webbing and tethers | allowance | 30–60 |
| **Materials and outsourced work** | | **1,266–1,826** |
| Assembly labor | 4–8 hours at assumed ₩40,000/h | 160–320 |
| **Built stand** | before qualification | **1,426–2,146** |

Reusing only the mast and wheels saves about ₩116,000. Reuse of other
parts depends on holes and damage. Per arm cut 115 and 375 straight,
plus one 637.7 long-point diagonal with a 45° end. Do not assume an old
600 blank can supply the diagonal. Confirm actual face, alloy, slot and
core geometry before substituting local stock.

[FATH 093G40AN](https://www.fath24.com/en/Pivot-Joint-40/093G40AN)
has a [40 square face, 30 mm offset and Ø8.5 bore](https://www.fath24.com/media/4e/68/7b/1798345126/093g40an_p_2d.jpg).
TME US listed $22.88 singles and $17.29 in quantity. The old 24 would
cost $414.96. FATH lists worldwide delivery and pack quantity ten. TME
listed individual ordering. Neither establishes Korean shelf stock.
Confirm delivery and obtain allowable reversing loads and fatigue data.

- [Tuli A1150](https://www.tuli-shop.com/pivot-joint-40x40) was €13.79
  ex tax, 40 square, slot 10, M8. Check offset, 90° travel and ratings.
- [Bulkman HD0035-4040](https://bulkman3d.com/product/hd0035-1/)
  was $3.85 each, $61.60 for 16. Its 39.5 × 39.5 × 57 envelope and
  M5 fixing differ. Do not buy as a direct substitute.
- Price one sample pair before a production purchase. Two pivots per
  axis spread yaw load. Replacing them with one without evidence would
  reintroduce an unverified moment connection.

The deployed count increased from 62 to 80 CAD components. The new count
includes eight tie shanks, eight structural tubes, four sleeves and four
travel pads. Ordinary screws, nuts, heads and straps remain incomplete.
This is a trade for positive location. The receivers and hub are custom
work, so commercial pivots alone do not make this an all-stock design.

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

Reopening verified 80 / 76 components and five casters each. The plate
remains linked at Z1100–1110. Rolling floor is Z−81. Hidden original
assembly retained. Export only Deployed if updating ROS separately.

- Use [FAIRINO table 2.4-5](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/robot_brief_introduction.html)
  link masses totaling 20.91 kg and local centers. Repository V5 nominal
  d4 is 130 vs manual 102 mm. Maximum recorded TCP position difference
  was 2.096 mm. Use payload at TCP, symmetric base and centered wheel
  pads. Stand budget about 5 kg mast, 13 kg other extrusion, 4.9 kg
  pivots, 2 kg wheels and 9 kg plates, ties and hardware. Weigh it.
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
  500 × 365/375 = 487 N each. Resultant 688 N gives about 3 MPa in
  double shear on a solid Ø12 section. A point load over an 87 mm pin
  span could produce 88 MPa bending. Verify the pin's actual net section.
  The 40 mm rail overhang gives 2.02 MPa nominal bending. Check combined
  lateral forces and slot tear-out separately.
- [Preload sensitivity](https://standards.nasa.gov/system/files/tmp/2025%20-01-05%20NASA-STD-5020B%20Final%20-Revalidated.pdf)
  uses F = T/(Kd). Hypothetical M8, 12 N·m and K = 0.15–0.25 produce
  6–10 kN per screw. With 65% retained, μ = 0.2 and 65/35 toe sharing,
  the worst calculated friction margin is 2.47. This excludes yaw,
  prying and loosening. It is not a torque specification.

### Release gates

Fixture one unloaded sector. Verify actual pivot travel and retention,
hand clearance, witness marks, play and preload after 100 folds. Check
slot slip, tube fit, pin bending and load reversals under restraint.
Weigh and locate the actual tool, measure synchronized floor reactions,
base wrench and mast displacement under a qualified test plan including
stops. Compare pad limits, slip, lift and yaw against the actual floor.
Resolve restraint and [FAIRINO installation requirements](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/installation.html)
including five times robot weight and ten times axis-one torque before
approval. No physical, fatigue-life or FEM validation has been completed.
