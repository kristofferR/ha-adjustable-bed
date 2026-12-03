"""Qualified AxisDrive rows projected from the accepted model catalog."""

import json
from pathlib import Path

ROOT = Path(__file__).parent / "fixtures"
CATALOG = json.loads((ROOT / "richmat_axisdrive_catalog.json").read_text())
VECTORS = json.loads((ROOT / "richmat_axisdrive_vectors.json").read_text())
