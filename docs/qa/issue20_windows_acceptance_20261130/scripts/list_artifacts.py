import json
from pathlib import Path

ROOT = r"F:\cp2k practical"
rows = []
for f in Path(ROOT).glob("outputs/**/registry/artifacts/ART-*.json"):
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        rows.append({
            "id": d.get("artifact_id"), "format": d.get("format_id"),
            "source_class": d.get("source_class"), "role": d.get("role"),
            "sha": d.get("sha256"), "size": d.get("size_bytes"),
            "parents": d.get("parent_artifact_ids"),
            "path": str(f.parent.parent.parent / (d.get("relative_path") or "")),
            "registry": str(f.parent.parent.parent),
        })
    except Exception as exc:
        rows.append({"error": str(exc), "path": str(f)})
for r in rows:
    if r.get("error"):
        continue
    print(r["format"], r["source_class"], r["id"], "size=", r["size"], "parents=", r["parents"], "reg=", r["registry"].replace(ROOT, "..."))
print("TOTAL", len(rows))
