# 0103. List what a geometry holds before writing the case

- Status: Accepted
- Date: 2027-01-02
- Amends: [0054](0054-gmsh-mesher.md) (the mesher's steps), [0060](0060-cli-commands.md) (a new command)

## Context

A case names the faces of a STEP or `.geo` file by tag, or with a box or a plane. Whoever writes it had no way to learn which tag is which face, and guessed coordinates ([#112](https://github.com/omsys-project/omsys/issues/112)). Most of the wrong results found before [ADR 0074](0074-no-condition-is-dropped.md) came from naming the wrong region.

## Decision

- **`omsys inspect FILE`**, and the MCP tool `inspect`, list the domains and the boundaries of a geometry: each one's tag, the named regions that hold it, its measure, its centre, the smallest and largest coordinates on it, and for a boundary whether it is flat, its normal and the domains it bounds.
- **The file is a case, or a geometry by itself:** STEP, `.geo` or `.msh`. Of a case only `geometry`, `regions`, `parameters` and a mesh file are read. The rest may be missing or wrong, since this comes before it is written.
- **When a selector picks nothing, the list is returned with the error,** as it is what the fix needs.
- **Only domains and their boundaries are listed,** since a case can name nothing else. Points, and the edges of a solid, are left out.
- **What the geometry's kernel does not tell is null.** Gmsh's built-in kernel gives no area or volume; the dry run gives them from the mesh.
- **The sign of a normal has no meaning.** A plane selector does not use it. It is given with its first coordinate that is not zero positive.
- The mesher gets a step `inspect`, run in its own process as `mesh` is.

## Alternatives rejected

- **The tags after meshing, from the dry run.** It needs a complete case, which cannot be written yet.
- **A picture of the geometry with its tags.** It helps a person and comes later; an agent reads numbers.
