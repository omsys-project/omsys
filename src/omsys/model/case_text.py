"""Parse the text of a case file (YAML or JSON) into plain data.

PyYAML follows YAML 1.1, which reads ``210e9`` (an exponent without a decimal
point) as a string. Case files are read with YAML 1.2 float rules instead, so
``{value: 210e9, unit: Pa}`` (ADR 0013) is a number, as it would be in JSON.
"""

import re
from typing import Any

import yaml

_YAML_1_2_FLOAT = re.compile(r"^[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?$")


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
    """Safe loader with YAML 1.2 float resolution and the restrictions of case files.

    Rejected: repeated keys (YAML keeps only the last), keys that are not text
    (``on:`` would be the boolean True), and aliases, whose expansion can make a
    few lines of text grow without bound (ADR 0028).
    """

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        """Refuse aliases before they are expanded."""
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()  # type: ignore[no-untyped-call]
            raise CaseTextError(
                "file.alias_not_allowed",
                "YAML aliases (*name) are not allowed in case files",
                event.start_mark,
            )
        node: yaml.Node | None = super().compose_node(parent, index)
        return node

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
# int and float resolvers come first and still win where they match; the added one
# catches the remaining YAML 1.2 floats such as ``210e9``, which PyYAML's own float
# constructor then converts.
_CaseLoader.yaml_implicit_resolvers = {
    first: list(resolvers) for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_CaseLoader.add_implicit_resolver("tag:yaml.org,2002:float", _YAML_1_2_FLOAT, list("-+0123456789."))


def parse_case_text(text: str) -> Any:
    """Return the data of a case file's text. JSON text is valid YAML and is accepted.

    Raises yaml.YAMLError for invalid syntax, and CaseTextError (a subclass, with
    an error code) for repeated keys, keys that are not text, and aliases.
    """
    return yaml.load(text, Loader=_CaseLoader)  # a SafeLoader subclass
