import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from wishboard.metrics import collect_matrix
mat = collect_matrix("cases")
out = Path("docs/probes/REGRESSION-MATRIX.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(mat, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(mat["summary"], ensure_ascii=False))
for r in mat["cases"]:
    print(r["case"], "verify", r["verifyPassed"], "/", r["verifyTotal"], "drc", r["drc"], "auto", r["autoEdgeLayout"], "irEdges", r["irEdgeRefs"], "fixed", r["fixedPlacementRefs"], "review", r["reviewBlockers"], r["reviewWarnings"])
