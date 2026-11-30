import json
from pathlib import Path

ROOT = Path(r"F:\cp2k practical\outputs\da_issue20_20261130")
LOGS = ROOT / "logs"
result = {}
for name in ("da_focused", "da_full", "cp_contract", "cp_planning_e2e", "cp_source_preprocessor",
             "cp_pipeline_e2e", "cp_task4b", "cp_modelrecipe", "cp_full", "cp_compileall",
             "da_compileall", "cst_full"):
    p = LOGS / (name + ".txt")
    if not p.exists():
        continue
    text = p.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    failed = [l.strip() for l in lines if l.strip().startswith("FAILED ")]
    errors = [l.strip() for l in lines if l.strip().startswith("ERROR ")]
    summary = [l.strip() for l in lines if (" passed" in l or " failed" in l or " error" in l or " skipped" in l) and ("in " in l or "===" in l)]
    result[name] = {"failed_nodes": failed, "error_nodes": errors,
                    "summary_lines": summary[-3:]}
out = ROOT / "reports" / "test_summaries.json"
out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
for k, v in result.items():
    print(k, "failed=", len(v["failed_nodes"]), "errors=", len(v["error_nodes"]), "summary=", v["summary_lines"][-1:] )
