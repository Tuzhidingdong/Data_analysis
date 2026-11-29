"""Schema parse/contract validation only - no scientific validation."""
import json
import sys
from pathlib import Path

ROOT = Path(r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129")
SRC = ROOT / "src"
SCHEMAS = SRC / "schemas"
result = {"classification": "SCHEMA_CONTRACT_VALIDATION_NOT_SCIENTIFIC"}

for name in ("analysis_run.schema.json", "evidence_package.schema.json"):
    p = SCHEMAS / name
    data = json.loads(p.read_text(encoding="utf-8"))
    entry = {
        "path": str(p),
        "sha256": __import__("hashlib").sha256(p.read_bytes()).hexdigest(),
        "schema_dialect": data.get("$schema"),
        "required_top_level": data.get("required"),
    }
    try:
        import jsonschema
        validator_cls = jsonschema.validators.validator_for(data)
        validator_cls.check_schema(data)
        entry["parse_and_meta_schema_check"] = "PASS"
        entry["validator_class"] = validator_cls.__name__
    except Exception as exc:
        entry["parse_and_meta_schema_check"] = f"FAIL: {type(exc).__name__}: {exc}"
    result[name] = entry

# Attempt to obtain a successful Evidence Package from the repository's dispatcher test helper.
try:
    sys.path.insert(0, str(SRC))
    sys.path.insert(0, str(SRC / "tests"))
    import test_md_pipeline_contract  # noqa: F401
    result["dispatcher_helper_import"] = "AVAILABLE"
    result["evidence_package_fixture"] = "NOT_BUILT (helper does not emit a standalone fixture without running a test)"
except Exception as exc:
    result["dispatcher_helper_import"] = f"FAILED: {type(exc).__name__}: {exc}"
    result["evidence_package_fixture"] = "NOT_BUILT (blocked by helper import failure)"

result["jsonschema_version"] = getattr(__import__("jsonschema"), "__version__", "unknown")
(ROOT / "reports" / "schema_validation.json").write_text(
    json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(json.dumps(result, indent=2, ensure_ascii=False)[:6000])
