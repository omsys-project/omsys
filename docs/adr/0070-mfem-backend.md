# 0070. The MFEM backend

- Status: Accepted
- Date: 2026-12-15
- Refines: [0026](0026-mfem-serial-via-pymfem.md), [0016](0016-backend-adapter-contract.md)

## Context

Milestone M2 runs the same model on two engines. [0026](0026-mfem-serial-via-pymfem.md) chose PyMFEM's serial wheels from PyPI for MFEM, on Linux x86_64 and macOS arm64. Milestone task M2-5 adds the backend: heat conduction and linear elasticity, with `parallel: false`.

A spike with PyMFEM 4.10.0.3 found:

- it reads Gmsh 4.1 meshes, ASCII, binary and second order, with physical groups as attributes;
- the wheels have no direct sparse solver (no UMFPACK, KLU, SuperLU or MUMPS) and no algebraic multigrid (no Hypre);
- a coefficient written in Python can be evaluated at each quadrature point, and can read a solution's gradient there;
- an assembled matrix's CSR arrays are reachable from Python.

The FEniCSx backend ([0057](0057-fenicsx-backend.md), [0069](0069-fenicsx-linear-elasticity.md)) already translates the case into a native problem, runs a solver process within the wall time, and reads back its result and diagnostics files. None of that depends on FEniCSx.

## Decision

- **Shared adapter code.** The native problem (`PhysicsProblem`), its translation from the SI case, the checks that need no engine (a body free to slide, a steady temperature fixed nowhere, unused nonlinear settings), the solver process and the `results.json` and `diagnostics.json` files move into `omsys.adapters.native`, which imports no engine. Both backends use it. Each adds its own fields to the problem: FEniCSx its PETSc options, MFEM none.
- **Environment.** A pixi environment `mfem`, needing macOS 14 or later on a Mac, the version PyMFEM's macOS wheel is built for, so pixi never compiles it from source, with Python 3.12, NumPy, SciPy, h5py, and `mfem==4.10.0.3` from PyPI, restricted to `linux-64` and `osx-arm64`, the platforms PyMFEM ships wheels for. The manifest declares the same platforms, and a test compares them. CI installs it.
- **Capabilities.** Steady heat conduction (temperature, heat flux and convection conditions) and static linear elasticity (displacement, traction and pressure conditions; body force), on triangles and tetrahedra of order 1 or 2, on one process. A mesh of order 3 or more, possible from a mesh file, is refused with `mfem.unsupported_element`: MFEM's nodes and VTK's Lagrange nodes differ from that order on. Transient heat conduction is left out of the manifest, so such a case is refused with `backend.unsupported_analysis` and the refusal names FEniCSx ([0068](0068-refusal-names-capable-backends.md)); so is a case asking for more than one rank.
- **The same discretisation as FEniCSx.** H1 Lagrange elements of the mesh's order, vector-valued for the displacement. The same weak forms, material law (λ, μ, and λ replaced by 2λμ / (λ + 2μ) in plane stress), signs of traction and pressure, and stress: σ and the von Mises stress are each projected in L2 onto the same space, from the displacement gradient at each quadrature point. On the same mesh the two engines then solve the same discrete problem. On the `elastic_plate` example their displacement, stress and von Mises stress agree to about 1e-14 relative.
- **Values.** An expression is evaluated from its tree, never as code ([0056](0056-expression-parser-and-tree.md)): at each quadrature point for loads, and at the nodes for prescribed temperatures and displacements, which is Lagrange interpolation, as FEniCSx does. A prescribed temperature or an ambient temperature below absolute zero at a node of its boundary is `units.below_absolute_zero`.
- **Linear solvers.** The default, and `method: direct`, factorise the matrix MFEM assembles with SciPy's SuperLU. `method: iterative` is MFEM's conjugate gradients, preconditioned by Jacobi by default, or by ILU or none. `preconditioner: amg` is refused before the run with `mfem.preconditioner_not_available`, listing those three. The run record says which implementation solved the system (`backend.settings.linear_solver.implementation`).
- **Results.** The same files and layout as FEniCSx: one VTKHDF file per field at the mesh nodes, as VTK Lagrange cells (types 69 and 71, as dolfinx writes them), the displacement with three components and the stress with nine. h5py writes them. An order-2 tetrahedron's edge nodes are reordered from MFEM's numbering to VTK's.
- **Codes.** `mfem.unknown_option` (MFEM has no backend options), `mfem.preconditioner_not_available`, and `mfem.unsupported_element` for a mesh with elements other than triangles and tetrahedra, or of order 3 or more.

## Verification

The exact and manufactured solutions of both physics run on both engines, from one parametrized test module: linear temperatures with flux and convection, in 2D and 3D; temperatures below absolute zero; the iterative solver and a solver that does not converge; second-order convergence of the manufactured solution; the wall-time stop; uniaxial tension in plane stress, plane strain and 3D; pressure; a plate hanging under its own weight on second-order elements; constant-folding expressions; displacements alone; and the refusals of a body free to slide, before and after meshing. The shipped benchmark passes on both through `omsys verify`. Both engines' elasticity results open with VTK's own reader. MFEM-only tests check the manifest, each preconditioner, the refusals of AMG, of backend options and of an order-3 mesh, and that a four-rank or a transient case refused by MFEM names FEniCSx, through `--json` and through MCP. The scripted MCP session runs an elasticity case on MFEM.

CI runs on Linux x86_64. macOS arm64 was checked locally.

## Alternatives rejected

- **Copying the FEniCSx adapter's translation and process code.** Two copies of the same checks drift apart; the shared module keeps one.
- **MFEM's conjugate gradients for `method: direct`.** It would be a silent substitution ([0008](0008-capability-manifests-fail-fast.md)). SciPy's direct factorisation is a direct method, and the record names it.
- **Nodal averaging of element stresses.** Simpler, but a different quantity from FEniCSx's projection, so the cross-engine comparison of milestone M2 would show a method difference, not an engine difference.
- **MFEM's ParaView data collection for output.** Another format, with its own layout; the pipeline and the comparison read VTKHDF.

## Consequences

- omsys now registers two backends, whether or not each one's environment is installed, so `omsys run` and `omsys verify` without `--backend` stop with `cli.backend_required` ([0060](0060-cli-commands.md)), even where only one of them can start. The commands in the documentation pass `--backend`. Automatic ranking, which [0060](0060-cli-commands.md) expected with a second backend, is not part of this decision: choosing an engine for the user is [0037](0037-automatic-backend-and-solver-selection.md)'s, and stays to come.
- Coefficients are evaluated in Python at each quadrature point. That is slower than compiled forms, and acceptable for the single-process meshes this backend runs.
- The `mfem` environment is not available on `linux-aarch64`, where `omsys backends` lists MFEM as unavailable.
