"""JSON pointers (RFC 6901), as every issue uses them to name a place in a file."""

from collections.abc import Iterable


def escape(key: str) -> str:
    """Return a key as one pointer token: ``~`` becomes ``~0`` and ``/`` becomes ``~1``."""
    return key.replace("~", "~0").replace("/", "~1")


def join(base: str, parts: Iterable[object]) -> str:
    """Return the pointer below ``base`` through ``parts``, keys or list indices."""
    return base + "".join(f"/{escape(str(part))}" for part in parts)


def tokens(pointer: str) -> list[str]:
    """Return the keys and indices of a pointer, unescaped; ``""`` has none."""
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]
