"""The Gmsh mesher (ADR 0033, ADR 0054).

Gmsh is GPL-2.0-or-later with a linking exception, so it is never loaded into the
omsys process: :class:`GmshMesher` runs only in the ``gmsh`` environment, through
the isolated runner, and imports ``gmsh`` inside its methods. Importing this
package does not import Gmsh.
"""

from omsys.adapters.gmsh.mesher import GMSH_MESHER, GmshMesher, gmsh_environment_python

__all__ = ["GMSH_MESHER", "GmshMesher", "gmsh_environment_python"]
