# 0117. Round and combined shapes

- Status: Accepted
- Date: 2027-01-02
- Amends: [0024](0024-geometry.md) (cylinder and boolean operations), [0046](0046-schema-v0-1-part-1.md) (the `geometry` section)

## Context

The built-in shapes were `rectangle` and `box`. A plate with a hole needed a CAD file or a Gmsh script ([#134](https://github.com/omsys-project/omsys/issues/134)). [0024](0024-geometry.md) had decided on a cylinder and boolean operations.

## Decision

- **Two shapes more:** `disk`, with `centre` and `radius`, and `cylinder`, with the centres of its ends, `start` and `end`, and `radius`. The edge of a disk is `edge`; a cylinder has `start`, `end` and `side`.
- **`geometry: {parts: [...]}` combines shapes** in the order given. Each part has a `name` and one of `add`, `subtract` and `intersect` with a shape, which acts on everything before it. The first part is added. All parts have one dimension.

  ```yaml
  geometry:
    parts:
      - {name: plate, add: {shape: rectangle, min: [0 mm, 0 mm], max: [100 mm, 50 mm]}}
      - {name: hole, subtract: {shape: disk, centre: [50 mm, 25 mm], radius: 10 mm}}
  ```

- **Boundaries get the name of the part and of its side:** `plate_xmin`, `hole_edge`. A boundary has the name when it shares an area (in 2D a length) with that side, which Gmsh's kernel works out on the exact shapes. A side that is cut away or covered is not there, and a condition on it is `reference.unknown_region`, with the names that are there.
- **Sides in one plane that meet are one boundary** with the names of each. Keeping them apart would leave lines in the geometry that the parts' outlines draw, and where two of those touch, very thin elements.
- **The result is one domain,** `domain`.
- **Errors, never silence:** a part that changes nothing is `mesh.part_without_effect`, nothing left is `mesh.empty_shape`, and a wrong first part, two parts of one name and mixed dimensions are `model.parts_do_not_combine`.

## Alternatives rejected

- **Nested operations.** A flat list in order covers common parts, and names stay short.
- **Names by number** (`face_7`). They change with the geometry.
- **More shapes, rotation, fillets.** That is a geometry language, which [0024](0024-geometry.md) rules out; such parts come from CAD or a `.geo` file.

## Verification

| Benchmark | What it shows |
|---|---|
| plate with a hole, made of built-in shapes | a cut shape with conditions on the sides of its parts, against Kirsch's solution |
| tilted cylinder that makes heat | the cylinder in a direction along no axis |

## Consequences

- Different materials in the parts need a `.geo` or STEP file.
