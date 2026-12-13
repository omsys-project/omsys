# 0003. Apache-2.0 core, engine-compatible adapters, DCO

- Status: Accepted
- Date: 2026-12-13
- Refined by: [0033](0033-gmsh-out-of-process.md)

## Context

The core's license decides who can build on it. The engines omsys drives have different licenses (verified 2026-12-13 from the projects' own repositories and conda-forge metadata):

| Engine / tool | License |
|---|---|
| FEniCSx: dolfinx, ufl, ffcx | LGPL-3.0-or-later (ffcx's `ufcx.h` header: Unlicense) |
| FEniCSx: basix | MIT |
| MFEM, PyMFEM | BSD-3-Clause |
| PETSc, petsc4py | BSD-2-Clause |
| preCICE, pyprecice, FEniCSx adapter | LGPL-3.0-or-later |
| preCICE OpenFOAM adapter | GPL-3.0 |
| OpenFOAM (openfoam.org) | GPL-3.0-or-later |
| OpenFOAM (openfoam.com) | GPL-3.0 (whether "or later" applies is unconfirmed) |
| Gmsh | GPL-2.0-or-later with a Gmsh-specific linking exception |
| meshio, PyVista, Nutils | MIT |
| deal.II | Apache-2.0 WITH LLVM-exception OR LGPL-2.1-or-later |
| DUNE | GPL-2.0-only with the DUNE runtime exception (parts LGPL-3.0-or-later or BSD-3-Clause) |
| SU2 | LGPL-2.1 (per its repository) |

## Decision

- The core and SDK are licensed under **Apache-2.0**. Copyright holder: "The omsys authors".
- Each backend adapter is a **separate package** under a license compatible with its engine.
- **GPL engines are driven out-of-process**: by writing case files and running the solver, or by exchanging data through preCICE. They are never linked into the core. This covers OpenFOAM, Gmsh (see below) and DUNE.
- LGPL engines may be loaded dynamically from adapter packages.
- Contributions are accepted under the **Developer Certificate of Origin** (each commit signed off with `git commit -s`), not a CLA.

### Why Apache-2.0

1. **Explicit patent grant.** Simulation methods and workflows are patented by large vendors. Under Apache-2.0, contributors' employers grant a patent license with the code, and anyone who sues over patents loses their license. MIT and BSD say nothing explicit about patents, and corporate legal teams know it.
2. **Adoption.** A permissive license lets vendors, startups and universities embed the core without asking anyone, which is how a common data model spreads.
3. **Compatibility.** Apache-2.0 works with LGPL engines through dynamic loading, and with GPL-3.0 engines such as OpenFOAM, which are run out-of-process anyway.

## Alternatives rejected

- **BSD-3-Clause / MIT.** The scientific-Python norm and GPL-2.0-compatible, but no explicit patent grant.
- **MPL-2.0.** Would force changes to the core's own files to stay open while still allowing closed products. A reasonable middle ground, but it adds friction for corporate adoption.
- **GPL.** Would keep commercial users and contributors away from the core.

## Consequences

- Apache-2.0 cannot be combined with **GPL-2.0-only** code in one program. DUNE (GPL-2.0-only with an exception) and anything similar must stay out-of-process unless a legal review finds otherwise.
- **Gmsh** is GPL-2.0-or-later. Loading its Python API (`libgmsh`) inside the core process is linking. Until a legal review of Gmsh's linking exception says otherwise, the core calls Gmsh out-of-process (in a separate runner process), the same way as other GPL engines.
- A `NOTICE` file and marking of changed files are required by Apache-2.0.
- Anyone can fork the core and keep their improvements closed. That is accepted in exchange for adoption.
