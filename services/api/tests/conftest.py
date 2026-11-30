"""Set before any test file imports the routes: the marketing routes read
where their record lives, and their key, when they are first loaded."""

import os
import tempfile
from pathlib import Path

os.environ.setdefault("PRIORLINE_MARKETING", tempfile.mkdtemp())
os.environ.setdefault("MARKETING_TOKEN", "test-key")
os.environ.setdefault("MARKETING_SCRIPTS", str(Path(__file__).resolve().parents[3] / "scripts"))
