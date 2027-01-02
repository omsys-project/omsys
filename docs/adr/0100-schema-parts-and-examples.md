# 0100. Parts of a schema, shipped examples, and the unit of geometry files

- Status: Accepted
- Date: 2027-01-02
- Amends: [0054](0054-gmsh-mesher.md) (how a STEP file is read), [0060](0060-cli-commands.md) (the `schema` command; a new command)

## Context

The case-file schema was returned only whole, about 65 kB, and an agent needed parts of it. The examples that came with the package were the physics entries' conditions, not complete cases, so nothing showed how a case names the parts of a `.geo` or STEP file. The schema did not say in which unit a geometry file is read ([#159](https://github.com/omsys-project/omsys/issues/159)).

Writing that last sentence showed a fault. A STEP file states its unit, usually the millimetre. Gmsh, left at its default, returns the lengths in millimetres, and omsys took them as metres: a part 100 mm long was solved as one 100 m long, without a word.

## Decision

- **`omsys schema NAME --at POINTER`** returns the schema of one part of the document, with the definitions it uses. The pointer goes into the document, not into the schema: `/geometry`, `/physics/NAME/boundary_conditions`, where `NAME` may be any name. These are the pointers issues give. Where a value has several forms, all of them are returned. A pointer that leads nowhere is refused with `cli.unknown_schema_part`, which lists what can be followed.
- **`omsys examples`** lists complete cases that ship in the package, one for each way of giving a geometry: a built-in shape, a `.geo` file with physical groups, and a STEP file with selectors. With a name it returns the case and the text of its `.geo` file. With `--output` it writes the files into a folder, ready to run, and never over a file that is there (`cli.file_exists`). Each is run in the tests.
- **STEP files are converted to metres** from the unit they state. Gmsh's `Geometry.OCCTargetUnit` is set to the metre for every mesh.
- **A `.geo` file has no unit,** and its lengths are metres, as before. The schema now says both. A STEP file that a `.geo` script merges is converted too.

## Alternatives rejected

- **A pointer into the schema itself,** such as `/$defs/geometry`. It needs knowledge of how the schema is written, which is what is being asked for.
- **Returning the shipped benchmarks as examples.** Most use one built-in shape, and they are written to measure an engine, not to be read first.
- **A unit field for geometry files.** A STEP file has one already; for a `.geo` script, a factor in the script does the same.

## Consequences

- **A case with a STEP file changes its result** when the file is not in metres. One that was written around the fault, with its mesh size and selectors in metres to match, now gives lengths a thousand times too large for the part: its selectors find nothing, which is an error.
- The benchmark `heat_transfer/step_bar` has a solution that depends on the bar's length, so the wrong unit fails it.
- The package holds a small STEP file.
