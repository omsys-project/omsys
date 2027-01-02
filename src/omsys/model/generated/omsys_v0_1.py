# Generated from src/omsys/model/schemas/omsys-v0.1.schema.json by datamodel-code-generator.
# Do not edit by hand: change the schema and run `pixi run codegen` (ADR 0005).

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
)


class Parameters(
    RootModel[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            StrictFloat | Annotated[str, Field(min_length=1, strict=True)],
        ]
    ]
):
    root: Annotated[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            StrictFloat | Annotated[str, Field(min_length=1, strict=True)],
        ],
        Field(title="Parameters"),
    ]
    """
    Named values for placeholders (ADR 0063). A placeholder is a string that is exactly `${name}`, quoted inside `{ }` or `[ ]`; it may stand wherever a quantity goes, and is replaced by the parameter's value after the file passes this schema and before anything else is checked. A parameter is a number or a string, such as a quantity with its unit; it holds no placeholder. Placeholders elsewhere, or inside a longer string, are errors, and so is a placeholder naming no parameter.
    """


class Name(RootModel[StrictStr]):
    root: Annotated[StrictStr, Field(pattern="^[A-Za-z_][A-Za-z0-9_]*$")]
    """
    A name for a region or material.
    """


class Problem(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    kind: Literal["field"]
    """
    Kind of problem. This schema is for `field`, a problem on a geometry. A case of the kind `dynamic_system`, ordinary differential equations without a geometry, has a schema of its own, omsys-dynamic-system-v0.1.schema.json (ADR 0130). `algebraic` and `optimisation` are reserved for later versions (ADR 0035).
    """


class Placeholder(RootModel[StrictStr]):
    root: Annotated[
        StrictStr, Field(pattern="^\\$\\{[A-Za-z_][A-Za-z0-9_]*\\}$", title="Placeholder")
    ]
    """
    `${name}`: the value of parameter `name`, which replaces it before the case is checked (ADR 0063).
    """


class QuantityString(RootModel[StrictStr]):
    model_config = ConfigDict(
        regex_engine="python-re",
    )
    root: Annotated[
        StrictStr,
        Field(
            pattern="^\\s*[-+]?(\\d+(\\.\\d*)?|\\.\\d+)([eE][-+]?\\d+)?(\\s*(?![eE][-+]?\\d)[^\\d\\s.+\\-].*|\\s+1\\s*/.*)$",
            title="QuantityString",
        ),
    ]
    """
    A number followed by a unit, e.g. "2 mm".
    """


class QuantityObject(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    value: StrictFloat
    unit: Annotated[StrictStr, Field(min_length=1)]


class PlatePart(RootModel[Literal["whole", "quarter"]]):
    root: Annotated[Literal["whole", "quarter"], Field(title="PlatePart")]
    """
    `whole`, or the `quarter` with x > 0 and y > 0, for a load that is symmetric about both axes.
    """


class GeometryFile(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    file: Annotated[StrictStr, Field(pattern="\\.([Ss][Tt][Ee][Pp]|[Ss][Tt][Pp]|[Gg][Ee][Oo])$")]
    """
    Path to a STEP (.step, .stp) or Gmsh .geo file, relative to the case file. Lengths in a .geo file are in metres; a STEP file states its own unit, which omsys converts. A .geo file names its regions and boundaries with physical groups; for a STEP file, select them under `regions`.
    """


class MeshFile(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    file: Annotated[StrictStr, Field(min_length=1)]
    """
    Path to an existing mesh in a format Gmsh reads, normally .msh, relative to the case file. Gmsh opens it, so a Gmsh script in it runs. Its physical groups become named regions.
    """
    leave_out: Annotated[list[Name] | None, Field(min_length=1)] = None
    """
    Domains of the geometry that are left out on purpose: they get no cells, and the boundaries they share with the rest become outer boundaries (ADR 0111).
    """


class SelectPhysicalGroup(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    physical_group: Annotated[StrictStr, Field(min_length=1)]
    """
    Name of a physical group in the geometry or mesh file.
    """


class Tag(RootModel[StrictInt]):
    root: Annotated[StrictInt, Field(ge=1)]


class SelectTags(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    tags: Annotated[list[Tag], Field(min_length=1)]
    """
    Gmsh entity tags of the geometry (faces for boundaries, volumes or surfaces for domains).
    """


class PropertyExpression(BaseModel):
    """A formula in x, y, z (metres) and, where the catalog allows it, the temperature T. The grammar is that of every expression."""

    model_config = ConfigDict(
        extra="forbid",
    )
    expression: Annotated[StrictStr, Field(min_length=1)]
    unit: Annotated[StrictStr | None, Field(min_length=1)] = None
    """
    Unit of the formula's result; SI when left out.
    """
    temperature_unit: Annotated[StrictStr | None, Field(min_length=1)] = None
    """
    The unit T has in the formula, such as degC or K. Required in a formula that uses T.
    """


class MaterialFile(BaseModel):
    """A material read from a file (ADR 0023, ADR 0064): the file holds the material's properties, as a material written inline does, and nothing else. It is read when the case is checked, replacing this object."""

    model_config = ConfigDict(
        extra="forbid",
        regex_engine="python-re",
    )
    field_ref: Annotated[
        StrictStr,
        Field(alias="$ref", pattern="^(?![A-Za-z][A-Za-z0-9+.-]*:)[^#]+\\.(yaml|yml|json)$"),
    ]
    """
    Local path to a .yaml, .yml or .json material file, relative to the case file. Never a URL; no `#` fragment.
    """


class Expression(BaseModel):
    """A formula in x, y, z (metres) and t (seconds), parsed by omsys and never evaluated as code (ADR 0047). Grammar: numbers, x, y, z, t, pi, the operators + - * / ^, parentheses, and the functions sin cos tan asin acos atan sinh cosh tanh exp log sqrt abs."""

    model_config = ConfigDict(
        extra="forbid",
    )
    expression: Annotated[StrictStr, Field(min_length=1, pattern="^[0-9A-Za-z_+\\-*/^().\\s]+$")]
    unit: Annotated[StrictStr | None, Field(min_length=1)] = None
    """
    Unit of the result. Without it, the result is in SI units.
    """


class FieldOfBlock(BaseModel):
    """The field of the same name that another physics block of the case computes; that block is solved first."""

    model_config = ConfigDict(
        extra="forbid",
    )
    from_: Annotated[Name, Field(alias="from")]
    """
    The name of the physics block.
    """


class DomainMaterials(
    RootModel[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            Name,
        ]
    ]
):
    root: Annotated[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            Name,
        ],
        Field(min_length=1, title="DomainMaterials"),
    ]
    """
    The material of each domain region the physics applies to, in place of `region` and `material` (ADR 0111). The domains touch, and the field is continuous from one to the next.
    """


class LargePlaneModel(RootModel[Literal["strain"]]):
    root: Annotated[Literal["strain"], Field(title="LargePlaneModel")]
    """
    On a two-dimensional mesh, required: `strain`, for a long body that keeps its thickness. Not allowed on a three-dimensional mesh.
    """


class PlaneModel(RootModel[Literal["stress", "strain"]]):
    root: Annotated[Literal["stress", "strain"], Field(title="PlaneModel")]
    """
    On a two-dimensional mesh, required: `stress` for a thin plate loaded in its plane (no out-of-plane stress), `strain` for a long body (no out-of-plane strain). Not allowed on a three-dimensional mesh.
    """


class ElasticSymmetryCondition(BaseModel):
    """A plane of symmetry, in any direction: the body does not move through it, and nothing holds it back along it. The boundary must lie in one plane."""

    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["symmetry"]


class PlasticPlaneModel(RootModel[Literal["strain"]]):
    root: Annotated[Literal["strain"], Field(title="PlasticPlaneModel")]
    """
    On a two-dimensional mesh, required: `strain`, for a long body that keeps its thickness. Not allowed on a three-dimensional mesh.
    """


class SlipCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["slip"]


class UnknownQuantity(
    RootModel[
        Literal[
            "length",
            "time",
            "temperature",
            "temperature_difference",
            "density",
            "thermal_conductivity",
            "specific_heat_capacity",
            "thermal_expansion",
            "heat_flux",
            "heat_transfer_coefficient",
            "power_density",
            "stress",
            "force_density",
            "velocity",
            "acceleration",
            "dynamic_viscosity",
            "angle",
            "dimensionless",
        ]
    ]
):
    root: Annotated[
        Literal[
            "length",
            "time",
            "temperature",
            "temperature_difference",
            "density",
            "thermal_conductivity",
            "specific_heat_capacity",
            "thermal_expansion",
            "heat_flux",
            "heat_transfer_coefficient",
            "power_density",
            "stress",
            "force_density",
            "velocity",
            "acceleration",
            "dynamic_viscosity",
            "angle",
            "dimensionless",
        ],
        Field(title="UnknownQuantity"),
    ]
    """
    What the unknown `u` is, which gives it its unit.
    """


class WeakFormIntegral(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    over: Name
    """
    The region of the block, or a boundary region.
    """
    integrand: Annotated[StrictStr, Field(min_length=1, pattern="^[0-9A-Za-z_+\\-*/^(),.\\s]+$")]
    """
    A formula with `v` or `grad(v)` once in every term. Besides the grammar of expressions it has the unknown `u`, the test function `v`, `grad(u)`, `grad(v)`, `dot(a, b)`, `vector(a, b)` or `vector(a, b, c)`, the coefficients by name, and on a boundary its outward unit normal `n`.
    """


class Exchange(BaseModel):
    """One field one block gives the other on the interface."""

    model_config = ConfigDict(
        extra="forbid",
    )
    field: Literal["temperature", "heat_flux", "force", "displacement"]
    """
    `temperature`: that of the block it comes from. `heat_flux`: the heat leaving that block, which enters the other, per unit area. `force`: what a flow exerts on a solid, with its pressure and its viscosity. `displacement`: that of a solid, which moves the boundary of the flow and the fluid on it.
    """
    from_: Annotated[Name, Field(alias="from")]
    """
    The physics block that computes it.
    """


class CouplingAdvanced(BaseModel):
    """Settings omsys otherwise chooses, and records in the run record. The solution should not depend on them, only whether and how fast it is reached, and how values pass between meshes that do not match."""

    model_config = ConfigDict(
        extra="forbid",
    )
    scheme: Literal["serial", "parallel"] | None = None
    """
    `serial`: the blocks take turns, the second using what the first just computed. `parallel`: both compute at the same time, from each other's last values.
    """
    relative_tolerance: Annotated[StrictFloat | None, Field(gt=0.0, lt=1.0)] = None
    """
    `strong` only: a time step is done when the temperature or the displacement exchanged changes by no more than this from one repeat to the next, relative to its norm in kelvin or in metres.
    """
    max_iterations: Annotated[StrictInt | None, Field(ge=1)] = None
    """
    `strong` only: the most times one time step is repeated. A step that needs more fails the run.
    """
    acceleration: Literal["none", "constant", "aitken", "quasi_newton"] | None = None
    """
    `strong` only: how the next guess is made from the last ones.
    """
    relaxation: Annotated[StrictFloat | None, Field(gt=0.0, le=1.0)] = None
    """
    `strong` only: the share of a new value taken into the next guess, for every step with `constant` and for the first with `aitken` and `quasi_newton`.
    """
    mapping: Literal["nearest_neighbor", "rbf"] | None = None
    """
    How a field passes between the two meshes on the interface: from the `nearest_neighbor`, or interpolated with radial basis functions (`rbf`).
    """


class Resources(BaseModel):
    """Resource hints for the run (ADR 0009). User-level limits are enforced separately (ADR 0028)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    ranks: Annotated[StrictInt, Field(ge=1)] = 1
    """
    Number of MPI ranks.
    """
    gpu: StrictBool = False
    """
    Whether to use a GPU.
    """


class BackendOptions(
    RootModel[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            dict[str, Any],
        ]
    ]
):
    root: Annotated[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            dict[str, Any],
        ],
        Field(title="BackendOptions"),
    ]
    """
    Settings for one backend, by backend name, passed to it unchanged as data (ADR 0022, ADR 0028). A case using them is not portable.
    """


class NonlinearSolver(BaseModel):
    """Newton iteration settings, used when the model is nonlinear."""

    model_config = ConfigDict(
        extra="forbid",
    )
    relative_tolerance: Annotated[StrictFloat | None, Field(gt=0.0, lt=1.0)] = None
    absolute_tolerance: Annotated[StrictFloat | None, Field(gt=0.0)] = None
    max_iterations: Annotated[StrictInt | None, Field(ge=1)] = None


class LinearSolver(BaseModel):
    """Linear solver settings."""

    model_config = ConfigDict(
        extra="forbid",
    )
    method: Literal["direct", "iterative"] | None = None
    """
    A direct factorisation or an iterative (Krylov) method.
    """
    preconditioner: Literal["none", "jacobi", "ilu", "amg"] | None = None
    """
    Preconditioner of an iterative method.
    """
    relative_tolerance: Annotated[StrictFloat | None, Field(gt=0.0, lt=1.0)] = None
    max_iterations: Annotated[StrictInt | None, Field(ge=1)] = None


class Quantity(RootModel[StrictFloat | QuantityString | QuantityObject | Placeholder]):
    root: Annotated[
        StrictFloat | QuantityString | QuantityObject | Placeholder, Field(title="Quantity")
    ]
    """
    A physical quantity: a number in SI units, a string of a number followed by a unit (e.g. "2 mm", "20 degC"; the unit must not start with a digit, sign or point), or an object with a value and a unit.
    """


class Point2d(RootModel[list[Quantity]]):
    """A point in 2D; each coordinate is a length."""

    root: Annotated[list[Quantity], Field(max_length=2, min_length=2)]
    """
    A point in 2D; each coordinate is a length.
    """


class Point3d(RootModel[list[Quantity]]):
    """A point in 3D; each coordinate is a length."""

    root: Annotated[list[Quantity], Field(max_length=3, min_length=3)]
    """
    A point in 3D; each coordinate is a length.
    """


class Point(RootModel[Point2d | Point3d]):
    root: Point2d | Point3d


class Disk(BaseModel):
    """A disk in the x-y plane. Names its domain `domain` and its boundary `edge`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    shape: Literal["disk"]
    centre: Point2d
    radius: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]


class Cylinder(BaseModel):
    """A solid circular cylinder in any direction. Names its domain `domain` and its boundaries `start` and `end`, the flat ones, and `side`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    shape: Literal["cylinder"]
    start: Point3d
    """
    The centre of one end.
    """
    end: Point3d
    """
    The centre of the other end.
    """
    radius: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]


class PlateWithHole(BaseModel):
    """A flat plate with a circular hole in its middle, which is the origin. Names its domain `domain` and its boundaries `hole`, `right` and `top`; the whole plate has `left` and `bottom` too, and a quarter has `x_symmetry` (at x = 0) and `y_symmetry` (at y = 0)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    template: Literal["plate_with_hole"]
    part: Annotated[PlatePart, Field(title="PlatePart")]
    """
    `whole`, or the `quarter` with x > 0 and y > 0, for a load that is symmetric about both axes.
    """
    width: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Width of the whole plate, along x.
    """
    height: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Height of the whole plate, along y.
    """
    hole_radius: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Radius of the hole; less than half the width and half the height.
    """


class LBracket(BaseModel):
    """An L-shaped bracket seen from the side, its outer corner at the origin, one leg up along y and the other along x, with a rounded inner corner. Names its domain `domain` and its boundaries `back` (x = 0), `base` (y = 0), `top` and `tip` (the ends of the legs), `inner_vertical`, `inner_horizontal` and `fillet`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    template: Literal["l_bracket"]
    height: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Height of the upright leg, from the outer corner.
    """
    length: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Length of the other leg, from the outer corner.
    """
    thickness: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Thickness of both legs.
    """
    fillet_radius: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Radius of the inner corner; less than what each leg has beyond the thickness.
    """


class PipeSector(BaseModel):
    """A sector of the cross-section of a pipe about the origin, from the x axis towards the y axis. Names its domain `domain` and its boundaries `inner`, `outer`, and `start` (on the x axis) and `end`, the two flat cuts."""

    model_config = ConfigDict(
        extra="forbid",
    )
    template: Literal["pipe_sector"]
    inner_radius: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Radius of the inside.
    """
    outer_radius: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Radius of the outside.
    """
    angle: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "angle"})]
    """
    Angle of the sector, as `90 deg`; more than 0 and less than a full turn.
    """


class Rectangle(BaseModel):
    """An axis-aligned rectangle. Names its domain `domain` and its boundaries `xmin`, `xmax`, `ymin`, `ymax`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    shape: Literal["rectangle"]
    min: Point2d
    max: Point2d


class Box(BaseModel):
    """An axis-aligned box. Names its domain `domain` and its boundaries `xmin`, `xmax`, `ymin`, `ymax`, `zmin`, `zmax`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    shape: Literal["box"]
    min: Point3d
    max: Point3d


class MeshRefinement(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    near: Name
    """
    The region, a boundary or part of the domain, with the smaller elements.
    """
    size: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Target element size on the region; no more than the mesh's own `size`.
    """
    distance: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    How far from the region the size takes to grow, evenly, to the mesh's own `size`.
    """


class SelectionBox(BaseModel):
    """Entities lying entirely inside this axis-aligned box."""

    model_config = ConfigDict(
        extra="forbid",
    )
    min: Point
    max: Point


class SelectBox(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    box: Annotated[SelectionBox, Field(title="SelectionBox")]
    """
    Entities lying entirely inside this axis-aligned box.
    """


class SelectionPlane(BaseModel):
    """Entities lying in the plane (a line in 2D) through `point` with normal `normal`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    point: Point
    normal: Annotated[list[StrictFloat], Field(max_length=3, min_length=2)]
    """
    Normal direction; dimensionless, need not be unit length.
    """


class SelectPlane(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    plane: Annotated[SelectionPlane, Field(title="SelectionPlane")]
    """
    Entities lying in the plane (a line in 2D) through `point` with normal `normal`.
    """


class TableItem(RootModel[list[Quantity]]):
    root: Annotated[list[Quantity], Field(max_length=2, min_length=2)]


class PropertyTable(BaseModel):
    """A property against the temperature, linear between the rows. A temperature outside the table is an error."""

    model_config = ConfigDict(
        extra="forbid",
    )
    table: Annotated[list[TableItem], Field(min_length=2)]
    """
    Rows of a temperature and the property's value there, from the lowest temperature to the highest.
    """


class ScalarField(RootModel[Quantity | Expression]):
    root: Annotated[Quantity | Expression, Field(title="ScalarField")]
    """
    A constant quantity, or an expression in space and time.
    """


class VectorField(BaseModel):
    """A vector by its components along the axes x, y and z, each a constant quantity or an expression. Components left out are 0. The property holding the vector names the dimension of its components."""

    model_config = ConfigDict(
        extra="forbid",
    )
    x: ScalarField | None = None
    y: ScalarField | None = None
    z: ScalarField | None = None


class TemperatureCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["temperature"]
    value: Annotated[ScalarField, Field(json_schema_extra={"x-omsys-dimension": "temperature"})]
    """
    Prescribed temperature.
    """


class HeatFluxCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["heat_flux"]
    value: Annotated[ScalarField, Field(json_schema_extra={"x-omsys-dimension": "heat_flux"})]
    """
    Heat flowing into the domain per unit area.
    """


class ConvectionCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["convection"]
    coefficient: Annotated[
        Quantity, Field(json_schema_extra={"x-omsys-dimension": "heat_transfer_coefficient"})
    ]
    """
    Heat transfer coefficient h; a constant.
    """
    ambient: Annotated[ScalarField, Field(json_schema_extra={"x-omsys-dimension": "temperature"})]
    """
    Ambient temperature T∞.
    """


class DisplacementCondition(BaseModel):
    """At least one of `x`, `y` and `z`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["displacement"]
    x: Annotated[ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "length"})] = (
        None
    )
    """
    Prescribed displacement along x; free if left out.
    """
    y: Annotated[ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "length"})] = (
        None
    )
    """
    Prescribed displacement along y; free if left out.
    """
    z: Annotated[ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "length"})] = (
        None
    )
    """
    Prescribed displacement along z; free if left out.
    """


class TractionCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["traction"]
    value: Annotated[VectorField, Field(json_schema_extra={"x-omsys-dimension": "stress"})]
    """
    Force per unit area, by component.
    """


class PressureCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["pressure"]
    value: Annotated[ScalarField, Field(json_schema_extra={"x-omsys-dimension": "stress"})]
    """
    Pressure pushing on the boundary; negative pulls outward.
    """


class VelocityCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["velocity"]
    value: Annotated[VectorField, Field(json_schema_extra={"x-omsys-dimension": "velocity"})]
    """
    Prescribed velocity, by component; components left out are 0.
    """


class Gravity(BaseModel):
    """An acceleration by component, the same everywhere; components left out are 0."""

    model_config = ConfigDict(
        extra="forbid",
    )
    x: Quantity | None = None
    y: Quantity | None = None
    z: Quantity | None = None


class OpenBoundaryCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["pressure"]
    value: Annotated[ScalarField, Field(json_schema_extra={"x-omsys-dimension": "stress"})]
    """
    Prescribed pressure.
    """


class ValueCondition(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    boundary: Name
    type: Literal["value"]
    value: Annotated[ScalarField, Field(json_schema_extra={"x-omsys-dimension": "of_the_unknown"})]
    """
    Prescribed value of the unknown.
    """


class Coupling(BaseModel):
    """What two physics blocks exchange across an interface, and how strongly they are coupled."""

    model_config = ConfigDict(
        extra="forbid",
    )
    between: Annotated[list[Name], Field(max_length=2, min_length=2)]
    """
    The two physics blocks, by name.
    """
    interface: Name
    """
    The boundary region the two blocks' domains share.
    """
    exchange: Annotated[list[Exchange], Field(max_length=2, min_length=1)]
    """
    The fields exchanged, each with the block it comes from. The other block takes the field as its condition on the interface.
    """
    strength: Literal["one_way", "two_way", "strong"]
    """
    `one_way`: one block acts on the other, which does not act back. `two_way`: both act on each other, each computed once per time step. `strong`: both, repeated within each time step until the exchanged fields no longer change.
    """
    strategy: Literal["partitioned", "monolithic"] = "partitioned"
    """
    `partitioned`: each block has a solver of its own, and they exchange fields through preCICE. `monolithic`: one backend solves both blocks as one system, so the two sides agree without repeating anything; only for `strong`, and for two `heat_transfer` blocks (ADR 0124).
    """
    advanced: CouplingAdvanced | None = None


class OutputTimes(BaseModel):
    """The times to write results at, besides the start and the end: either `every` or `times`. Without it, every time step is written. With a fixed step, each is a whole number of steps from the start."""

    model_config = ConfigDict(
        extra="forbid",
    )
    every: Annotated[Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "time"})] = None
    """
    The time between two outputs.
    """
    times: Annotated[list[Quantity] | None, Field(min_length=1)] = None
    """
    The times, in increasing order.
    """


class CheckpointTimes(BaseModel):
    """When to keep what a later run needs to go on from there, besides the end: either `every` or `times`. Only the latest is kept. Each is a whole number of steps from the start. Without it nothing is kept, and the run cannot be continued."""

    model_config = ConfigDict(
        extra="forbid",
    )
    every: Annotated[Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "time"})] = None
    """
    The time between two checkpoints.
    """
    times: Annotated[list[Quantity] | None, Field(min_length=1)] = None
    """
    The times, in increasing order.
    """


class AdaptiveSteps(BaseModel):
    """Choose each time step so that the error the scheme makes in it stays below a tolerance. The error is estimated by taking each step once whole and once in two halves."""

    model_config = ConfigDict(
        extra="forbid",
    )
    tolerance: Annotated[
        Quantity, Field(json_schema_extra={"x-omsys-dimension": "temperature_difference"})
    ]
    """
    The largest error of one step at any mesh node, such as 0.01 K. The errors of the steps may add up.
    """
    min_step: Annotated[Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "time"})] = (
        None
    )
    """
    The shortest step allowed; a run that needs a shorter one stops with an error. Default: a millionth of the run.
    """
    max_step: Annotated[Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "time"})] = (
        None
    )
    """
    The longest step allowed. Default: the whole run.
    """


class BuiltInShape(RootModel[Rectangle | Disk | Box | Cylinder]):
    root: Annotated[Rectangle | Disk | Box | Cylinder, Field(title="BuiltInShape")]


class ShapePart(BaseModel):
    """A shape with a name, and what it does to the parts before it: one of `add`, `subtract` and `intersect`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    name: Name
    add: BuiltInShape | None = None
    """
    Join this shape to the parts before it.
    """
    subtract: BuiltInShape | None = None
    """
    Cut this shape out of the parts before it.
    """
    intersect: BuiltInShape | None = None
    """
    Keep only what lies in this shape too.
    """


class GeneratedMesh(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    generator: Literal["gmsh"]
    """
    Mesh generator. Only gmsh in v0.1.
    """
    size: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "length"})]
    """
    Target element size.
    """
    order: Literal[1, 2] = 1
    """
    Element order.
    """
    refine: Annotated[list[MeshRefinement] | None, Field(min_length=1)] = None
    """
    Smaller elements near named regions (ADR 0101). Where several apply, the smallest size counts.
    """
    leave_out: Annotated[list[Name] | None, Field(min_length=1)] = None
    """
    Domains of the geometry that are left out on purpose: they get no cells, and the boundaries they share with the rest become outer boundaries (ADR 0111).
    """


class Selector(RootModel[SelectPhysicalGroup | SelectTags | SelectBox | SelectPlane]):
    root: Annotated[
        SelectPhysicalGroup | SelectTags | SelectBox | SelectPlane, Field(title="Selector")
    ]
    """
    How the region's entities are picked (ADR 0024).
    """


class MaterialProperty(RootModel[Quantity | PropertyExpression | PropertyTable]):
    root: Annotated[Quantity | PropertyExpression | PropertyTable, Field(title="MaterialProperty")]
    """
    A constant quantity, a formula in the position or the temperature, or a table against the temperature (ADR 0110).
    """


class HeatTransferBc(RootModel[TemperatureCondition | HeatFluxCondition | ConvectionCondition]):
    root: Annotated[
        TemperatureCondition | HeatFluxCondition | ConvectionCondition,
        Field(title="HeatTransferBoundaryCondition"),
    ]


class LinearElasticityBc(
    RootModel[
        DisplacementCondition | ElasticSymmetryCondition | TractionCondition | PressureCondition
    ]
):
    root: Annotated[
        DisplacementCondition | ElasticSymmetryCondition | TractionCondition | PressureCondition,
        Field(title="LinearElasticityBoundaryCondition"),
    ]


class Plasticity(BaseModel):
    """Small deformations of a solid that yields, such as a metal, under loads that follow each other (catalog entry `plasticity`)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["plasticity"]
    region: Name | None = None
    """
    The domain region the physics applies to.
    """
    material: Name | None = None
    """
    Name of a material in `materials`.
    """
    materials: DomainMaterials | None = None
    model: Literal["von_mises"]
    """
    When the material yields and how it hardens. `von_mises`: the von Mises criterion with linear isotropic hardening.
    """
    plane: Annotated[PlasticPlaneModel | None, Field(title="PlasticPlaneModel")] = None
    """
    On a two-dimensional mesh, required: `strain`, for a long body that keeps its thickness. Not allowed on a three-dimensional mesh.
    """
    body_force: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "force_density"})
    ] = None
    """
    Body force per unit volume f, such as density times gravity. Default 0.
    """
    boundary_conditions: list[LinearElasticityBc] | None = None
    """
    Conditions on boundary regions. Boundaries without a condition are free of traction.
    """


class IncompressibleFlowBc(RootModel[VelocityCondition | SlipCondition | OpenBoundaryCondition]):
    root: Annotated[
        VelocityCondition | SlipCondition | OpenBoundaryCondition,
        Field(title="IncompressibleFlowBoundaryCondition"),
    ]


class ThermalFlowBc(
    RootModel[
        VelocityCondition
        | SlipCondition
        | OpenBoundaryCondition
        | TemperatureCondition
        | HeatFluxCondition
    ]
):
    root: Annotated[
        VelocityCondition
        | SlipCondition
        | OpenBoundaryCondition
        | TemperatureCondition
        | HeatFluxCondition,
        Field(title="ThermalFlowBoundaryCondition"),
    ]


class WeakFormBc(RootModel[ValueCondition]):
    root: Annotated[ValueCondition, Field(title="WeakFormBoundaryCondition")]


class TimeStepping(BaseModel):
    """Time stepping for a transient run, with a fixed step unless `adaptive` is given."""

    model_config = ConfigDict(
        extra="forbid",
    )
    start: Annotated[Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "time"})] = None
    """
    Start time. Default 0.
    """
    end: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "time"})]
    """
    End time; greater than `start`.
    """
    step: Annotated[Quantity, Field(json_schema_extra={"x-omsys-dimension": "time"})]
    """
    Time step; positive and at most `end - start`, which it divides into whole steps. With `adaptive`, the first step.
    """
    output: OutputTimes | None = None
    adaptive: AdaptiveSteps | None = None
    checkpoints: CheckpointTimes | None = None
    scheme: Literal["implicit_euler", "bdf2", "crank_nicolson"] = "implicit_euler"
    """
    Time integration scheme.
    """


class CombinedShapes(BaseModel):
    """Built-in shapes put together in the order given, all in 2D or all in 3D. Names the result `domain`. Each boundary has the name of the part whose side it lies on and of that side, such as `plate_xmin` or `hole_edge`. Sides of several parts that lie in one plane and meet become one boundary, which has the name of each."""

    model_config = ConfigDict(
        extra="forbid",
    )
    parts: Annotated[list[ShapePart], Field(min_length=2)]
    """
    The first part is one to `add`.
    """


class Mesh(RootModel[GeneratedMesh | MeshFile]):
    root: Annotated[GeneratedMesh | MeshFile, Field(title="Mesh")]
    """
    A mesh generated from `geometry`, or an existing mesh file.
    """


class Region(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    dim: Literal["boundary", "domain"]
    """
    Whether the region is a boundary or part of the domain.
    """
    select: Selector


class Material(
    RootModel[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            MaterialProperty,
        ]
    ]
):
    root: Annotated[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            MaterialProperty,
        ],
        Field(min_length=1, title="Material"),
    ]
    """
    Material properties by property name. Required properties, their dimensions, and whether one may vary with position or temperature come from the physics catalog.
    """


class HeatTransfer(BaseModel):
    """Heat conduction in a solid (catalog entry `heat_transfer`)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["heat_transfer"]
    region: Name | None = None
    """
    The domain region the physics applies to.
    """
    material: Name | None = None
    """
    Name of a material in `materials`.
    """
    materials: DomainMaterials | None = None
    source: Annotated[
        ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "power_density"})
    ] = None
    """
    Volumetric heat source Q. Default 0.
    """
    initial_temperature: Annotated[
        ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "temperature"})
    ] = None
    """
    Initial temperature T0, used by transient runs.
    """
    boundary_conditions: list[HeatTransferBc] | None = None
    """
    Conditions on boundary regions. Boundaries without a condition are insulated.
    """


class Hyperelasticity(BaseModel):
    """Large deformations of a rubber-like, isotropic solid at rest (catalog entry `hyperelasticity`)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["hyperelasticity"]
    region: Name | None = None
    """
    The domain region the physics applies to.
    """
    material: Name | None = None
    """
    Name of a material in `materials`.
    """
    materials: DomainMaterials | None = None
    model: Literal["neo_hookean"]
    """
    How the stress follows from the deformation. `neo_hookean`: the compressible neo-Hookean model.
    """
    plane: Annotated[LargePlaneModel | None, Field(title="LargePlaneModel")] = None
    """
    On a two-dimensional mesh, required: `strain`, for a long body that keeps its thickness. Not allowed on a three-dimensional mesh.
    """
    body_force: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "force_density"})
    ] = None
    """
    Body force f per unit of undeformed volume. Default 0.
    """
    boundary_conditions: list[LinearElasticityBc] | None = None
    """
    Conditions on boundary regions. Boundaries without a condition are free of traction.
    """


class LinearElasticity(BaseModel):
    """Small deformations of a linear elastic, isotropic solid at rest (catalog entry `linear_elasticity`)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["linear_elasticity"]
    region: Name | None = None
    """
    The domain region the physics applies to.
    """
    material: Name | None = None
    """
    Name of a material in `materials`.
    """
    materials: DomainMaterials | None = None
    plane: Annotated[PlaneModel | None, Field(title="PlaneModel")] = None
    """
    On a two-dimensional mesh, required: `stress` for a thin plate loaded in its plane (no out-of-plane stress), `strain` for a long body (no out-of-plane strain). Not allowed on a three-dimensional mesh.
    """
    body_force: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "force_density"})
    ] = None
    """
    Body force per unit volume f, such as density times gravity. Default 0.
    """
    initial_displacement: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "length"})
    ] = None
    """
    Displacement at the start of a run in time, by component; components left out are 0.
    """
    initial_velocity: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "velocity"})
    ] = None
    """
    Velocity at the start of a run in time, by component; components left out are 0. On a boundary held by a condition, the condition's own velocity holds.
    """
    temperature: Annotated[
        ScalarField | FieldOfBlock | None,
        Field(json_schema_extra={"x-omsys-dimension": "temperature"}),
    ] = None
    """
    The body's temperature T, which makes it expand or shrink: a value, an expression in x, y, z and, in time, t, or `{from: BLOCK}` for the temperature that a `heat_transfer` block of the case on the same region computes. It needs `reference_temperature` and the material's `thermal_expansion`. Without it, the body stays at its reference temperature.
    """
    reference_temperature: Annotated[
        Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "temperature"})
    ] = None
    """
    The temperature T_ref at which the body, with no load and held nowhere, has no stress and the shape of the geometry. Given together with `temperature`.
    """
    boundary_conditions: list[LinearElasticityBc] | None = None
    """
    Conditions on boundary regions. Boundaries without a condition are free of traction.
    """


class IncompressibleFlow(BaseModel):
    """Laminar flow of an incompressible Newtonian fluid, steady or in time (catalog entry `incompressible_flow`)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["incompressible_flow"]
    region: Name
    """
    The domain region the physics applies to.
    """
    material: Name
    """
    Name of a material in `materials`.
    """
    initial_velocity: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "velocity"})
    ] = None
    """
    Velocity at the start of a run in time, by component; components left out are 0.
    """
    boundary_conditions: Annotated[list[IncompressibleFlowBc], Field(min_length=1)]
    """
    Conditions on boundary regions. Every boundary needs one: `velocity`, `slip` or `pressure`; there is no default.
    """


class ThermalFlow(BaseModel):
    """Laminar flow of an incompressible fluid that carries heat, in time (catalog entry `thermal_flow`)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["thermal_flow"]
    region: Name
    """
    The domain region the physics applies to.
    """
    material: Name
    """
    Name of a material in `materials`.
    """
    initial_velocity: Annotated[
        VectorField | None, Field(json_schema_extra={"x-omsys-dimension": "velocity"})
    ] = None
    """
    Velocity at the start, by component; components left out are 0.
    """
    initial_temperature: Annotated[
        ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "temperature"})
    ] = None
    """
    Temperature at the start.
    """
    gravity: Annotated[
        Gravity | None, Field(json_schema_extra={"x-omsys-dimension": "acceleration"})
    ] = None
    """
    The acceleration of gravity g, which makes warm fluid rise (the Boussinesq approximation): `{ y: -9.81 m/s^2 }`. It needs `reference_temperature` and the material's `volumetric_expansion`. Without it, the temperature does not act on the flow.
    """
    reference_temperature: Annotated[
        Quantity | None, Field(json_schema_extra={"x-omsys-dimension": "temperature"})
    ] = None
    """
    The temperature T_ref at which the fluid has the density given, and no buoyancy. Given together with `gravity`.
    """
    boundary_conditions: Annotated[list[ThermalFlowBc], Field(min_length=1)]
    """
    Conditions on boundary regions. Every boundary needs one on the flow: `velocity`, `slip` or `pressure`. Boundaries without `temperature` or `heat_flux` let no heat through by conduction.
    """


class WeakForm(BaseModel):
    """An equation of the user's own, stated as a weak form (catalog entry `weak_form`, ADR 0129)."""

    model_config = ConfigDict(
        extra="forbid",
    )
    type: Literal["weak_form"]
    region: Name
    """
    The domain region the equation holds on.
    """
    quantity: Annotated[UnknownQuantity, Field(title="UnknownQuantity")]
    """
    What the unknown `u` is, which gives it its unit.
    """
    coefficients: (
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            Quantity,
        ]
        | None
    ) = None
    """
    The constants the integrands use, by name, each with its unit. A number without a unit has no dimension.
    """
    integrals: Annotated[list[WeakFormIntegral], Field(min_length=1)]
    """
    The integrals whose sum is zero for every test function `v`.
    """
    initial_guess: Annotated[
        ScalarField | None, Field(json_schema_extra={"x-omsys-dimension": "of_the_unknown"})
    ] = None
    """
    Where the iteration of a form that is not linear in `u` starts. Default 0.
    """
    boundary_conditions: list[WeakFormBc] | None = None
    """
    Values of the unknown on boundary regions. Elsewhere the integrals alone say what happens.
    """


class Solver(BaseModel):
    """Solver settings common to every backend (ADR 0022, ADR 0055). A run is transient when `time` is given, steady otherwise. Settings left out are chosen by omsys or the backend, and recorded in the run record."""

    model_config = ConfigDict(
        extra="forbid",
    )
    time: TimeStepping | None = None
    nonlinear: NonlinearSolver | None = None
    linear: LinearSolver | None = None
    backend_options: Annotated[BackendOptions | None, Field(title="BackendOptions")] = None
    """
    Settings for one backend, by backend name, passed to it unchanged as data (ADR 0022, ADR 0028). A case using them is not portable.
    """


class Geometry(
    RootModel[
        GeometryFile
        | Rectangle
        | Disk
        | Box
        | Cylinder
        | CombinedShapes
        | PlateWithHole
        | LBracket
        | PipeSector
    ]
):
    root: Annotated[
        GeometryFile
        | Rectangle
        | Disk
        | Box
        | Cylinder
        | CombinedShapes
        | PlateWithHole
        | LBracket
        | PipeSector,
        Field(title="Geometry"),
    ]
    """
    What Gmsh meshes: a CAD or .geo file, a built-in shape, several shapes combined, or a template of a common part (ADR 0024, ADR 0117, ADR 0123). Required when the mesh is generated.
    """


class PhysicsBlock(
    RootModel[
        HeatTransfer
        | LinearElasticity
        | Hyperelasticity
        | Plasticity
        | IncompressibleFlow
        | ThermalFlow
        | WeakForm
    ]
):
    root: Annotated[
        HeatTransfer
        | LinearElasticity
        | Hyperelasticity
        | Plasticity
        | IncompressibleFlow
        | ThermalFlow
        | WeakForm,
        Field(title="PhysicsBlock"),
    ]
    """
    One physics from the catalog, selected by `type`.
    """


class CaseFile(BaseModel):
    """An omsys case file, schema omsys/v0.1: a solver-neutral description of a simulation problem. See ADR 0046 and ADR 0047 for the decisions behind this schema; physics catalog entries carry their catalog data in `x-omsys-catalog`. Quantities may carry units; properties holding a quantity name their expected dimension in `x-omsys-dimension`."""

    model_config = ConfigDict(
        extra="forbid",
    )
    schema_: Annotated[Literal["omsys/v0.1"], Field(alias="schema")]
    """
    Schema version this file is written against.
    """
    problem: Problem
    parameters: Annotated[Parameters | None, Field(title="Parameters")] = None
    """
    Named values for placeholders (ADR 0063). A placeholder is a string that is exactly `${name}`, quoted inside `{ }` or `[ ]`; it may stand wherever a quantity goes, and is replaced by the parameter's value after the file passes this schema and before anything else is checked. A parameter is a number or a string, such as a quantity with its unit; it holds no placeholder. Placeholders elsewhere, or inside a longer string, are errors, and so is a placeholder naming no parameter.
    """
    geometry: Geometry | None = None
    mesh: Mesh
    regions: (
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            Region,
        ]
        | None
    ) = None
    """
    Named regions defined in addition to those from built-in shapes and physical groups.
    """
    materials: (
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            Material | MaterialFile,
        ]
        | None
    ) = None
    """
    Materials by name, each inline or read from a material file. Assigned to regions by the physics section.
    """
    physics: Annotated[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            PhysicsBlock,
        ],
        Field(max_length=2, min_length=1),
    ]
    """
    Physics from the catalog, by a name of your choice: one, or two joined by `coupling`.
    """
    coupling: Annotated[
        dict[
            Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", strict=True)],
            Coupling,
        ]
        | None,
        Field(max_length=1, min_length=1),
    ] = None
    """
    How two physics blocks act on each other across a boundary they share, by a name of your choice (ADR 0089). Required with two physics blocks.
    """
    resources: Resources | None = None
    solver: Solver | None = None
