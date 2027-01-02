# Geometry templates

A template draws a common part from a few sizes, and names its domain `domain` and each of its sides. All of them are two-dimensional. For other parts, combine the built-in shapes with `geometry.parts`, or give a `.geo` or STEP file ([ADR 0024](../adr/0024-geometry.md), [ADR 0123](../adr/0123-geometry-templates.md)).

```yaml
geometry: { template: plate_with_hole, part: quarter, width: 100 mm, height: 60 mm, hole_radius: 10 mm }
```

Every parameter is required. One out of its limits is `model.template_parameter`. `omsys inspect CASE` lists the sides with their sizes without meshing, and `omsys examples template` shows a complete case.

## `plate_with_hole`

![A plate with a hole and the names of its sides](images/plate_with_hole.svg)

The hole is in the middle of the plate, at the origin. `part: quarter` keeps x > 0 and y > 0, for loads that are symmetric about both axes.

| Parameter | Meaning | Limits |
|---|---|---|
| `part` | `whole` or `quarter` | |
| `width`, `height` | of the whole plate, along x and y | more than 0 |
| `hole_radius` | | less than half the width and half the height |

| Side | Where |
|---|---|
| `hole` | the edge of the hole |
| `right`, `top` | the sides at the largest x and y |
| `left`, `bottom` | the sides at the smallest x and y, of a `whole` plate |
| `x_symmetry`, `y_symmetry` | the cuts at x = 0 and y = 0, of a `quarter` |

## `l_bracket`

![An L-bracket and the names of its sides](images/l_bracket.svg)

The outer corner is at the origin. One leg goes up along y and the other along x.

| Parameter | Meaning | Limits |
|---|---|---|
| `height`, `length` | of the two legs, from the outer corner | more than 0 |
| `thickness` | of both legs | less than `height` and `length` |
| `fillet_radius` | of the inner corner | less than each leg less the thickness |

| Side | Where |
|---|---|
| `back`, `base` | the long outer sides, at x = 0 and y = 0 |
| `top`, `tip` | the ends of the upright leg and of the other |
| `inner_vertical`, `inner_horizontal` | the straight inner sides |
| `fillet` | the rounded inner corner |

## `pipe_sector`

![A sector of a pipe and the names of its sides](images/pipe_sector.svg)

A sector of the cross-section of a pipe about the origin, from the x axis towards the y axis. On a cut that does not lie along an axis, hold an elastic body with `symmetry`.

| Parameter | Meaning | Limits |
|---|---|---|
| `inner_radius`, `outer_radius` | | 0 < inner < outer |
| `angle` | of the sector, such as `90 deg`; a plain number is in radians | less than a full turn |

| Side | Where |
|---|---|
| `inner`, `outer` | the curved sides |
| `start`, `end` | the cut on the x axis, and the other one |
