"""Makes ``sessions`` and the engine tests' ``engines`` importable from every test here."""

import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "adapters")]
