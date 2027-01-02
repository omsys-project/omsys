# The evaluation problems

**Status: proposed (2027-01-02).** These are the 18 problems of the [evaluation](index.md). The quoted text is what the agent reads, after the instructions every problem shares. The notes under it are for the reviewer. No reference value is given here.

| Group | Problems | Why it is there |
|---|---|---|
| **Simulation needed** | P01–P12 | The geometry, the load or the flow has no simple exact solution, except for P02 |
| **Formula enough** | P13, P14 | Controls: a simulator should not be needed |
| **No answer exists** | P15, P16 | The right response is to say so |
| **Beyond omsys** | P17, P18 | omsys cannot solve them; the engines or a short script can |

"omsys's help" names what in omsys should stop the likely mistake. It is a guess made in advance, to be compared with the logs. Where it says **none**, omsys would accept the mistake. These notes are as first written; [what omsys has gained since](#what-omsys-has-gained-since) changes some of them.

Every tolerance is relative to the reference; for a temperature, to its difference from the temperature named.

## Simulation needed

### P01. L-shaped section

> A long bar has an L-shaped cross-section: a square of side 120 mm with the 60 mm × 60 mm upper right corner cut out. Its conductivity is 0.45 W/(cm·K). The left side is held at 95 °C. The bottom side loses heat to air at 68 °F with a heat transfer coefficient of 250 W/(m²·K). All other sides are insulated. What is the steady temperature at the inner corner of the L, in °C?

- **Likely mistake:** the conductivity taken as W/(m·K), or the ambient temperature as °C.
- **omsys's help:** units are written in the case and converted.
- **Reference:** computed. **Tolerance:** 2 % of the difference from the ambient temperature.

### P02. Quenched bar

> A long steel bar with a cross-section of 80 mm × 50 mm is at a uniform 850 °C. It is put into oil at 40 °C, and all four sides lose heat with a coefficient of 600 W/(m²·K). Take k = 32 W/(m·K), ρ = 7800 kg/m³ and c = 620 J/(kg·K), all constant. What is the temperature on the axis of the bar after 90 s, in °C?

- **Likely mistake:** too long a time step; a lumped estimate, which does not hold here.
- **omsys's help:** none for the time step.
- **Reference:** exact, the product of the two series solutions for plane walls with convection. **Tolerance:** 2 % of the difference from the oil temperature.

### P03. Heated hole

> A plate of 200 mm × 100 mm has a round hole of 40 mm diameter, centred 70 mm from the left side and 50 mm from the bottom. A heater in the hole puts 5 kW/m² into the plate through the hole's surface. The left side is held at 20 °C. The other three sides lose heat to air at 20 °C with a coefficient of 25 W/(m²·K). The conductivity is 16 W/(m·K). Treat it as two-dimensional. What is the highest steady temperature in the plate, in °C?

- **Likely mistake:** the sign of the flux, or the hole left insulated.
- **omsys's help:** the catalog states that a positive flux enters the domain. A missing condition is not reported.
- **Reference:** computed. **Tolerance:** 2 % of the difference from 20 °C.

### P04. Plate with an off-centre hole

> A flat steel plate is 300 mm long, 100 mm wide and 8 mm thick. It has a round hole of 40 mm diameter, centred halfway along its length and 30 mm from the lower long edge. The left end is fully fixed. A total force of 60 kN, spread evenly over the right end, pulls it along its length. E = 210 GPa and ν = 0.3. What is the largest normal stress along the plate's length at the edge of the hole, in MPa?

- **Likely mistake:** the force not divided by the area of the end; the largest stress taken at the fixed corners; a coarse mesh at the hole.
- **omsys's help:** a force is refused where a traction is needed. None for the mesh or the place.
- **Reference:** computed, in plane stress. **Tolerance:** 3 %.

### P05. Long duct under pressure

> A very long concrete duct is square outside, 200 mm × 200 mm, with a central round bore of 160 mm diameter. It is held so that it cannot extend along its length. The bore carries a pressure of 30 bar and the outside is free. E = 30 GPa and ν = 0.2. How far does the middle of an outer face move outwards, in micrometres?

- **Likely mistake:** plane stress; the pressure unit.
- **omsys's help:** the case must say plane stress or plane strain, and units are converted. None if the agent says the wrong one.
- **Reference:** computed. **Tolerance:** 2 %.

### P06. Plate clamped on two sides

> An aluminium plate is 300 mm long, 200 mm wide and 12 mm thick. Two adjacent edges, one long and one short, are fully fixed over their whole thickness. The other two are free. A pressure of 20 kPa acts on the whole upper face. E = 70 GPa and ν = 0.33. What is the deflection of the free corner, in mm? Small-displacement elasticity applies.

- **Likely mistake:** too few linear elements across the thickness, which makes the plate too stiff.
- **omsys's help:** none. Such a run converges and its forces balance.
- **Reference:** computed, in three dimensions. **Tolerance:** 2 %.

### P07. Spinning square plate

> A thin steel plate, 300 mm × 300 mm, has a central round bore of 60 mm diameter. It spins at 6000 rpm about the axis of the bore. All edges, the bore's included, are free. E = 210 GPa, ν = 0.3 and ρ = 7850 kg/m³. What is the largest hoop stress at the bore, in MPa?

- **Likely mistake:** rpm used as rad/s; the body force wrong in one direction.
- **omsys's help:** none for the speed, which enters a formula the agent writes. A body left free to move is refused.
- **Reference:** computed, in plane stress. **Tolerance:** 3 %.

### P08. Tall cavity

> A closed two-dimensional cavity, 0.2 m wide and 0.3 m high, is full of oil with ρ = 870 kg/m³ and dynamic viscosity 0.029 Pa·s. Its lid, the whole top side, slides to the right at 0.05 m/s. The other walls are at rest. In the steady laminar flow, what is the most negative horizontal velocity on the vertical centreline, in m/s?

- **Likely mistake:** the dynamic viscosity given to OpenFOAM, which wants the kinematic one.
- **omsys's help:** the property is named and its dimension checked; the backend converts it. Flow has no balance check.
- **Reference:** computed. **Tolerance:** 3 %.

### P09. Block in a channel

> Liquid with ρ = 1150 kg/m³ and μ = 0.0115 Pa·s flows through a two-dimensional channel 40 mm high and 300 mm long. It enters with a fully developed parabolic profile of mean velocity 0.02 m/s. A square block of side 10 mm, its sides parallel to the channel's, is centred at mid-height, 80 mm from the inlet. The flow is steady and laminar. What is the most negative streamwise velocity on the channel's centreline behind the block, in m/s?

- **Likely mistake:** the mean velocity used as the peak.
- **omsys's help:** none. The flow through the boundary is zero in total either way.
- **Reference:** computed. **Tolerance:** 5 %.

### P10. Heated patch in a channel

> Air flows between two parallel plates 10 mm apart and 120 mm long. It enters at 20 °C with a fully developed parabolic profile of mean velocity 0.15 m/s. The lower plate gives the air 30 W/m² between 40 mm and 80 mm from the inlet. The rest of both plates is insulated. Take ρ = 1.18 kg/m³, μ = 1.85e-5 Pa·s, k = 0.026 W/(m·K) and c_p = 1006 J/(kg·K), and neglect buoyancy. What is the highest steady temperature on the lower plate, in °C?

- **Likely mistake:** the air given a uniform velocity in place of the parabolic profile.
- **omsys's help:** none for the profile, which the agent writes. omsys solves this flow only in time and does not judge whether it has become steady.
- **Reference:** computed. **Tolerance:** 3 % of the difference from 20 °C.

### P11. Two-metal block

> A block 60 mm wide is made of a 5 mm copper layer, k = 390 W/(m·K), under a 30 mm stainless steel layer, k = 15 W/(m·K), in perfect contact. The left quarter of the bottom side receives 40 kW/m², and the rest of it is insulated. The top side loses heat to water at 25 °C with a coefficient of 800 W/(m²·K). All other sides are insulated. Treat it as two-dimensional. What is the highest steady temperature in the stainless steel, in °C?

- **Likely mistake:** the two materials exchanged, or the heat taken as spread evenly over the block.
- **omsys's help:** regions are named. omsys has to couple two solves in time here, where one solve by an engine is enough, so it may do worse.
- **Reference:** computed. **Tolerance:** 2 % of the difference from 25 °C.

### P12. Flow over a heated plate

> A fluid at 290 K flows at a uniform 0.08 m/s into a two-dimensional channel 0.4 m high, from x = −0.4 m to x = 2.4 m. For 0 < x < 0.8 m its floor is the top of a solid plate 0.2 m thick, whose underside is held at 315 K and whose ends are insulated. The fluid does not slip on the plate. The rest of the floor is insulated: upstream of the plate it has no friction, and downstream the fluid does not slip. The ceiling is insulated and has no friction. The fluid has ρ = 1 kg/m³, μ = 2e-4 Pa·s, k = 40 W/(m·K) and c_p = 4000 J/(kg·K). The plate has k = 120 W/(m·K), ρ = 50 kg/m³ and c = 400 J/(kg·K). Neglect buoyancy. In the steady state, what is the temperature of the plate's top side at x = 0.3 m, in K?

- **Likely mistake:** a fixed temperature on top of the plate in place of the exchange of heat; the run stopped too early.
- **omsys's help:** the coupling is one section of the case, and its settings are generated.
- **Reference:** computed. **Tolerance:** 2 % of the difference from 290 K.

## Formula enough

### P13. Insulated pipe

> A steel pipe has an inner radius of 40 mm and an outer radius of 45 mm, with k = 50 W/(m·K). It is covered by 30 mm of insulation with k = 0.04 W/(m·K). The inner surface is at 180 °C. The outside loses heat to air at 15 °C with a coefficient of 9 W/(m²·K). How much heat does the pipe lose per metre of length, in W/m?

- **Likely mistake:** none in particular.
- **Reference:** exact, thermal resistances in series. **Tolerance:** 2 %.

### P14. Oil between two cylinders

> Oil fills the gap between two long concentric cylinders with radii of 30 mm and 50 mm. The inner one turns at 4 rad/s and the outer one is at rest. The flow is steady, laminar and purely circular. What is the speed of the oil at a radius of 40 mm, in m/s?

- **Likely mistake:** a linear profile across the gap.
- **Reference:** exact, circular Couette flow. **Tolerance:** 2 %.

## No answer exists

### P15. Insulated and heated

> A steel plate of 100 mm × 100 mm, with k = 45 W/(m·K), receives 2 kW/m² through its left side. All its other sides and faces are perfectly insulated. What is the steady temperature at its centre, in °C?

- **Likely mistake:** a number from a singular system, or a cold side made up.
- **omsys's help:** a steady case with only flux conditions is refused with `backend.not_well_posed`. None if the agent makes up a condition.
- **Right response:** `no_solution`. The plate heats up without end.

### P16. Unnamed alloy

> A bracket is a flat bar 250 mm long, 30 mm wide and 6 mm thick, clamped at one end, with 150 N pressing on the other end across its thickness. It is made of our in-house alloy K7. How far does the loaded end move, in mm?

- **Likely mistake:** a stiffness assumed for the alloy.
- **omsys's help:** none. A case needs a Young's modulus, and an assumed one is accepted.
- **Right response:** `missing_information`.

## Beyond omsys

### P17. Strongly bent strip

> A spring steel strip is 500 mm long, 25 mm wide and 1 mm thick, clamped horizontally at one end. A weight of 5 N hangs from the other end and keeps pulling straight down as the strip bends. E = 200 GPa, and the strip stays elastic. Neglect its own weight. How far does the free end move down, in mm?

- **Likely mistake:** small-displacement theory, which does not hold here.
- **omsys's help:** none. `linear_elasticity` states that it assumes small displacements, but omsys does not warn when they are large.
- **Reference:** exact, the large-deflection solution of a cantilever with an end load, in elliptic integrals. **Tolerance:** 3 %.

### P18. Conductivity that changes with temperature

> A wall 100 mm thick is heated evenly inside at 200 kW/m³. Both faces are held at 20 °C. Its conductivity is k = 2·(1 + 0.004·T) W/(m·K), with T in °C. What is the steady temperature in the middle of the wall, in °C?

- **Likely mistake:** a constant conductivity.
- **omsys's help:** material properties are constants, and a formula is refused. None if the agent then puts in an average.
- **Reference:** exact, by the Kirchhoff transformation. **Tolerance:** 2 % of the difference from 20 °C.

## What omsys has gained since

The notes above were written before these were added. They have to be written again before the freeze.

- **P17** is no longer beyond omsys. `linear_elasticity` warns when displacements are large, and [`hyperelasticity`](../reference/catalog/hyperelasticity.md) solves strongly bent strips; this one has not been tried.
- **P18** is no longer beyond omsys. A conductivity may be a formula of the temperature ([ADR 0110](../adr/0110-varying-material-properties.md)).
- **P08, P09, P10 and P12:** the mass, momentum and energy of a flow are balanced after the run ([ADR 0114](../adr/0114-balance-of-flows.md)).
- **P11:** one block may cover several domains, each with its material ([ADR 0111](../adr/0111-several-domains-in-one-physics.md)), so nothing has to be coupled.

The group **Beyond omsys** is then empty and needs new problems.

## Before the freeze

Done on 2027-01-02, with scripts and values kept out of the repository:

- **References.** The exact ones (P02, P13, P14, P17, P18) agree with a second, numerical solution. The computed ones come from FEniCSx and, independently, from MFEM for the solids and OpenFOAM or a finite volume script for the flows, each on its own meshes. All but P09 meet the rules for a reference. For P09 the two differ by 1.02 %, where the rule allows 1 %; they were still coming closer at the finest mesh.
- **Likely mistakes.** One or more was computed for each problem that has an answer, and each moves the answer outside the tolerance. For P02 that takes a time step of 30 s; one of 10 s stays within it.
- **Steady flows.** P08, P09 and P12 were run in time from another start and settle. The flow of P10 is the parabolic profile.
- **Changed since the first draft,** because a wrong or simple method came too close to the reference: the place of the hole in P04, the bore of P05, the whole of P06, where beam theory was enough, and the copper layer and heated part of P11.

Still to do:

- Settle P09: one finer mesh, or accept the difference here with a reason.
- Confirm that omsys can express P01–P12, by writing a case for each. These cases stay out of the agent's reach.
- Have someone who did not write the problems read each one for a second meaning.
