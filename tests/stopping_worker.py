"""The ``omsys`` command with a fake engine that never ends, for ``test_stopping.py``."""

import signal
import sys

from omsys.cli import components, main
from omsys.pipeline.internal.run import Component
from test_cli import FAKES

if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)  # a shell's `&` ignores it
    components.mesher = lambda: Component("fake_backend:FakeMesher", FAKES)
    components.backends = lambda: {"fake": Component("fake_backend:EngineBackend", FAKES)}
    sys.exit(main(sys.argv[1:]))
