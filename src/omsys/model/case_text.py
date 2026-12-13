"""Parse the text of a case file (YAML or JSON) into plain data.

PyYAML follows YAML 1.1, which reads ``210e9`` (an exponent without a decimal
point) as a string. Case files are read with YAML 1.2 float rules instead, so
``{value: 210e9, unit: Pa}`` (ADR 0013) is a number, as it would be in JSON.
"""

import re
from typing import Any

import yaml

_YAML_1_2_FLOAT = re.compile(r"^[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?$")


class _CaseLoader(yaml.SafeLoader):
    """Safe loader with YAML 1.2 float resolution."""


# Copy the resolvers so the change does not leak into yaml.SafeLoader. The YAML 1.1
# int and float resolvers come first and still win where they match; the added one
# catches the remaining YAML 1.2 floats such as ``210e9``, which PyYAML's own float
# constructor then converts.
_CaseLoader.yaml_implicit_resolvers = {
    first: list(resolvers) for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_CaseLoader.add_implicit_resolver("tag:yaml.org,2002:float", _YAML_1_2_FLOAT, list("-+0123456789."))


def parse_case_text(text: str) -> Any:
    """Return the data of a case file's text. JSON text is valid YAML and is accepted."""
    return yaml.load(text, Loader=_CaseLoader)  # a SafeLoader subclass
