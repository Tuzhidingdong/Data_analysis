"""Read-only inventory of local Job Records and registered Artifacts."""
import glob
import json
import os
import sqlite3
from pathlib import Path

ROOT = r"F:\cp2k practical"
result = {"databases": [], "artifact_registries": [], "job_record_json_hits": []}

patterns = [ROOT + r"\outputs\**\*.sqlite", ROOT + r"\hyy\**\*.sqlite"]
paths = []
for pattern in patterns:
    paths.extend(glob.glob(pattern, recursive=True))
for p in paths:
    try:
        uri = "file:" + p.replace("\\", "/") + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        job_tables = [t for t in tables if "job" in t.lower() or "analysis" in t.lower()]
        counts = {}
        for t in job_tables:
            try:
                counts[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except Exception:
                pass
        result["databases"].append({"path": p, "job_or_analysis_tables": job_tables, "counts": counts})
        con.close()
    except Exception as exc:
        result["databases"].append({"path": p, "error": str(exc)})

# Artifact registries
for reg in glob.glob(ROOT + r"\outputs\**\registry\artifacts", recursive=True):
    files = list(Path(reg).glob("ART-*.json"))
    if not files:
        continue
    sample = []
    for f in files[:3]:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            sample.append({
                "id": f.stem,
                "source_class": d.get("source_class"),
                "format_id": d.get("format_id"),
                "parse_status": d.get("parse_status"),
                "has_job_binding": any("job" in str(k).lower() for k in d.keys()),
                "keys": sorted(d.keys())[:12],
            })
        except Exception as exc:
            sample.append({"id": f.stem, "error": str(exc)})
    result["artifact_registries"].append({"path": reg, "artifact_count": len(files), "sample": sample})

out = Path(r"F:\cp2k practical\outputs\da_issue20_20261130\reports\real_inventory.json")
out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("databases", len(result["databases"]), "registries", len(result["artifact_registries"]))
for d in result["databases"]:
    if d.get("job_or_analysis_tables"):
        print("DB", os.path.basename(d["path"]), d["job_or_analysis_tables"], d["counts"])
for a in result["artifact_registries"][:15]:
    print("REG", a["artifact_count"], a["path"].replace(ROOT, "..."), a["sample"][:1])
