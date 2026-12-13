"""omsys: an orchestrator for engineering simulation built on existing engines.

The package is organised in four layers (ADR 0021), each importing only the
layers inside it:

1. ``omsys.model`` - schema-generated classes, physics catalog, units, validation.
2. ``omsys.pipeline`` - the run steps and the interfaces that adapters implement.
3. ``omsys.adapters`` - backend adapters, mesh tools and result writers.
4. ``omsys.cli`` - command-line entry points.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("omsys")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0"

__all__ = ["__version__"]
