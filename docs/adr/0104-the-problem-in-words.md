# 0104. Say the problem in plain words, with the total of each load

- Status: Accepted
- Date: 2027-01-02
- Amends: [0059](0059-run-report.md) (the report's first section), [0078](0078-dry-run.md) (what a dry run returns)
- Refines: [0038](0038-natural-language-outside-core.md), [0102](0102-what-the-mesh-turned-out-to-be.md)

## Context

The most dangerous mistake is a case that is valid but not what was meant: a load on the wrong edge, a traction given where a total force was meant, a support on the wrong face. No check can know the intent. A person can, when the case is shown in words, but YAML and region selectors are slow to read ([#119](https://github.com/omsys-project/omsys/issues/119)).

## Decision

- **Once the mesh is made, omsys writes the problem in sentences:** the domain and its size, each physics and its material, each load and condition with the size of its region, and what holds on the boundaries without a condition.
- **Each load has its total:** the traction, pressure, body force, heat flux or heat source integrated over its region of the mesh, per metre of thickness in 2D. A constant is multiplied by the region's measure; a pressure or an expression is integrated with the rule of the balance check ([0077](0077-checks-after-the-solve.md)).
- **In a run in time,** the total of a load given by an expression is the one at the start, and the sentence says so.
- **What is only known after the solve has no total:** convection, and the reactions of fixed values, which the balance check gives.
- **A total that cannot be found is null with the reason,** and never stops the run.
- **The sentences come from templates** filled from the case, the catalog and the mesh. No language model writes them.
- **Where it is:** first in the run report, as `problem` in `run.json`, in `omsys dry-run` and in `omsys query … contents`, each through `--json` and MCP as well. The dry run is the place to read it, before anything is solved.

## Alternatives rejected

- **In `omsys check`.** It makes no mesh, so it has no sizes and no totals, which are what shows a wrong face.
- **Asking for the expected total in the case file.** It changes the schema, and whoever writes the wrong load would often write the wrong total too.

## Consequences

- Each run reads its mesh once more when a load needs integrating.
- The wording may change between versions. Programs read `loads`, not the sentences.
