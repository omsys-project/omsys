"""Settings every test process needs before any test module is imported.

Every FEniCSx process the tests start, directly, through the runner or through the
command line, gets the environment's MPI settings (ADR 0057). Without them MPICH may
pick UCX, which fails to start on some machines, CI runners among them; and the
acceptance tests are collected, and check their environments, before any other.
"""

import os

from omsys.adapters.fenicsx import fenicsx_environment_variables

os.environ.update(fenicsx_environment_variables())
