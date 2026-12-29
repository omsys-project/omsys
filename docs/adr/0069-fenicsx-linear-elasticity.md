# 0069. Linear elasticity in the FEniCSx backend

- Status: Accepted
- Date: 2026-12-15
- Amended by: [0082](0082-supports-checked-on-the-mesh.md) (rigid rotations are detected, by the core)
- Refines: [0057](0057-fenicsx-backend.md), [0066](0066-linear-elasticity.md)

## Context

[0066](0066-linear-elasticity.md) added the `linear_elasticity` catalog entry: static, small-strain, isotropic elasticity in 2D (plane stress or plane strain) and 3D, with displacement, traction and pressure conditions and the result fields `displacement`, `stress` and `von_mises_stress`. Milestone task M2-4 makes the FEniCSx backend ([0057](0057-fenicsx-backend.md)) solve it. The catalog fixes the equations; this record fixes how the backend discretises them and writes their results.

## Decision

- **Space.** A vector Lagrange space of the mesh's geometric order, with as many components as the mesh has dimensions.
- **Material.** λ = Eν / ((1 + ν)(1 − 2ν)) and μ = E / (2(1 + ν)). In plane stress λ is replaced by 2λμ / (λ + 2μ).
- **Weak form.** ∫ σ(u) : ε(v) dx = ∫ f · v dx + Σ ∫ t · v ds − Σ ∫ p n · v ds, over the traction and pressure boundaries.
- **Displacement conditions.** Each component given is a Dirichlet condition on that component's subspace alone, so a single component makes a roller. An expression is interpolated into the component's collapsed space; one that folds to a constant is a constant.
- **Well-posedness.** A case whose displacement conditions leave an axis free is refused with `backend.not_well_posed`, naming the axis: before anything runs when the geometry fixes the mesh's dimension (`rectangle`, `box`), and by the solver once it has read the mesh otherwise (a `.geo` or mesh file). Rigid rotations are not detected: a case must prevent them as well.
- **Linear solver.** The default stays LU through MUMPS. With `method: iterative` and the default preconditioner, conjugate gradients use PETSc's GAMG instead of BoomerAMG. Whenever GAMG is the preconditioner, the solver attaches the rigid-body modes (translations and rotations) as the matrix's near null space, from which GAMG builds its coarse spaces. On the two-rank uniaxial test it converges in 12 iterations.
- **Stress.** σ is a derivative of u, discontinuous between elements. It is projected in L2 onto continuous Lagrange elements of the mesh order, so it has values at the mesh nodes, like every other result ([0057](0057-fenicsx-backend.md)). On a 2D mesh it is written as a 3 × 3 tensor with σzz = 0 in plane stress and σzz = λ tr(ε) in plane strain. The von Mises stress is √(3/2 s : s), with s the deviator of that 3 × 3 tensor, projected on its own: it is not recomputed from the projected stress, and like any L2 projection it can dip slightly below 0 where the stress is near 0. The projections use LU through MUMPS whatever the case's solver settings, which apply to the elasticity system; a failed projection is `backend.solver_failed`.
- **Results.** One VTKHDF file per field, named after it: `displacement.vtkhdf` (three components, z = 0 in 2D, as VTK expects of vectors), `stress.vtkhdf` (nine components, row by row) and `von_mises_stress.vtkhdf`. Stale result files of an earlier attempt in the same directory are removed first.

## Verification

Every case runs through the Gmsh mesher and the backend in their own environments, and the result files are read back:

- **Uniaxial tension, exact for linear elements:** plane stress, plane strain (σzz = νS and the von Mises stress S√(1 − ν + ν²)) and a cube, each with rollers on the minimum faces and a traction on the maximum one. Displacement within 1e-10 S/E, stress within 1e-6 of the load.
- **A pressure** of −S gives the same displacement as a traction of S.
- **Two ranks with GAMG** give the same exact solution to 1e-10, in at most 15 iterations.
- **A plate hanging under its own weight** on second-order elements, held at its exact displacement on one edge by expressions: the displacement is quadratic, so exact, and the stress σyy = w(y − 1) and von Mises stress w(1 − y) match.
- **Displacements alone,** with no load and so an empty right-hand side, and **expressions that fold to constants** give the exact uniaxial solution.
- **A plate with no displacement condition** is refused with `backend.not_well_posed` before it runs, and a cube read from a `.geo` file and free along z once it is meshed.
- **A run through `omsys run --json` and through the MCP server** writes the three fields to its record.
- **Both example cases** (`elastic_plate`, `elastic_cube`) run, and their result files open with VTK's VTKHDF reader with the component counts above.

A published benchmark, NAFEMS LE1, came with the benchmark rule that compares a value at a point ([ADR 0072](0072-published-benchmark-values.md)).

## Alternatives rejected

- **Stress as cell data,** the exact piecewise values of linear elements. Every result so far is point data, and a report or a comparison between backends (milestone task M2-7) would then need to handle both. Projection smooths the stress, which the record states in `backend.settings.stress`.
- **One file for all three fields.** dolfinx's VTKHDF writer writes one point array, named `u`, per file; one file per field keeps each file to what the record lists.
- **BoomerAMG for elasticity.** It ignores the near null space unless configured for systems, and GAMG is the method dolfinx's elasticity demonstration uses.

## Consequences

- `backend.settings` in `run.json` gains `plane` and `stress` for an elasticity run, and `element` reads `vector Lagrange`.
- The heat conduction path is unchanged; its default iterative preconditioner stays BoomerAMG.
