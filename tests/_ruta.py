"""Deja importable el paquete del repositorio (o el de CAND) para toda la suite."""
import os
import sys
import tempfile
from pathlib import Path

CAND = Path(os.environ.get("CAND") or Path(__file__).resolve().parents[1] / "sentinel")
TMP = os.environ.get("TMPDIR") or tempfile.gettempdir()
if str(CAND) not in sys.path:
    sys.path.insert(0, str(CAND))
