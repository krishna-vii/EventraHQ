"""Export the current API contract without connecting to external services."""
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "services" / "api"))
from app.main import app

destination = root / "packages" / "contracts" / "openapi.json"
destination.write_text(json.dumps(app.openapi(), indent=2) + "\n", encoding="utf-8")
print("Exported the current API contract.")
