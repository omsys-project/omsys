"""Parse the text of a case file (YAML or JSON) into plain data.

PyYAML follows YAML 1.1, which reads ``210e9`` (an exponent without a decimal
point) as a string, ``0100`` as 64, ``1:30`` as 90 and ``2024-01-01`` as a date. Case
files are read with YAML 1.2 number rules instead (ADR 0046), so ``{value: 210e9,
unit: Pa}`` (ADR 0013) is a number, as it would be in JSON.
"""

import math
import re
from typing import Any

import yaml

_INT_TAG = "tag:yaml.org,2002:int"
_FLOAT_TAG = "tag:yaml.org,2002:float"
_TIMESTAMP_TAG = "tag:yaml.org,2002:timestamp"

_YAML_1_2_INT = re.compile(r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$")
_YAML_1_2_FLOAT = re.compile(
    r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
    r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"
)

MAX_NESTING = 100
"""Deepest nesting of lists and mappings read; far more than a case file has."""


class CaseTextError(yaml.YAMLError):
    """Valid YAML that a case file may not use; ``code`` is a registered error code."""

    def __init__(self, code: str, message: str, mark: yaml.Mark | None, found: str = "") -> None:
        """Record the error code, a message and where in the text the problem is."""
        super().__init__(message)
        self.code = code
        self.problem = message
        self.problem_mark = mark
        self.found = found


class _CaseLoader(yaml.SafeLoader):
    """Safe loader with YAML 1.2 number rules and the restrictions of case files.

    Rejected: repeated keys (YAML keeps only the last), keys that are not text
    (``on:`` would be the boolean True), and aliases, whose expansion can make a
    few lines of text grow without bound (ADR 0028).
    """

    def __init__(self, stream: str) -> None:
        """Read the text ``stream``."""
        super().__init__(stream)
        self.nesting = 0

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        """Refuse aliases before they are expanded, and nesting too deep to walk."""
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()  # type: ignore[no-untyped-call]
            raise CaseTextError(
                "file.alias_not_allowed",
                "YAML aliases (*name) are not allowed in case files",
                event.start_mark,
            )
        if self.nesting > MAX_NESTING:
            raise CaseTextError(
                "file.invalid_yaml",
                f"lists and mappings are nested more than {MAX_NESTING} levels deep",
                self.peek_event().start_mark,  # type: ignore[no-untyped-call]
            )
        self.nesting += 1
        node: yaml.Node | None = super().compose_node(parent, index)
        self.nesting -= 1
        return node

    def construct_number(self, node: yaml.ScalarNode) -> int | float:
        """Read a number by YAML 1.2 rules; refuse an integer no float can hold."""
        text = str(self.construct_scalar(node))
        if _YAML_1_2_INT.match(text):
            # float() first: int() refuses very long text with an error of its own.
            if text[:2] not in ("0o", "0x") and not math.isfinite(float(text)):
                raise self._too_large(node, text)
            number = int(text, {"0o": 8, "0x": 16}.get(text[:2], 10))
            try:
                float(number)
            except OverflowError:
                raise self._too_large(node, text) from None
            return number if node.tag == _INT_TAG else float(number)
        if node.tag == _FLOAT_TAG and _YAML_1_2_FLOAT.match(text):
            return float(text.replace(".", "", 1) if text[-1] in "fFnN" else text)
        raise CaseTextError(  # an explicit tag, such as `!!int abc`
            "file.invalid_yaml", f"{text!r} is not a number", node.start_mark, text
        )

    def _too_large(self, node: yaml.Node, text: str) -> CaseTextError:
        shown = text if len(text) <= 40 else text[:37] + "..."
        return CaseTextError(
            "file.non_finite_number", f"{shown} is too large a number", node.start_mark, shown
        )

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        """Build a mapping, refusing repeated keys and keys that are not text."""
        seen: set[str] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise CaseTextError(
                    "file.non_string_key",
                    f"key {key_node.value!r} is read as {type(key).__name__}, not text; "
                    f"quote it: '{key_node.value}'",
                    key_node.start_mark,
                    str(key_node.value),
                )
            if key in seen:
                raise CaseTextError(
                    "file.duplicate_key", f"key {key!r} appears twice", key_node.start_mark, key
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


# Copy the resolvers so the change does not leak into yaml.SafeLoader. The YAML 1.1
# rules for numbers and dates are left out, and those of YAML 1.2 take their place: a
# date is text, as in JSON.
_CaseLoader.yaml_implicit_resolvers = {
    first: [(t, r) for t, r in resolvers if t not in (_INT_TAG, _FLOAT_TAG, _TIMESTAMP_TAG)]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_CaseLoader.add_implicit_resolver(_INT_TAG, _YAML_1_2_INT, list("-+0123456789"))
_CaseLoader.add_implicit_resolver(_FLOAT_TAG, _YAML_1_2_FLOAT, list("-+0123456789."))
for _tag in (_INT_TAG, _FLOAT_TAG):
    _CaseLoader.add_constructor(_tag, _CaseLoader.construct_number)


def parse_case_text(text: str) -> Any:
    """Return the data of a case file's text. JSON text is valid YAML and is accepted.

    Raises yaml.YAMLError for invalid syntax, and CaseTextError (a subclass, with
    an error code) for repeated keys, keys that are not text, aliases, numbers too
    large for a float and nesting too deep to read.
    """
    try:
        return yaml.load(text, Loader=_CaseLoader)  # a SafeLoader subclass
    except (ValueError, OverflowError) as err:  # PyYAML's own, such as `!!timestamp 2024-13-45`
        raise CaseTextError("file.invalid_yaml", str(err), None) from err
