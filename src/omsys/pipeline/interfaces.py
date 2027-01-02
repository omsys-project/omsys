"""Public interfaces implemented by adapters: the backend contract ``omsys-backend/v1``.

Together with ``omsys.model``, this module is the only part of omsys that
adapters, including third-party ones, may import (ADR 0021). It defines:

- the six steps every backend implements (ADR 0016, ADR 0039, ADR 0051):
  ``capabilities``, ``validate``, ``translate``, ``run``, ``collect`` and ``diagnostics``;
- the interfaces of meshers and result writers;
- the messages those steps take and return.

Every step is stateless: it receives everything it needs as arguments, so the
isolated runner can run each step in a separate process (ADR 0012). Every message
is a frozen Pydantic model that round-trips through JSON (``to_json``/``from_json``).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol, Self, runtime_checkable

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    field_serializer,
)

from omsys.model.catalog import CATALOG_KEY, catalog_entries, character_of
from omsys.model.errors import ErrorCode, Issue, register
from omsys.model.expressions import ExpressionNode, variables_of
from omsys.model.generated import plain
from omsys.model.generated.omsys_v0_1 import CaseFile, PropertyTable, WeakForm
from omsys.model.pointers import escape
from omsys.model.weak_forms import is_linear

if TYPE_CHECKING:
    from omsys.model.validation import ValidationResult

CONTRACT_VERSION = "omsys-backend/v1"
"""The version of this contract. Adapters declare it in their manifest."""

BACKENDS_ENTRY_POINT_GROUP = "omsys.backends"
"""Entry point group through which installed backends are found (ADR 0016)."""

ContractStep = Literal[
    "capabilities", "validate", "translate", "run", "collect", "diagnostics", "integrate"
]
CONTRACT_STEPS: tuple[ContractStep, ...] = (
    "capabilities",
    "validate",
    "translate",
    "run",
    "collect",
    "diagnostics",
)
"""The steps of a backend that solves fields. One that solves dynamic systems has
``capabilities`` and ``integrate`` (ADR 0130)."""

Analysis = Literal["steady", "transient"]
ProblemKind = Literal["field", "dynamic_system"]
"""The kinds of problem a case may state (ADR 0035)."""
NeutralResultFormat = Literal["vtkhdf", "xdmf"]
"""Result formats every run produces (ADR 0014)."""
MeshFormat = Literal["msh4", "xdmf"]
"""The neutral mesh formats (ADR 0014)."""
Platform = Literal["linux-64", "linux-aarch64", "osx-64", "osx-arm64", "win-64"]
"""Operating system and processor, named as conda names its platforms."""
Linearity = Literal["linear", "nonlinear"]
"""Whether a problem is linear in its unknowns (ADR 0036)."""
EquationType = Literal["elliptic", "parabolic", "hyperbolic", "unclassified"]
"""The kinds of equation in a catalog entry's mathematical character (ADR 0036). An equation of
the user's own is ``unclassified`` (ADR 0129)."""

MANIFEST_SCHEMA_ID = "https://omsys-project.github.io/omsys/schemas/manifest-v1.schema.json"


class Message(BaseModel):
    """Base of every contract message: immutable, strict, no unknown keys."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    def to_json(self) -> str:
        """Serialize to JSON, the form that crosses process boundaries."""
        return self.model_dump_json(exclude_unset=False)

    @classmethod
    def from_json(cls, text: str | bytes) -> Self:
        """Read a message written by ``to_json``, validating it."""
        return cls.model_validate_json(text)

    @classmethod
    def from_json_value(cls, value: JsonValue) -> Self:
        """Read a message from parsed JSON, with the same rules as ``from_json``."""
        return cls.model_validate_json(json.dumps(value, allow_nan=False))


def _issue_from_json(value: Any) -> Any:
    if isinstance(value, dict):
        fields = dict(value)
        if "alternatives" in fields:
            fields["alternatives"] = tuple(fields["alternatives"])
        return Issue(**fields)
    return value


IssueMessage = Annotated[
    Issue,
    BeforeValidator(_issue_from_json),
    PlainSerializer(lambda issue: issue.to_dict(), return_type=dict[str, Any]),
]
"""An issue in a message, written as in the ``omsys-output/v1`` JSON (ADR 0050)."""


class CheckReport(Message):
    """The issues a check found, returned by ``validate``."""

    issues: list[IssueMessage] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when no issue is an error."""
        return not any(issue.severity == "error" for issue in self.issues)


# --- the case in SI ------------------------------------------------------------


class ExpressionConversion(Message):
    """An expression as backends receive it: its tree, and how to bring its result to SI.

    The result in SI is ``scale * value + offset``, where ``value`` is the tree evaluated
    with x, y, z in metres and t in seconds (ADR 0056).
    """

    dimension: str
    scale: float
    offset: float = 0.0
    formula: str
    """The formula as written, for reports; backends use ``tree``."""
    tree: ExpressionNode


class SolverChoices(Message):
    """Solver settings omsys chose where the case says nothing (ADR 0080).

    A backend whose manifest has ``solver_choices`` applies each one the case leaves
    out, and records it with ``chosen_by``; a setting the case gives always wins.
    """

    linear_method: Literal["direct", "iterative"] | None = None
    time_scheme: Literal["implicit_euler", "bdf2", "crank_nicolson"] | None = None
    chosen_by: Literal["character", "retry"] = "character"
    """From the mathematical character, or an alternative after a failed attempt."""
    reason: str = ""


CouplingField = Literal["temperature", "heat_flux", "force", "displacement"]
"""The fields two physics blocks can exchange (ADR 0089, ADR 0125)."""


class CouplingPart(Message):
    """What one physics block does in a coupled run (ADR 0091).

    The block is a participant of preCICE. Its solver gives preCICE the points of the
    interface, each once, and in every time step reads what it ``takes`` there, solves,
    and writes what it ``gives``. It repeats the step for as long as preCICE asks it to.
    """

    pointer: str
    """JSON pointer to the coupling in the case; also names the condition it stands for."""
    participant: str
    """The block's name, and the participant's."""
    interface: str
    """The boundary region the block shares with the other."""
    mesh: str
    """What preCICE calls the block's points of the interface."""
    meshes: dict[CouplingField, str] = Field(default_factory=dict)
    """The fields whose points are a mesh of their own, and preCICE's name for it: a flow knows
    the force on the middle of a face and takes the displacement at its corners (ADR 0125)."""
    takes: dict[CouplingField, str] = Field(default_factory=dict)
    """Each field the block gets as its condition on the interface, and preCICE's name for it.
    A heat flux is positive into the block. A force is given for each point, as the sum of what
    acts around it, in N, or N/m in 2D; a displacement is in metres."""
    gives: dict[CouplingField, str] = Field(default_factory=dict)
    """Each field the block computes for the other, and preCICE's name for it. A heat flux
    is positive out of the block, and a force is what the block exerts on the other."""
    steps: int = Field(ge=1)
    """The number of time steps, which both blocks take together."""
    configuration: Path | None = None
    """preCICE's configuration, which the core writes; None until the run starts."""
    port: int | None = None
    """The TCP port the solver is to wait for the other on, when its manifest says it
    ``listens``."""


PropertyForm = Literal["constant", "position", "temperature"]
"""What a material property depends on: nothing, the position, or the temperature (ADR 0110)."""


class GivenField(Message):
    """A field another physics block of the case computed on the same mesh (ADR 0109)."""

    block: str
    """The physics block that computed it."""
    field: str
    """The name of the result field."""
    file: Path
    """Its result file, in the VTKHDF form every backend writes. In a dry run nothing is
    computed, and the file does not exist."""


class Checkpoint(Message):
    """What a run in time kept for a later run to go on from (ADR 0134)."""

    time: float
    file: Path
    """In the backend's own form: only the backend that wrote it reads it."""


CHECKPOINT_FILE = "checkpoint.json"
"""The file in the native case in which an engine names its latest checkpoint, a
:class:`Checkpoint` whose ``file`` is relative to the native case. It is replaced whole, and only
once the checkpoint is: omsys reads it however the run ended (ADR 0134)."""


class SICase(Message):
    """The case as backends receive it: every number in SI (ADR 0013, ADR 0051).

    ``case`` is a valid case file whose quantities are plain SI numbers. Expressions
    keep the formula the user wrote; their result is in the user's unit and must be
    converted with the entry for their JSON pointer in ``expressions``.
    """

    case: CaseFile
    expressions: dict[str, ExpressionConversion] = Field(default_factory=dict)
    """Conversion for each expression, by the JSON pointer of the expression."""
    case_hash: str
    """SHA-256 of the canonical JSON of the SI case and conversions, for the run record."""
    source_directory: Path | None = None
    """Directory of the case file; file paths in the case are relative to it."""
    choices: SolverChoices | None = None
    """Solver settings omsys chose for what the case leaves out (ADR 0080); not part of
    ``case_hash``, which is the case's own."""
    coupling: CouplingPart | None = None
    """This block's part in a coupled run. ``case`` then holds this block only, and no
    ``coupling`` section: each backend gets one physics block, as in any other run."""
    given: dict[str, GivenField] = Field(default_factory=dict)
    """The fields this block takes from blocks solved before it, by the JSON pointer of the
    input that says ``from``. ``case`` then holds this block only."""
    continued: Checkpoint | None = None
    """Where the run starts when it continues another: at this time, which the steps of the
    case reach, from this file, on the mesh that run had. Results start there too. Not part
    of ``case_hash``."""

    @property
    def monolithic(self) -> bool:
        """Whether ``case`` holds two physics blocks to solve as one system (ADR 0124).

        It then keeps its ``coupling`` section. The unknown is continuous across the
        interface and so is its flux, and both blocks share each result field.
        """
        return any(c.strategy == "monolithic" for c in (self.case.coupling or {}).values())

    def domains(self, block: str) -> dict[str, str]:
        """Return the material of each domain region of a physics block (ADR 0111)."""
        physics = {plain(name): b.root for name, b in self.case.physics.items()}[block]
        several = getattr(physics, "materials", None)
        if several is not None:
            return {plain(region): plain(material) for region, material in plain(several).items()}
        # A weak form has no material, and its domain the empty name (ADR 0129).
        return {plain(physics.region): plain(getattr(physics, "material", ""))}

    def property_form(self, material: str, name: str) -> PropertyForm:
        """Return what a material's property depends on (ADR 0110)."""
        given = plain((self.case.materials or {})[material])
        found = plain(given.get(name)) if isinstance(given, dict) else None
        if isinstance(found, PropertyTable):
            return "temperature"
        conversion = self.expressions.get(f"/materials/{escape(material)}/{escape(name)}")
        if conversion is None:
            return "constant"
        return "temperature" if "T" in variables_of(conversion.tree) else "position"

    def changing_properties(self, block: str) -> list[str]:
        """Return the properties that depend on the temperature a physics block solves for."""
        physics = {plain(name): b.root for name, b in self.case.physics.items()}[block]
        materials = set(self.domains(block).values())
        names = catalog_entries()[physics.type][CATALOG_KEY]["material_properties"]
        return [
            prop["name"]
            for prop in names
            if "temperature" in prop.get("varies_with", [])
            and any(self.property_form(m, prop["name"]) == "temperature" for m in materials)
        ]

    def character(self, block: str) -> dict[str, Any] | None:
        """Return the mathematical character of a physics block, None if it has none.

        That of the catalog, made nonlinear where a property depends on the unknown (ADR 0110)
        or a weak form is not linear in it (ADR 0129).
        """
        physics = {plain(name): b.root for name, b in self.case.physics.items()}[block]
        found = character_of(physics.type, self.analysis, self.changing_properties(block))
        if found is None or not isinstance(physics, WeakForm):
            return found
        written = physics.model_dump(mode="json", exclude_unset=True)
        linear = is_linear(written)
        return found | {"linearity": "linear" if linear else "nonlinear"}

    @property
    def analysis(self) -> Analysis:
        """Whether the case asks for a steady or a transient run (ADR 0055)."""
        solver = self.case.solver
        return "transient" if solver is not None and solver.time is not None else "steady"

    def resolve(self, path: str) -> Path:
        """Return a file path from the case, resolved against the case file's directory."""
        candidate = Path(path)
        if candidate.is_absolute() or self.source_directory is None:
            return candidate
        return self.source_directory / candidate

    @field_serializer("case")
    def _dump_case(self, case: CaseFile) -> dict[str, Any]:
        # Written as a case file: schema key names, and no keys the user left out.
        dumped: dict[str, Any] = case.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return dumped

    @classmethod
    def from_validation(
        cls, result: ValidationResult, source_directory: Path | None = None
    ) -> SICase:
        """Build the SI case from a successful validation of a case file."""
        if not result.ok or result.si is None:
            raise ValueError("the case has errors; only a valid case can be given to a backend")
        if result.kind != "field":
            raise ValueError(f"a case of the kind {result.kind!r} is not a field problem")
        expressions = {
            c.pointer: ExpressionConversion(
                dimension=c.dimension,
                scale=c.conversion.scale,
                offset=c.conversion.offset,
                formula=c.original["expression"],
                tree=result.expressions[c.pointer],
            )
            for c in result.conversions
            if c.si_value is None
        }
        canonical = json.dumps(
            {
                "case": result.si,
                "expressions": {p: e.model_dump() for p, e in sorted(expressions.items())},
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return cls(
            case=CaseFile.model_validate(result.si),
            expressions=expressions,
            case_hash=hashlib.sha256(canonical.encode()).hexdigest(),
            source_directory=source_directory,
        )


class SystemState(Message):
    """A state of a dynamic system, in SI (ADR 0130)."""

    initial: float
    scale: float = Field(gt=0)
    """A typical size: an error below the tolerance times this does not matter."""
    unit: str
    """Its SI unit, as it is written."""
    rate: str
    """How fast it changes: an expression of the states, the constants and ``t``, in SI."""


class SISystem(Message):
    """A dynamic system as backends receive it: every number in SI (ADR 0130)."""

    states: dict[str, SystemState]
    constants: dict[str, float] = Field(default_factory=dict)
    start: float
    end: float
    every: float = Field(gt=0)
    """The time between two written results; the end is written too."""
    tolerance: float = Field(gt=0)
    """The largest error of a time step, relative to the size of each state."""
    case_hash: str
    """SHA-256 of the canonical JSON of the system in SI, for the run record."""

    @classmethod
    def from_validation(cls, result: ValidationResult) -> SISystem:
        """Build the system from a successful validation of its case file."""
        if not result.ok or result.si is None or result.kind != "dynamic_system":
            raise ValueError("only a valid dynamic system can be given to a backend")
        canonical = json.dumps(result.si, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        return cls.model_validate(
            {k: v for k, v in result.si.items() if k != "kind"} | {"case_hash": digest}
        )


# --- capabilities ----------------------------------------------------------------


class CouplingSupport(Message):
    """The part a backend can play in a coupled run, for one physics (ADR 0091)."""

    takes: list[CouplingField]
    """The fields it can get as its condition on the interface."""
    gives: list[CouplingField]
    """The fields it can compute on the interface for the other solver."""
    listens: bool = False
    """Whether the other solver must connect to it, on a port omsys chooses: true for a
    solver in a container without a network, which can connect to nothing."""


TimeSteppingOption = Literal["output", "adaptive", "checkpoints"]
"""The optional parts of `solver.time`, by their names in the case (ADR 0120, ADR 0134)."""


class PhysicsSupport(Message):
    """What a backend supports of one physics catalog entry."""

    boundary_conditions: list[str]
    """Boundary condition types, as named in the catalog."""
    analyses: list[Analysis]
    coupling: CouplingSupport | None = None
    """What it can exchange with another solver through preCICE; None when it cannot be
    coupled (ADR 0091)."""
    monolithic: bool = False
    """Whether it solves two blocks of this physics as one system; a case that asks for it is
    refused otherwise (ADR 0124)."""
    properties: list[PropertyForm] = Field(default=["constant"])
    """What its material properties may depend on; a case with another form is refused
    (ADR 0110)."""
    several_domains: bool = False
    """Whether it is solved on several domains, each with a material of its own; a case with
    more than one is refused otherwise (ADR 0111)."""
    features: list[str] = Field(default_factory=list)
    """The optional parts of the physics it solves, by their names under ``features`` in the
    catalog entry, such as ``thermal_expansion``. A case that uses another is refused
    (ADR 0108)."""
    time_stepping: list[TimeSteppingOption] = Field(default_factory=list)
    """What it offers besides a fixed step with every step written: chosen times to write at,
    steps that adapt, and checkpoints, which it must also be able to start from. A case that
    asks for another is refused (ADR 0120, ADR 0134)."""


class CharacterSupport(Message):
    """The mathematical characters a backend can solve (ADR 0036, ADR 0067)."""

    linearity: list[Linearity] = Field(min_length=1, json_schema_extra={"uniqueItems": True})
    types: list[EquationType] = Field(min_length=1, json_schema_extra={"uniqueItems": True})
    """Elliptic (steady), parabolic (diffusive transient), hyperbolic (waves), unclassified (a
    weak form of the user's own)."""


class Manifest(Message):
    """A backend's capability manifest (ADR 0008, ADR 0067), returned by ``capabilities()``."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    """The name users select the backend by, e.g. ``fenicsx``."""
    version: str
    """Version of the adapter."""
    contract: str
    """The contract version implemented; must equal ``CONTRACT_VERSION``."""
    engine: str
    """Engine name and version, e.g. ``dolfinx 0.10.0``."""
    methods: list[str]
    """Discretisation methods, e.g. ``fem``."""
    physics: dict[str, PhysicsSupport]
    """Supported physics, by catalog entry name."""
    mesh_formats: list[MeshFormat]
    parallel: bool
    """Whether the backend runs on more than one MPI rank (ADR 0009)."""
    gpu: bool = False
    solver_choices: bool = False
    """Whether ``translate`` applies ``SICase.choices`` where the case says nothing, and
    records who chose each setting (ADR 0080)."""
    dry_run: bool = False
    """Whether ``run`` can count the unknowns of each system without solving, when asked
    with ``Resources.count_only`` (ADR 0078)."""
    platforms: list[Platform] = Field(min_length=1, json_schema_extra={"uniqueItems": True})
    """Platforms the backend runs on (ADR 0030)."""
    characters: CharacterSupport
    """Mathematical characters it can solve, matched against the case's (ADR 0036)."""
    kinds: list[ProblemKind] = Field(default=["field"], min_length=1)
    """The kinds of problem it solves (ADR 0035, ADR 0130)."""


def manifest_schema() -> dict[str, Any]:
    """Return the JSON Schema of manifests, ``omsys-manifest/v1``, made from :class:`Manifest`."""
    schema = Manifest.model_json_schema()
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": MANIFEST_SCHEMA_ID,
        **schema,
        "title": "OmsysBackendManifest",
        "description": f"A backend's capability manifest for contract {CONTRACT_VERSION} "
        "(ADR 0008, ADR 0051, ADR 0067).",
    }


class Resources(Message):
    """Resources for one run (ADR 0009, ADR 0028)."""

    ranks: int = Field(default=1, ge=1)
    gpu: bool = False
    wall_time: float | None = Field(default=None, gt=0)
    """Wall-time limit in seconds, if any."""
    count_only: bool = False
    """A dry run (ADR 0078): set up each system the case needs, report its unknowns in
    ``Diagnostics.dofs`` and write no results. Only for a backend whose manifest has
    ``dry_run``."""


# --- mesh ------------------------------------------------------------------------


class ElementQuality(Message):
    """How well shaped the elements of a domain are (ADR 0102).

    The measure is the inverse condition number of each element's map from the regular
    element, at its worst point: 1 for a regular element, 0 for a flat one.
    """

    minimum: float = Field(ge=0, le=1)
    percentile_5: float = Field(ge=0, le=1)
    median: float = Field(ge=0, le=1)
    poor: int = Field(ge=0)
    """Elements below the mesher's threshold."""
    threshold: float = Field(gt=0, lt=1)


class MeshRegion(Message):
    """A named region of a mesh: a physical group (ADR 0014)."""

    kind: Literal["domain", "boundary"]
    tag: int = Field(ge=1)
    measure: float | None = Field(default=None, ge=0)
    """Its length, area or volume in the mesh, in SI (ADR 0102); None when not measured."""
    elements: int | None = Field(default=None, ge=0)
    """Its cells, or the facets of a boundary."""
    low: list[float] | None = None
    """The smallest coordinates of its nodes, one for each dimension of the mesh."""
    high: list[float] | None = None
    quality: ElementQuality | None = None
    """For a domain."""


class MeshRefinement(Message):
    """Smaller elements near a region: what was asked and what was made (ADR 0101)."""

    near: str
    size: float = Field(gt=0)
    distance: float = Field(gt=0)
    edge: float = Field(gt=0)
    """Mean length of the element edges on the region."""


class Mesh(Message):
    """A mesh file in a neutral format, with its named regions."""

    path: Path
    format: MeshFormat
    dimension: Literal[2, 3]
    regions: dict[str, MeshRegion]
    nodes: int = Field(ge=0)
    cells: int = Field(ge=0)
    refinements: list[MeshRefinement] = Field(default_factory=list)


class MeshOutcome(Message):
    """The result of meshing: a mesh, or the issues that prevented one."""

    mesh: Mesh | None
    issues: list[IssueMessage] = Field(default_factory=list)


class GeometryEntity(Message):
    """One surface or volume, or one boundary of them, before meshing (ADR 0103)."""

    kind: Literal["domain", "boundary"]
    tag: int = Field(ge=1)
    """Its tag, which a case can select it by."""
    regions: list[str]
    """The named regions that hold it."""
    low: list[float]
    """The smallest coordinates of points on it, one for each dimension of the geometry."""
    high: list[float]
    measure: float | None = None
    """Its length, area or volume; None when the geometry's kernel does not tell it."""
    centre: list[float] | None = None
    """Its centre of mass, when the kernel tells it."""
    normal: list[float] | None = None
    """For a flat boundary, its unit normal, up to its sign."""
    flat: bool | None = None
    """For a boundary, whether it is straight or plane; None when not known."""
    beside: list[int] = Field(default_factory=list)
    """For a boundary, the tags of the domains it bounds."""


class Geometry(Message):
    """What a case can name in a geometry: its domains and their boundaries."""

    dimension: Literal[2, 3]
    entities: list[GeometryEntity]


class GeometryOutcome(Message):
    """The result of reading a geometry, with the issues found in it or in the regions."""

    geometry: Geometry | None
    issues: list[IssueMessage] = Field(default_factory=list)


class MesherManifest(Message):
    """What a mesher can build."""

    name: str
    version: str
    contract: str
    geometry: list[str]
    """Geometry it reads: built-in shape names, or file kinds such as ``step`` and ``geo``."""
    formats: list[MeshFormat]


# --- translate, run, collect, diagnostics ------------------------------------------


class NativeCase(Message):
    """The engine's own inputs, written by ``translate`` and always inspectable (ADR 0016)."""

    backend: str
    directory: Path
    """Directory holding the native case; created by ``translate``."""
    files: list[Path]
    """The files written, relative to ``directory``."""
    data: dict[str, JsonValue] = Field(default_factory=dict)
    """Anything else the adapter's later steps need. Data only, never a command (ADR 0028)."""
    settings: dict[str, JsonValue] = Field(default_factory=dict)
    """The settings the backend applies, defaults it chose included, as it names them;
    recorded in ``run.json`` (ADR 0058)."""


class RunOutcome(Message):
    """How the engine run ended."""

    exit_code: int
    wall_time: float = Field(ge=0)
    """Seconds."""
    log: Path | None = None

    @property
    def succeeded(self) -> bool:
        """True when the engine exited with status 0."""
        return self.exit_code == 0


class FieldInfo(Message):
    """A field in a result file, named as in the physics catalog (ADR 0011)."""

    name: str
    location: Literal["point", "cell"]


class ResultFile(Message):
    """One result file in a neutral format."""

    path: Path
    format: NeutralResultFormat
    fields: list[FieldInfo]


class Results(Message):
    """The neutral results of a run, returned by ``collect``."""

    files: list[ResultFile]


class ConvergenceRecord(Message):
    """One solve: its iterations and its residual (ADR 0076, ADR 0084)."""

    iteration: int = Field(ge=0)
    """Iterations of an iterative solver; 1 for a direct solve."""
    residual: float | None
    """The relative residual ``‖b - A x‖ / ‖b‖`` of the assembled system after the solve,
    or ``‖b - A x‖`` when ``b`` is zero. None when it is not a finite number, as after a
    diverged solve."""
    time: float | None = None
    """Simulated time in seconds, for transient runs."""
    system: str | None = None
    """The field the system solves for, such as ``temperature``, or ``stress`` for a
    projection; None when the backend does not say."""
    measure: Literal["linear", "nonlinear"] = "linear"
    """What ``residual`` is. ``linear``: the above. ``nonlinear``: for a segregated solver,
    which solves its linear systems only roughly and many times over, the residual of the
    system's equation at the start of its last iteration, before it is solved again, as the
    engine normalises it; ``iteration`` counts the nonlinear iterations (ADR 0084)."""


class Reaction(Message):
    """What a fixed boundary condition supplies to the body, from the solved system (ADR 0077).

    The sum, over the unknowns the condition fixes, of the residual ``a(u, φ) - L(φ)``
    of the system as assembled without its fixed values: the heat flow into the body
    through a fixed temperature, or the force a support exerts on it. An unknown fixed
    by two conditions counts for the first in the case.
    """

    condition: str
    """JSON pointer to the boundary condition in the case."""
    system: str
    """The field the system solves for, as in :class:`ConvergenceRecord`."""
    time: float | None = None
    """Simulated time of the solve, for transient runs: the last step."""
    values: list[float]
    """One per component of the field: a scalar's one, a vector's per axis of the mesh,
    0 along an axis the condition does not fix. In SI: W or N, per metre of thickness
    in 2D."""


class EngineMessage(Message):
    """A message the engine printed, sorted by severity."""

    severity: Literal["info", "warning", "error"]
    text: str


class StepRecord(Message):
    """One time step of a run whose steps adapt (ADR 0120)."""

    time: float
    """Where it ended."""
    step: float
    """Its length, which was taken in two halves."""
    error: float
    """The estimate of its error at the worst mesh node, in SI."""
    accepted: bool = True
    """False for one that was too long and taken again."""


class Diagnostics(Message):
    """Structured diagnostics of a run (ADR 0039), returned by ``diagnostics``."""

    converged: bool | None = None
    """None when the engine does not say."""
    convergence: list[ConvergenceRecord] = Field(default_factory=list)
    timings: dict[str, float] = Field(default_factory=dict)
    """Seconds spent in each phase, by the engine's own phase names."""
    reactions: list[Reaction] = Field(default_factory=list)
    """What each fixed boundary condition supplies, at the last solve (ADR 0077)."""
    dofs: dict[str, int] = Field(default_factory=dict)
    """Unknowns of each system solved, by the field it solves for, over all processes,
    the fixed ones included (ADR 0076)."""
    steps: list[StepRecord] = Field(default_factory=list)
    """The time steps of a run that adapts them, in order (ADR 0120)."""
    last_steps: str | None = None
    """Where the last time steps are, each by itself, when the results leave some out: a
    folder in the native case with files named as the results (ADR 0120)."""
    messages: list[EngineMessage] = Field(default_factory=list)
    issues: list[IssueMessage] = Field(default_factory=list)
    """Coded issues found while running, such as a temperature below absolute zero
    where an expression was evaluated (ADR 0057)."""


class SystemOutcome(Message):
    """What ``integrate`` returns (ADR 0130)."""

    file: Path | None = None
    """A CSV file with the time in the first column, ``t``, and a column for each state by its
    name, in SI; None when the system could not be followed to its end."""
    steps: int = Field(default=0, ge=0)
    """Time steps taken."""
    change: dict[str, float] = Field(default_factory=dict)
    """For each state, the largest change of a written value, in SI, between this run and one
    with a tolerance and output times that are coarser."""
    settings: dict[str, JsonValue] = Field(default_factory=dict)
    """The settings it applied, as the engine names them."""
    timings: dict[str, float] = Field(default_factory=dict)
    issues: list[IssueMessage] = Field(default_factory=list)


# --- the interfaces ----------------------------------------------------------------


@runtime_checkable
class Backend(Protocol):
    """The six-step backend contract ``omsys-backend/v1``.

    Each step is stateless and its arguments and results are messages, except the
    ``directory`` given to ``translate``, a path; so any step can run in a separate
    process (ADR 0012, ADR 0051).
    """

    def capabilities(self) -> Manifest:
        """Return the capability manifest."""
        ...

    def validate(self, case: SICase) -> CheckReport:
        """Report what in the case this backend cannot run, beyond the manifest check."""
        ...

    def translate(self, case: SICase, mesh: Mesh, directory: Path) -> NativeCase:
        """Write the engine's own inputs into ``directory``."""
        ...

    def run(self, native: NativeCase, resources: Resources) -> RunOutcome:
        """Run the engine on the native case."""
        ...

    def collect(self, native: NativeCase, outcome: RunOutcome) -> Results:
        """Convert the engine's output to neutral results with catalog field names."""
        ...

    def diagnostics(self, native: NativeCase, outcome: RunOutcome) -> Diagnostics:
        """Return convergence, timings and engine messages."""
        ...


@runtime_checkable
class SystemBackend(Protocol):
    """A backend that solves dynamic systems; it may solve fields too (ADR 0130)."""

    def capabilities(self) -> Manifest:
        """Describe what the backend supports, ``dynamic_system`` among its ``kinds``."""
        ...

    def integrate(self, system: SISystem, directory: Path, resources: Resources) -> SystemOutcome:
        """Follow the system from its start to its end, and write its states."""
        ...


@runtime_checkable
class Mesher(Protocol):
    """Builds a mesh with named regions from a case's geometry and mesh sections."""

    def capabilities(self) -> MesherManifest:
        """Return what the mesher can build."""
        ...

    def mesh(self, case: SICase, directory: Path) -> MeshOutcome:
        """Write a mesh into ``directory``, or report why it cannot."""
        ...

    def inspect(self, case: SICase) -> GeometryOutcome:
        """List the parts of the case's geometry, without meshing it (ADR 0103).

        Only the geometry, the regions and a mesh file are read from the case.
        """
        ...


@runtime_checkable
class ResultWriter(Protocol):
    """Converts an engine's result file to a neutral format with catalog field names."""

    def formats(self) -> list[NeutralResultFormat]:
        """Return the neutral formats this writer produces."""
        ...

    def write(
        self,
        source: Path,
        fields: dict[str, str],
        target: NeutralResultFormat,
        directory: Path,
    ) -> ResultFile:
        """Write ``source`` as ``target`` into ``directory``.

        ``fields`` maps the engine's field names to catalog names; other fields are
        left out.
        """
        ...


# --- error codes ---------------------------------------------------------------------

register(
    ErrorCode(
        "backend.contract_mismatch",
        "error",
        "The backend implements a different version of the backend contract.",
        "Install a version of the backend built for this version of omsys.",
    ),
    ErrorCode(
        "backend.unsupported_kind",
        "error",
        "The backend does not solve this kind of problem.",
        "Choose a backend that lists the kind among its `kinds` in `omsys backends`.",
    ),
    ErrorCode(
        "backend.unsupported_physics",
        "error",
        "The backend cannot solve this physics.",
        "Choose a backend that lists this physics in `omsys backends`.",
    ),
    ErrorCode(
        "backend.unsupported_boundary_condition",
        "error",
        "The backend does not support this boundary condition type for this physics.",
        "Use a supported type (see `alternatives`) or another backend.",
    ),
    ErrorCode(
        "backend.unsupported_mesh_format",
        "error",
        "The backend cannot read the mesh in the format it was written in.",
        "Choose a mesh format the backend lists, or another backend.",
    ),
    ErrorCode(
        "backend.unsupported_feature",
        "error",
        "The backend does not solve an optional part of this physics that the case uses, such "
        "as thermal expansion.",
        "Choose another backend, or leave that part out of the case.",
    ),
    ErrorCode(
        "backend.unsupported_domains",
        "error",
        "The case solves a physics on several domains, and the backend takes one.",
        "Choose another backend, or solve on one domain with one material.",
    ),
    ErrorCode(
        "backend.stress_smoothed",
        "warning",
        "The stress is written with one value at each node. It jumps where two materials meet, "
        "so the values at the nodes there are averages of both sides.",
        "Read the stress a few elements away from the interface, or use finer elements there. "
        "The displacement is not affected.",
    ),
    ErrorCode(
        "backend.unsupported_property",
        "error",
        "The backend does not take a material property that depends on the position or on the "
        "temperature, as the case gives it.",
        "Choose another backend, or give a constant.",
    ),
    ErrorCode(
        "backend.outside_table",
        "error",
        "The temperature of the solution leaves the range a material property's table covers.",
        "Add rows that cover it, or check the case: nothing is taken beyond the table's ends.",
    ),
    ErrorCode(
        "backend.unsupported_analysis",
        "error",
        "The backend cannot run this physics steady or transient, as the case asks.",
        "Choose another backend.",
    ),
    ErrorCode(
        "backend.unsupported_platform",
        "error",
        "The backend does not run on this platform (operating system and processor).",
        "Run on a platform the backend lists (see `alternatives`), or choose another backend.",
    ),
    ErrorCode(
        "backend.unsupported_character",
        "error",
        "The backend cannot solve a problem of this mathematical character, such as a "
        "nonlinear or a hyperbolic one.",
        "Choose another backend.",
    ),
    ErrorCode(
        "backend.unsupported_coupling",
        "error",
        "The backend cannot take part in a coupled run.",
        "Run each physics block as a case of its own, or choose a backend that can.",
    ),
    ErrorCode(
        "backend.precice_missing",
        "error",
        "A coupled case needs preCICE where the backend's engine runs, and it is not there.",
        "Install it as the issue says.",
    ),
    ErrorCode(
        "backend.cannot_run",
        "error",
        "The backend cannot run the case, for the reasons the other issues give; "
        "`alternatives` lists the installed backends that can.",
        "Choose a backend from `alternatives`, or change the case.",
    ),
    ErrorCode(
        "backend.unsupported_resources",
        "error",
        "The backend cannot use the requested resources (several MPI ranks or a GPU).",
        "Request one rank or no GPU, or choose another backend.",
    ),
    ErrorCode(
        "runner.timeout",
        "error",
        "A backend step ran longer than its time limit and was stopped.",
        "Raise the wall-time limit, or make the case smaller (e.g. a coarser mesh).",
    ),
    ErrorCode(
        "runner.no_response",
        "error",
        "A backend step's process ended without returning a result.",
        "Read the step's log; the backend's environment may be missing or broken.",
    ),
    ErrorCode(
        "runner.step_raised",
        "error",
        "A backend step raised an exception.",
        "Read the traceback; report it to the backend's maintainers if the case is valid.",
    ),
    ErrorCode(
        "backend.run_failed",
        "error",
        "The engine exited with an error.",
        "Read the engine log named in the issue.",
    ),
    ErrorCode(
        "backend.not_well_posed",
        "error",
        "The problem as written has no unique solution, so it cannot be solved.",
        "Add the condition the issue names.",
    ),
    ErrorCode(
        "backend.unsupported_time_stepping",
        "error",
        "The case chooses output times, adaptive steps or checkpoints, and the backend has none.",
        "Remove the setting, or use a backend that offers it.",
    ),
    ErrorCode(
        "backend.checkpoint_mismatch",
        "error",
        "The checkpoint a run was to start from belongs to another mesh or another problem.",
        "Continue a run with the case it had, or run the case from its start.",
    ),
    ErrorCode(
        "backend.step_too_short",
        "error",
        "The time step would have to be shorter than the shortest allowed to meet the tolerance.",
        "Raise `tolerance`, lower `min_step`, or remove a jump from the conditions.",
    ),
    ErrorCode(
        "backend.start_conflict",
        "error",
        "The initial displacement of a body does not meet a condition on its displacement.",
        "Start from a displacement the condition holds at, or let the condition grow from it.",
    ),
    ErrorCode(
        "backend.symmetry_not_flat",
        "error",
        "A boundary with a `symmetry` condition does not lie in one plane.",
        "Give each plane a region and a condition of its own.",
    ),
    ErrorCode(
        "backend.conflicting_supports",
        "error",
        "Where two boundaries meet, one is a plane of symmetry and the other is moved through it.",
        "Prescribe a displacement that stays in the plane.",
    ),
    ErrorCode(
        "backend.setting_not_used",
        "warning",
        "A solver setting does not apply to this problem and is not used.",
        "Remove the setting.",
    ),
    ErrorCode(
        "backend.solver_failed",
        "error",
        "The engine's solver stopped without converging.",
        "Raise the solver's iteration limit or, where the backend has one, use the direct "
        "linear solver.",
    ),
    ErrorCode(
        "backend.non_finite_value",
        "error",
        "A value the solver used or computed is not a finite number, so there is no result.",
        "Check the expressions the case gives, such as a square root or a logarithm of a "
        "negative number, where they are evaluated.",
    ),
    ErrorCode(
        "backend.field_not_on_mesh",
        "error",
        "A field of another physics block has no value at a node of this block's mesh.",
        "Report this with the case: both blocks are meshed the same way.",
    ),
    ErrorCode(
        "backend.boundary_not_in_mesh",
        "error",
        "A boundary condition's region has no facets in the mesh the engine read.",
        "Check the region's selector and the mesh; the condition would have no effect.",
    ),
    ErrorCode(
        "backend.net_boundary_flow",
        "error",
        "The velocities prescribed let more flow into the domain than out of it, or less, "
        "which no incompressible flow can.",
        "Change the velocities so that as much flows in as out.",
    ),
    ErrorCode(
        "backend.timed_out",
        "error",
        "The run passed its wall-time limit and was stopped.",
        "Coarsen the mesh, lengthen the time step, or ask for a longer wall time.",
    ),
)
