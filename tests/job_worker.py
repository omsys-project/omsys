"""A job's process that uses a fake backend, named in the environment (see test_jobs.py)."""

import os
import sys

from omsys.cli import components, jobs
from omsys.pipeline.internal.run import Component
from test_cli import FAKES

BACKEND = os.environ["OMSYS_TEST_BACKEND"]
components.backends = lambda: {"fake": Component(f"fake_backend:{BACKEND}", FAKES)}
components.mesher = lambda: Component("fake_backend:FakeMesher", FAKES)

if __name__ == "__main__":
    sys.exit(jobs.main(sys.argv[1:]))
