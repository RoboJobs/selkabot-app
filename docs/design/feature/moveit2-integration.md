# Folding pedestal for the FR5 camera robot

Branch `feature/moveit2-integration` · 28 December 2026 · revision 2

**Prototype only. Hold powered trials.** The larger base passes the nominal
point-mass tipping calculation. A doubled-inertia sensitivity case tips.
Pad reactions, pivot endurance, floor restraint and emergency stops remain
unqualified. See [motion results](pedestal-loads.csv).

| Deployed, 1,800 mm between wheel axes | Packed, 542 mm across |
| --- | --- |
| ![Operating layout](pedestal-deployed.png) | ![Transport layout](pedestal-packed.png) |

## What changed

- Commit `a157f67` preserves the first prototype. Its short rails and
  400 mm support radius folded to 582 mm but required many different
  machined cheeks, shims, axles, forks and stops.
- An intermediate idea used eight [Sugatsune folding shelf brackets](https://global.sugatsune.com/global/en/tech/products/20995_t?category=100707).
  Their lever belongs under a shelf. The pedestal would invert them.
  Reject this orientation. The 20.691 kg conceptual stand also needed
  647 mm support radius at 1 kg payload in the worst recorded motion.
- Revision 2 uses three pairs of identical commercial pivots per arm,
  square cuts and a sliding upper attachment. The brace never detaches.
  Two cross-pins locate all four slides. The deployed CAD component count
  drops from 116 to 62 (47%). Count each purchased assembly once and
  exclude ordinary fastening hardware in both revisions.
- Moving the wheel to 900 mm deliberately separates it from the diagonal
  foot. The intervening rail carries load. Only 40 mm remains beyond the
  wheel axis for its shoe. With a 420 mm brace foot, 400 N at the caster
  produced 19.4 MPa nominal rail bending and 973 N slot shear. Moving
  the foot to 510 mm cuts these to 15.8 MPa and 749 N while preserving
  crown clearance. This changes the footprint substantially. Allow
  1,908 mm across full caster swivel and separate clearance for people.
  If the room cannot accommodate this, evaluate an anchored shorter stand.

## Parts and interfaces

| Quantity | Item | Details in mm |
| ---: | --- | --- |
| 1 + 1 | Mast and existing plate | 80 × 80 × 1100, plate 180 × 170 × 10 still linked |
| 16 | 40 × 80 extrusions | Four each of 100 stub, 740 rail, 505.685 diagonal, 200 slider. Square ends. Match-drill after trial assembly. |
| 24 | [FATH 093G40AN](https://www.fath24.com/en/Pivot-Joint-40/093G40AN) | Two per axis on the 40 pitch. [Drawing](https://www.fath24.com/media/4e/68/7b/1798345126/093g40an_p_2d.jpg) shows 30 axis offset and Ø8.5 fixing. Verify side access, adjacent pivot clearance and dynamic capacity with supplier. |
| 8 | Wide M8 angles | Four under crown and four atop stubs. [MISUMI series 8](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2786.pdf) selection pending load and plate hole confirmation. |
| 2 | Retained Ø10 through pins | 160 stack, Ø10.2 provisional bore, X at Z515 and Y at Z535. Select grip and retainer for actual stack. [Ganter family](https://www.ganternorm.com/en/products/product-family/Stainless-Steel-Quality-Class-1/GN-113.12-Ball-Lock-Pins-Pin-Stainless-Steel-AISI-630-L-Handle-Plastic) is a sourcing lead, length unconfirmed. |
| 5 + 5 | QM4050F and one repeated adapter design | 80 × 80 × 10. Four M8 flush holes on 40 square. Turn caster 45° and tap four M6 on 42 square. STEP has Ø6.5 clearances. |

The caster shoe is the only new standalone custom plate design. A standard
40 mm grid does not match 42 mm. The mast and sliders still require drilling.
Use supplier machining for end threads and access holes. Resolve M8 end
fixings in Ø10.5 profile bores with approved inserts. FATH's Ø10.2 bush
is not a verified fit. Quote the pivots in quantity before claiming savings.

Allow 48 pivot mount screws, 32 angle screws, 16 captive slide screws,
20 shoe screws and 20 caster screws, plus mating nuts/inserts. Verify
lengths, tool paths and slot pullout. These fasteners and the retaining
mechanisms are omitted. Specify a second lower connection at each stub
(e.g. internal double anchor) before building. The drawn upper angle
alone cannot be credited for reversed root load. The center caster bears
directly through its shoe. Outer loads go through the rail, paired pivot
bearings, diagonal, slide and mast. Pins resist slide migration by bearing.
Toe mounts still depend on clamp friction along the slots.

## Folding and CAD checks

Remove the nonstructural covers and controller. Support the isolated,
unloaded stand in a cradle before withdrawing either pin. Each pin frees
two opposite arms. Restrain both. Loosen the captive slide screws, raise
one rail at a time, let the upper carriage travel freely and strap each
rail upright. Keep hands out of pinch points. Reverse to deploy, check
full pin engagement, retighten and inspect all slides. Never balance the
folded unit on the single caster.

The root axis is at (radius, Z) = (170, 20). The toe starts at (510, 70).
The top pivot moves from (110, 470) to (110, 925.60). At each degree
of lift the macro solves the upper height from fixed pin distance
400√2. Filled profiles, the mast, angles, shoes and 54 mm caster sweep
cylinders showed no overlap. Minimum sampled brace-to-rail gap was
10.53 mm. Simplified pivot geometry, cross-pins and adjacent arms were
checked at applicable endpoints. This does not validate continuous
motion, pin withdrawal or hardware clearance. Verify sliding fit at the
mast corners and the 89° folded joint with actual components.

FreeCAD 1.0.2 reopened both poses without invalid objects, 62 components
deployed and 60 packed with pins removed. For ROS use only Deployed,
Z1110 at the plate and Z−81 at the nominal rolling floor. Recheck
levelled height. The original assembly stays hidden. No ROS edits.

## Structural and stability screen

The [FAIRINO dynamics table 2.4-5](https://fairino-doc-en.readthedocs.io/3.9.9/CobotsManual/robot_brief_introduction.html)
supplies six point masses totaling 20.91 kg and local centers. Use
nominal repository V5 DH dimensions including d4 = 130 mm, where the
manual lists 102. Maximum TCP position mismatch against 14,817 samples
was 2.096 mm. This checks geometry only. The camera mass at the configured
TCP is a sensitivity assumption. Stand estimate 32.04 kg includes 150 g
per pivot and 2 kg combined allowance for crown, angles and hardware.
Weigh the actual assembly.

For each link use gravity plus central second differences of center
position, then sum forces and moments about the plate and floor. The
20 ms half-window omits 20 ms per end. A 40 ms check gave 501 and
584 mm peak radius. Zero window means gravity alone. No spin inertia,
flexible dynamics, contact impacts or actual stop records are included.

| Peak over seven motions, 20 ms | 1 kg | 3 kg |
| --- | ---: | ---: |
| Gravity-only required radius, mm | 218 | 267 |
| Dynamic required radius, mm | 507 | 591 |
| Radius ignoring 5.6 kg hardware allowance, mm | 567 | 658 |
| Doubled inertial terms, mm | 1037 | 1213 |
| Horizontal force, N | 111 | 139 |
| Plate bending / yaw, N·m | 112 / 28 | 139 / 35 |
| Mast foot bending, N·m | 195 | 235 |
| Ideal fixed mast deflection bound, mm | 1.06 | 1.34 |
| Highest equal-spring perimeter reaction, N | 240 | 268 |
| Equilibrium upper bound on one pad, N | 372 | 407 |

The diamond requires R ≥ (|Mx| + |My|)/N at floor level. Worst case
was updownup_br2tl_port around 4.71 s. Available/demand is 1.52 at
3 kg. Doubling inertia is a sensitivity case, not a predicted emergency
stop. Horizontal friction alone needs μ ≥ 0.253 there. The combined
index adds |yaw|/R to horizontal force before division by N. It cannot
certify yaw resistance with unequal reactions.

With equal perimeter springs the extreme forces are N/4 ± max(|Mx|,
|My|)/(2R) before lift-off. The lightest foot falls to 7 N at 3 kg.
Assigning 20% to center predicts a negative 21 N, indicating loss of
contact. Without known stiffness a single foot could take up to
(N + max(|Mx|,|My|)/R)/2. The supplied QM40 photo lists 35 kg each
(343 N) and 100 kg per four. The upper bound exceeds 343 N. Verify the
exact variant and pad rating and instrument all five reactions.

### Local load, preload and fatigue

Use E = 69 GPa and [HFS8-8080](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2770.pdf)
I = 1,291,000 mm⁴, 4.57 kg/m and [HFS8-4080](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2768.pdf)
weak I = 198,000 mm⁴, 3 kg/m. CAD grooves are schematic. Confirm actual
stock. Mast displacement uses FL³/(3EI) + ML²/(2EI) with plate bending
and L = 1100. It excludes joints and base compliance.

- At a 410 N vertical wheel reaction, moment balance around the hinge
  gives each component of brace force as 410 × 730/390 = 767 N. Total
  axial load is 1085 N. The last 390 mm of rail sees 160 N·m, 16.2 MPa
  and 0.59 mm flex relative to its tangent. One Ø10 pin section in
  single shear sees 9.8 MPa and one assumed 3 mm wall sees 25.6 MPa
  bearing. Check pin bending across voids, tear-out, local slot yielding,
  pivot housing loads and fatigue at the drilled sections separately.
- [Torque-preload model](https://standards.nasa.gov/system/files/tmp/2025%20-01-05%20NASA-STD-5020B%20Final%20-Revalidated.pdf)
  F = T/(Kd). A hypothetical 12 N·m on M8 at K = 0.15–0.25 gives
  6–10 kN initial, 164–273 MPa over 36.6 mm². This is **not an
  installation torque**. With 65% retained, μ = 0.20 and worst K,
  the toe pair has 1560 N friction capacity, ratio 2.03. A 65/35
  split gives 1.56 on the loaded side. Halving friction drops that
  below unity. Test a positive stop if slip occurs. Check inserts,
  slot lips, prying and yaw before assigning any torque.
- With an assumed 0.2 joint stiffness fraction and cyclic opening
  force 0–767 N across two equally loaded M8 screws, nominal alternating
  stress is 1.05 MPa while clamped. This excludes bending and thread
  concentration. Nominal mast bending range reaches 17.43 MPa.
  Rainflow counting of the four corner histories, with residual half
  cycles and a trial slope 3, gives 15.25 equivalent cycles at 10 MPa
  range per seven-motion set at 3 kg, summing each motion's worst
  corner. At 10,000 sets that is about 152,500 equivalent cycles,
  excluding transitions. No life claim without duty cycle, actual
  material/detail S–N data, mean stress correction and measured stresses.

### Next iteration

1. Open `hw/pedestal.FCStd` in FreeCAD. Through FreeCAD MCP execute
   the following. The geometry macro replaces only generated groups in
   an undoable transaction. Inspect before saving. The second macro
   rewrites the CSV. Keep both sets of geometry and mass constants in
   sync when changing the design.
   ```python
   from pathlib import Path
   folder = Path(App.getDocument("pedestal").FileName).parent
   for name in ("folding_pedestal.FCMacro", "pedestal_loads.FCMacro"):
       exec((folder / name).read_text(), {})
   ```
2. Fixture one sector and measure slide play, pin fit, clamp loss and
   reversing deflection before and after 100 folds. Reject binding,
   permanent deformation, migration or loss of retention. Fit actual
   vendor hardware and repeat the clearance sweep.
3. Obtain the measured mass distribution, base wrench including stops,
   supplier allowables and load-cell reactions. Resolve anchoring and
   verify [FAIRINO foundation requirements](https://fairino-doc-en.readthedocs.io/3.8.0/CobotsManual/installation.html)
   including five times robot weight and ten times axis-one torque.
   Confirm against the installed revision. Motion yaw is not rated
   axis-one torque. No FEM, proof test or powered run was performed.
