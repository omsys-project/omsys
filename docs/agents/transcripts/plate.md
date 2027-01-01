# Transcript: from a question to a checked answer

The question: an aluminium plate, 20 cm by 10 cm, generates 2·10⁵ W/m³. Its left edge is held at 20 °C and its right edge loses heat to air at 20 °C with a film coefficient of 25 W/(m² K); the other edges are insulated. What is the hottest temperature in the plate, and where? The agent below writes the case, fixes it from what `check` reports, lets omsys choose the engine, and reads the answer from the run only once the run's checks have passed.

Recorded on 2027-01-01 with omsys 0.0.0 (fenicsx: dolfinx 0.11.0; mfem: PyMFEM 4.10.0.3; openfoam: OpenFOAM v2512) by `pixi run agent-transcripts`; every number is from those runs. Paths are shown from `/work`, the session's folder.

The agent writes its first draft. It calls the left edge `left`, but the rectangle names its edges itself.

`plate.yaml`:

```yaml
schema: omsys/v0.1
problem: {kind: field}
geometry: {shape: rectangle, min: [0, 0], max: [20 cm, 10 cm]}
mesh: {generator: gmsh, size: 5 mm}
materials:
  aluminium: {conductivity: 237 W/(m*K)}
physics:
  plate:
    type: heat_transfer
    region: domain
    material: aluminium
    source: 2e5 W/m^3
    boundary_conditions:
      - {boundary: left, type: temperature, value: 20 degC}
      - {boundary: xmax, type: convection, coefficient: 25 W/(m^2*K), ambient: 20 degC}
```

It checks the draft before anything else.

Call:

```json
{
  "tool": "check",
  "arguments": {
    "case": "/work/plate.yaml"
  }
}
```

Returns:

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.0.0",
  "command": "check",
  "ok": false,
  "result": {
    "case": "/work/plate.yaml",
    "valid": false,
    "schema": "omsys/v0.1",
    "analysis": null,
    "case_hash": null,
    "physics": {},
    "values": [],
    "backend": null,
    "selection": null,
    "blocks": null
  },
  "issues": [
    {
      "code": "reference.unknown_region",
      "severity": "error",
      "pointer": "/physics/plate/boundary_conditions/0/boundary",
      "message": "no region named 'left'",
      "found": "left",
      "alternatives": [
        "xmax",
        "xmin",
        "ymax",
        "ymin"
      ]
    }
  ]
}
```

The issue says where (`pointer`), what was found and which names exist (`alternatives`). The agent replaces `left` with `xmin`, the edge at the smallest x, and checks again, now asking which backend would run it.

Call:

```json
{
  "tool": "check",
  "arguments": {
    "case": "/work/plate.yaml",
    "backend": "auto"
  }
}
```

Returns:

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.0.0",
  "command": "check",
  "ok": true,
  "result": {
    "case": "/work/plate.yaml",
    "valid": true,
    "schema": "omsys/v0.1",
    "analysis": "steady",
    "case_hash": "2f2ddcbf1ca28302507ae213a18d7fa6869a79fa8dd9f8e5c0ecb04cb582e893",
    "physics": {
      "plate": "heat_transfer"
    },
    "values": [
      {
        "pointer": "/geometry/min/0",
        "dimension": "length",
        "as_written": 0,
        "si": 0.0,
        "si_unit": "m"
      },
      {
        "pointer": "/geometry/min/1",
        "dimension": "length",
        "as_written": 0,
        "si": 0.0,
        "si_unit": "m"
      },
      {
        "pointer": "/geometry/max/0",
        "dimension": "length",
        "as_written": "20 cm",
        "si": 0.2,
        "si_unit": "m"
      },
      {
        "pointer": "/geometry/max/1",
        "dimension": "length",
        "as_written": "10 cm",
        "si": 0.1,
        "si_unit": "m"
      },
      {
        "pointer": "/mesh/size",
        "dimension": "length",
        "as_written": "5 mm",
        "si": 0.005,
        "si_unit": "m"
      },
      {
        "pointer": "/physics/plate/source",
        "dimension": "power_density",
        "as_written": "2e5 W/m^3",
        "si": 200000.0,
        "si_unit": "W/m^3"
      },
      {
        "pointer": "/physics/plate/boundary_conditions/0/value",
        "dimension": "temperature",
        "as_written": "20 degC",
        "si": 293.15,
        "si_unit": "K"
      },
      {
        "pointer": "/physics/plate/boundary_conditions/1/coefficient",
        "dimension": "heat_transfer_coefficient",
        "as_written": "25 W/(m^2*K)",
        "si": 25.0,
        "si_unit": "W/(m^2*K)"
      },
      {
        "pointer": "/physics/plate/boundary_conditions/1/ambient",
        "dimension": "temperature",
        "as_written": "20 degC",
        "si": 293.15,
        "si_unit": "K"
      },
      {
        "pointer": "/materials/aluminium/conductivity",
        "dimension": "thermal_conductivity",
        "as_written": "237 W/(m*K)",
        "si": 237.0,
        "si_unit": "W/(m*K)"
      }
    ],
    "backend": {
      "name": "fenicsx",
      "accepted": true
    },
    "selection": {
      "chosen": "fenicsx",
      "decided_by": "name",
      "reason": "fenicsx: the backends that accept the case, fenicsx, mfem, have as few warnings, and its name comes first, an order that only makes the choice stable; openfoam fails the rule manifest",
      "candidates": [
        {
          "name": "fenicsx",
          "status": "chosen",
          "rule": null,
          "warnings": 0
        },
        {
          "name": "mfem",
          "status": "accepted",
          "rule": "name",
          "warnings": 0
        },
        {
          "name": "openfoam",
          "status": "refused",
          "rule": "manifest",
          "warnings": 0
        }
      ]
    },
    "blocks": null
  },
  "issues": []
}
```

A dry run says how large the problem is, without solving it.

Call:

```json
{
  "tool": "dry_run",
  "arguments": {
    "case": "/work/plate.yaml",
    "backend": "auto"
  }
}
```

Returns:

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.0.0",
  "command": "dry-run",
  "ok": true,
  "result": {
    "status": "counted",
    "backend": "fenicsx",
    "mesh": {
      "dimension": 2,
      "nodes": 997,
      "cells": 1872
    },
    "dofs": {
      "temperature": 997
    },
    "selection": {
      "chosen": "fenicsx",
      "decided_by": "name",
      "reason": "fenicsx: the backends that accept the case, fenicsx, mfem, have as few warnings, and its name comes first, an order that only makes the choice stable; openfoam fails the rule manifest",
      "candidates": [
        {
          "name": "fenicsx",
          "status": "chosen",
          "rule": null,
          "warnings": 0
        },
        {
          "name": "mfem",
          "status": "accepted",
          "rule": "name",
          "warnings": 0
        },
        {
          "name": "openfoam",
          "status": "refused",
          "rule": "manifest",
          "warnings": 0
        }
      ]
    },
    "blocks": null
  },
  "issues": []
}
```

It runs the case, again with the backend chosen by omsys's rules.

Call:

```json
{
  "tool": "run",
  "arguments": {
    "case": "/work/plate.yaml",
    "backend": "auto",
    "output": "/work/runs/plate"
  }
}
```

Returns:

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.0.0",
  "command": "run",
  "ok": true,
  "result": {
    "status": "succeeded",
    "directory": "/work/runs/plate",
    "record": "run.json",
    "report": {
      "markdown": "report.md",
      "html": "report.html"
    },
    "checks": [
      {
        "check": "convergence",
        "physics": null,
        "status": "passed"
      },
      {
        "check": "balance",
        "physics": "plate",
        "status": "passed"
      }
    ],
    "backend": "fenicsx",
    "selection": {
      "chosen": "fenicsx",
      "decided_by": "name",
      "reason": "fenicsx: the backends that accept the case, fenicsx, mfem, have as few warnings, and its name comes first, an order that only makes the choice stable; openfoam fails the rule manifest",
      "candidates": [
        {
          "name": "fenicsx",
          "status": "chosen",
          "rule": null,
          "warnings": 0
        },
        {
          "name": "mfem",
          "status": "accepted",
          "rule": "name",
          "warnings": 0
        },
        {
          "name": "openfoam",
          "status": "refused",
          "rule": "manifest",
          "warnings": 0
        }
      ]
    },
    "attempts": null,
    "blocks": null
  },
  "issues": []
}
```

Before reading any number, the agent asks for the checks after the solve: whether the solver converged and whether the energy balance closes.

Call:

```json
{
  "tool": "query",
  "arguments": {
    "run": "/work/runs/plate",
    "kind": "checks"
  }
}
```

Returns:

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.0.0",
  "command": "query",
  "ok": true,
  "result": {
    "directory": "/work/runs/plate",
    "query": "checks",
    "status": "succeeded",
    "passed": true,
    "checks": [
      {
        "check": "convergence",
        "physics": null,
        "status": "passed",
        "reason": "1 solves converged; the largest true relative residual is 3.91e-15, of temperature",
        "bound": 1e-06,
        "solves": 1,
        "worst": {
          "iteration": 1,
          "residual": 3.9131314468171445e-15,
          "time": null,
          "system": "temperature",
          "measure": "linear"
        }
      },
      {
        "check": "balance",
        "physics": "plate",
        "status": "passed",
        "reason": "the energy balance closes: the imbalance is 1.47e-09 W/m, 1.83e-13 of its terms; up to 0.8 passes",
        "quantity": "energy",
        "unit": "W/m",
        "tolerance": 0.0001,
        "time": null,
        "terms": [
          {
            "term": "source",
            "condition": "/physics/plate/source",
            "values": [
              3999.999999999998
            ],
            "quadrature": 0.0
          },
          {
            "term": "convection",
            "condition": "/physics/plate/boundary_conditions/1",
            "values": [
              -41.322314049561015
            ],
            "quadrature": 0.0
          },
          {
            "term": "fixed",
            "condition": "/physics/plate/boundary_conditions/0",
            "values": [
              -3958.6776859489714
            ],
            "quadrature": 0.0
          }
        ],
        "imbalance": [
          1.465735977035365e-09
        ],
        "scale": 7999.99999999853,
        "relative": 1.832169971294543e-13,
        "roundoff": 7.317385697667717e-06,
        "residual": 0.0,
        "allowed": 0.8000073173855508
      }
    ]
  },
  "issues": []
}
```

They passed, so the run can answer the question: the largest temperature and where it is.

Call:

```json
{
  "tool": "query",
  "arguments": {
    "run": "/work/runs/plate",
    "kind": "stats",
    "field": "temperature"
  }
}
```

Returns:

```json
{
  "output": "omsys-output/v1",
  "omsys": "0.0.0",
  "command": "query",
  "ok": true,
  "result": {
    "directory": "/work/runs/plate",
    "query": "stats",
    "field": "temperature",
    "physics": "heat_transfer",
    "unit": "K",
    "dimension": "temperature",
    "components": [
      "value"
    ],
    "time": 0.0,
    "region": null,
    "region_kind": "domain",
    "nodes": 997,
    "measure": 0.01999999999999999,
    "measure_unit": "m^2",
    "statistics": [
      {
        "component": "value",
        "min": 293.15,
        "min_at": [
          0.0,
          0.1,
          0.0
        ],
        "max": 309.67948984792844,
        "max_at": [
          0.2,
          0.1,
          0.0
        ],
        "mean": 304.22606936019383
      }
    ]
  },
  "issues": []
}
```

The agent reports the maximum and its location from this document, with the run directory, and says that the numbers are omsys's, not its own.
