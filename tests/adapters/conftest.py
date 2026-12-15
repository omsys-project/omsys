"""Makes ``engines``, the helpers the engine tests share, importable from every test here."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
