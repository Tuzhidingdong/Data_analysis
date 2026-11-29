import json
import re
from pathlib import Path

ROOT = Path(r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129")
TARGETS = [
    "test_b1_source_verification_reasons_flow_into_energy_capability",
    "test_legacy_dispatcher_signature_remains_compatible",
    "test_embedded_extxyz_cell_change_between_frames_is_blocked",
    "test_xyz_preflight_blocks_embedded_pbc_mismatch",
    "test_reader_unavailable_is_a_typed_blocker",
    "test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit",
]
PAT = re.compile(r"^(tests/\S+?::(test_[\w]+)(?:\[[^\]]*\])?)\s+(PASSED|FAILED|SKIPPED|ERROR)")


def statuses(path):
    out = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = PAT.match(line.strip())
        if m:
            out[m.group(1)] = m.group(3)
    return out


fix = statuses(ROOT / "logs" / "cfix_verbose_nodes.txt")
base = statuses(ROOT / "logs" / "cfix_baseline_verbose_nodes.txt")
table = []
for label, data in (("FIX_18cc639", fix), ("BASE_f82c844", base)):
    for node, status in data.items():
        for t in TARGETS:
            if f"::{t}" in node or f"::{t}[" in node:
                table.append({"run": label, "node": node, "status": status})
result = {"target_nodes": table,
          "all_failures_fix": [k for k, v in fix.items() if v == "FAILED"],
          "all_failures_base": [k for k, v in base.items() if v == "FAILED"]}
(ROOT / "reports" / "cfix_node_comparison.json").write_text(
    json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
for row in table:
    print(f"{row['run']:13s} {row['status']:7s} {row['node']}")
print("ALL FIX FAILURES:", result["all_failures_fix"])
print("ALL BASE FAILURES:", result["all_failures_base"])
