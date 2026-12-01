# Issue #74 — real corr_dft_v4_2 intake TOML acceptance (tester-only)

No source/PR/schema/dependency edit, no Builder, no CP2K/xTB/MACE/DFT/HPC/Slurm, no Approval/Freeze, no raw-file upload.

## Pinned versions
- PR #125 head `257d28c55405d08c494027bc9d1a98cf0376368f` (rechecked, unchanged).
- #126 closeout complete; fix PR #127 head `4737c364dbea5dfcd3344a900a8cf28ad895de2e` used. PR #126 state closed; CI run 46544633362 green on that head.
- PR #124 head `a30102de4d283ffddfa1e97c139a19ba31a4a540` is a diverged Draft branch (90 ahead / 27 behind vs PR #125), not merged or cherry-picked. PR #136/#137 remain independent Draft work; no published integrated v4.2 Schema Pack/Adapter exists.

## Stage A — real file preflight
- File: 66,650 bytes, SHA-256 `ccfeb6ccf20df750b4a5b7c5ab735ecf6f8de7623947544eca2e137bdbfbad48`, UTF-8 without BOM, 524 LF, 0 CRLF. Read-only `tomllib` parse PASS; 185 canonical field paths recorded.
- Identity in file: `project_id=corr_dft_v4_1`, `intake_schema_version=1.0.0`, `plan_version=v4.2`, no `schema_pack_id/version`. The name says v4.2 but the declared project identity is v4.1.
- Field catalog check: v4.1 `compile-v41-intake` accepted project_id, schema version and the full field catalog (exit 0). There is no v4.2 compiler/Schema Pack/Adapter in published candidates. The v4.1 compiler was used only after this exact-match check; no field was renamed or removed.
- Manifest written to isolated evidence dir, status `NEEDS_REVIEW`, 70 claims, 70 evidence, 185 unresolved fields; diagnostics are review/profile-conflict warnings, no blocking diagnostic. SHA in evidence.json.

## Stage B — Manifest/Planner
- New immutable Project Run `project-9db8a87d64fc4888` created from the real TOML; Manifest read-back canonical SHA equality PASS; retained Intake source SHA matches the original.
- `build_structure_inventory` stopped with exact error: `ValueError: Task 1 planning input does not preserve exact Project/Run/Manifest/DOCX identity`. Root cause: the Manifest declares `source_type=owner_intake`, while the inventory path requires DOCX-lineage `frozen_docx_sha256`; no source type was falsified to force it.
- Selection, Planner and candidate engine were NOT RUN after that blocker. No candidate-set entity was produced; the sidecar is a wrapper explicitly marked NOT_RUN with SHA in evidence.json.
- No complete Cu-20/SnCu-20 assembly was claimed; no composition, donor, shape, lattice, charge/spin or coordinate was invented.

## Disposition
**BLOCKED AT REAL INTERFACE GAP** after Stage A PASS. Stage B cannot continue without an integrated, reviewed Intake→Inventory→Planner path that preserves owner_intake provenance or a published v4.2 Schema Pack/Adapter. Local evidence remains in `F:\cp2k practical\outputs\da_issue74_20261201\run`; only this redacted report and SHA-256s are published.
