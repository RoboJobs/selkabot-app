# Folding pedestal for the FR5 camera robot

Branch `feature/moveit2-integration` · 28 December 2026 · prototype geometry

| Deployed · 896 mm across the hinge plates | Packed · 582 mm across the wheels |
| --- | --- |
| ![Deployed pedestal](pedestal-deployed.png) | ![Folded pedestal](pedestal-packed.png) |

## Decision

Keep a short, permanently squared cross under the mast. Hinge each remaining
rail upward. Pin its diagonal to the mast and leave the other end permanently
hinged above the caster. One release per arm replaces repeated removal of
the diagonal screws. A removable diagonal was cheaper in part count but left
four loose parts and eight joints to remake. A hinge at the mast face would
put the folded diagonal inside the mast. The short fixed cross provides the
offset and ties opposite rails together.

**Do not run the robot on this concept yet.** CAD establishes nominal fit.
It does not establish fatigue life, stiffness, slip resistance or stability.
The design needs a supported folding trial and a load review before fabrication
for robot use. No ROS files or collision meshes change here.

## Reading the model

Open `hw/pedestal.FCStd`. Show one top-level configuration at a time.
The original assembly is retained as a hidden reference, including its
controller, covers and original links. The two new configurations use the
same linked mounting plate. Remove the controller and acrylic
covers before folding. Neither is a structural member. The transport view represents the pedestal
alone, with release pins withdrawn.

All dimensions are millimetres. The mast foot is the origin, +Z up. The
existing plate spans X ±90, Y ±85, Z 1100–1110. No plate machining was
changed. Check its robot bolt pattern, locating pins, thread engagement
and bracket clearance against the actual robot and plate before use.
For ROS, export only the deployed configuration. The rolling floor moves
to Z −81 (−1191 relative to the robot base). Recheck the actual levelled
height and use a swept caster envelope, including the levelling foot.
Do not export the hidden alternatives or assume the old collision boxes fit.

## Iterations and dimensions

1. The original 600 long rails ended near radius 640. Solid box proxies
   showed unequal elevations and offsets of several millimetres. The 45°
   braces ended around radius 430. Align four identical sectors and retain
   the existing 1100 mast length. The new sections show open grooves and
   hollow cells. Their walls and webs are schematic. Use the purchased
   extrusion drawing and section properties for machining, mass and FEM.
2. Place the QM4050F axes at radius 400 under each mitre and at the
   origin. The supplied STEP measures 71 high with four Ø6.5 holes on
   a 42 square. Fit 10 thick adapters. Keep the last 44 for the shoe,
   hinge and end margin. Each radial run is now 120 fixed + 284 moving,
   saving 196 per side or 784 overall. The outer brace plane is
   r + z = 470. Its seat spans r = 373.43–430 on the rail and
   z = 353.43–410 on the mast block. The long edge is 523.26.
3. Offset the lower hinge axes to (r,z) = (160,50) and (432,50).
   With the brace rotated 135° outward, its highest surface is about
   98.5. A 40-radius root axis at height 50 would put that surface
   at radius −8.5 after lifting. The chosen 160 radius puts it at
   111.5, outside the upper fork ending at 96. The folded rail sits
   farther out and its wheel faces outward.

## Joint design and purchasing list

| Qty | Item | Prototype detail |
|---:|---|---|
| 1 | 80 × 80 mast | Reuse 1100 length |
| 4 sets | 40 × 80 rails and braces | 120 + 284 square cuts, 523.26 long point to long point with opposing end seats. Reject stock with old holes in new bearing zones. |
| 5 | Q-master QM40(50) F | Supplied STEP. Twenty M6 mounting screws into tapped shoes, Ø6 nominal thread envelopes in CAD. Verify screw length and caster rating. |
| 8 | Wide 90° angles | One per face under the robot plate and one above each stub, four Ø9 clearances per angle. Match the actual M8 slot nuts. |
| 1 + 4 | Flat adapter plates | 10 thick cross sole spanning 380, plus four 100 × 80 shoes. Countersunk M8 to bottom slots. |
| 4 | Upper fork and stop | 20 × 80 × 126 block, two 6 thick ears, four M8 fixings. Machine or weld ears to block and finish bore together. |
| 4 | Tethered removable pins | Ø10 through 92 stack, Ø18 OD crush sleeve spanning 80. Select grip after adding thrust washers, retention and tolerance. |
| 8 pairs | Captive hinge pivots | Two opposed short shoulder pins per hinge, 6 thick inner and outer cheeks, 7 spacer behind outer cheek. Use retained ends. |
| 4 sets | Repeated flat parts | Each arm takes two heel, two root, two knee and two toe cheeks plus four spacers. Use one cutting layout for all quadrants. |

Start with [MISUMI series 8 brackets and fasteners](https://us.misumi-ec.com/pdf/fa/2019/2019_US_2786.pdf)
and [Ganter GN 113.12 ball-lock pins](https://www.ganternorm.com/en/products/Locking-pins-with-axial-lock/Locking-pins-with-axial-lock/GN-113.12-Ball-Lock-Pins-Pin-Stainless-Steel-AISI-630-L-Handle-Plastic).
These are sourcing families. Verify slot geometry, grip, fatigue rating,
head clearance and dimensions before ordering. The catalogue breaking
load is unsuitable as a working rating. Compare the price of retained
clevis pins with ball-lock pins for the four releases. Quote local
flat cutting, drilling and reaming separately. No cost quotes obtained.

The mast bears directly on the cross sole over the center caster. The
four stubs butt against the mast and share that plate, with the brackets
above. The rail bears on the last 30 of the sole and against its stub.
The upper block and the rail receive the two broad brace cuts. FreeCAD
measured about 2548 mm² of material on each schematic mitre before
subtracting the mating grooves. This is an upper bound on contact.
Check actual contact with marking blue, fit permanent hard shims on the
stops, then line-ream the closed joints. Reject a joint that requires the
release pin to pull the faces together. Fit adjustable draw latches if
preload is needed. A clearance pin by itself cannot maintain preload.

Compression can then pass through the seats. Reversal still loads the
pins, and yaw loads the cheeks and slot connections. Test for slip along
the slots and add fitted shear keys or through-bushed stops if needed.
Do not credit friction without measuring preload and slip. Threads,
ordinary fasteners, retainers, welds, running clearances, latches and
transport straps are omitted. Fork faces are nominally line-to-line.
The pin solids show axes and bearing lengths. Detail these interfaces
and check access before cutting metal.

## Supported folding trial

Isolate power and secure the unloaded pedestal in a stable cradle with
the outer wheels unloaded. Do not rely on the center caster or fold
with an unsupported robot. Remove covers and controller. Work on one
arm at a time. Support both parts, withdraw the orange upper pin, rotate
the diagonal out and down through 135° and restrain it to the rail in
the extended position. Its tip reaches radius 950. Allow additional
handling space. Raise the pair 90° at the inboard pivot and strap to
the mast. Keep hands clear of closing seats. Carry on a secured cart.

Reverse the path, seat each mitre, insert the pin and check positive
retention. Verify four loaded perimeter feet on a rigid floor and adjust
the center foot without unloading any corner. Inspect for rocking and
pin play before releasing the cradle. The center support makes load
sharing sensitive to floor error.

## Verification loop

Open the saved assembly in FreeCAD 1.0.2. Use FreeCAD MCP
`execute_code` to run the following with the repository as the working
directory or substitute the absolute path.

```python
from pathlib import Path
macro = Path("hw/folding_pedestal.FCMacro")
exec(macro.read_text(), {})
```

The macro reads the STEP beside the open document, checks geometry,
then replaces the two generated configurations in an undoable transaction.
Save after inspection. Keep changes to generated components in the macro.
The poses are static assemblies. To iterate, change the corresponding
dimensions in both the part definitions and test envelopes. Re-run the
sweep before comparing the compactness, contact marks and measured play.

- FreeCAD MCP found no positive-volume intersections in the detailed
  15° sample or the 3° envelope sample. The latter fills the grooves
  and uses a 54 radius caster cylinder. It omits the withdrawn pin and
  sleeve. Both test a representative arm against fixed parts and adjacent
  sectors at endpoints. This is a sampled check, with no continuous
  collision guarantee or check of unsupplied hardware. Reopening yielded
  116 deployed and 112 packed solids, five casters each, no invalid objects.
- First build one arm. Measure open and closed clearances, contact patches,
  retention and lash before and after 100 folding cycles. Apply reversing
  loads in a restrained fixture. Measure relative motion across the fork,
  foot and root, plus mast-tip deflection. Reject visible gaps, lost
  preload, permanent set or progressive movement. Revise the offending
  interface, repeat and log measured results with the CAD revision.
- Before a powered trial obtain the FR5 base wrench history for the worst
  reach, payload, acceleration and emergency stop, actual section data,
  mass and center of gravity, caster pad ratings and floor friction.
  Check the [FAIRINO installation requirements](https://fairino-doc-en.readthedocs.io/3.8.0/CobotsManual/installation.html)
  for the installed revision, including the specified foundation capacity
  of five times robot weight and ten times axis-one torque. Check vertical
  capacity, overturning and yaw separately.

### Stability screen

Assuming the four pads act directly below their axes, the weakest
distance to a support edge is 400/√2 = 282.8 mm. The center wheel
does not enlarge that polygon. A centered 60 kg example gives only
166.5 N·m of static restoring moment, equivalent to about 140 N
horizontal at the plate 1.191 m above the rolling floor. This is a
zero-margin example, not an allowable load. Subtract the projected
center-of-gravity offset from the lever arm and use actual pad locations.
Check lift, sliding, yaw and each reaction independently. Never multiply
a single-wheel rating by five to establish capacity.

If margins fail, use engineered floor restraints or increase the deployed
support radius and rerun the geometry checks. Stiffer brackets cannot
restore lost tipping margin. No FEM or physical load test has been run.
Use measured contact stiffness, real extrusion sections, unilateral pad
contacts, pin bearing and joint preload in the next analysis. A fully
fixed solid-box model would conceal the failure modes under investigation.
