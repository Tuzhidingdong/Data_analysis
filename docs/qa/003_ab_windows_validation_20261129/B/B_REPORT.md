# B — Evidence Package / Schema 修复分支 Windows 验收

任务：PR #14 `issuecomment-7255222372` 步骤 B。A 完成后串行执行；tester only，未改源码/测试/依赖/实现分支，未运行真实 UCAS RDF/MSD、CP2K、HPC/SSH/Slurm。

## 固定目标与 checkout
- Branch：`fix/md-evidence-package-contract-20261129`，exact SHA `3a0a92d43ff5565bc771278a9e1b08af0f891185`（`git ls-remote refs/heads/...` 已核对）。
- 另一个独立 detached worktree；`python -m pip install -e . --no-deps` 从 B worktree 执行，退出码 0；`data_analysis.__file__` 与 `data_analysis.evidence.__file__` 均来自 B worktree，未误用 A 树。
- 测试前后 HEAD 均为目标 SHA，`git status --short` 为空（egg-info/pycache 已清理）。依赖版本与 A 对照一致：Python 3.12.4、pip 26.3、Git 2.56、pytest 9.2.0、ASE 3.30.0、MDAnalysis 2.11.0、NumPy 2.5.5、SciPy 1.18.1、CST 0.1.0（PEP 610 仍为 `9fdc9d8010b854fd0a79daf912738150d4044f05`）、jsonschema 4.26.0。

## 命令与结果

| 命令 | 退出码 | 摘要 |
|---|---:|---|
| `python -m pytest -q -rs tests/test_evidence.py tests/test_dft_evidence.py tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py` | 1 | 9 failed, 59 passed |
| `python -c "import json; from jsonschema import Draft202012Validator; s=json.load(open('schemas/evidence_package.schema.json', encoding='utf-8')); Draft202012Validator.check_schema(s); print('Draft 2020-12 schema OK')"` | 0 | Draft 2020-12 schema OK |
| `python -m compileall -q src tests` | 0 | 通过 |

focused suite 的 9 项失败仍为 5 项 `Distribution.version` 测试替身错误、1 项 `test_embedded_extxyz_cell_change_between_frames_is_blocked`、1 项 `test_reader_unavailable_is_a_typed_blocker`、1 项 `test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit`、1 项 `test_xyz_preflight_blocks_embedded_pbc_mismatch`；本 B 修复不针对这些。

## Evidence Package 分类证据

补充执行仓库既有测试 node ID（5/5 PASSED）：
- `test_md_only_evidence_package_with_empty_datasets_passes_draft_2020_12` — MD-only 且 `datasets=[]` 的 package 通过 Draft 2020-12 验证。
- `test_empty_evidence_package_is_rejected_by_builder_and_schema` — 全空包被 builder 与 schema 拒绝。
- `test_evidence_package_count_array_mismatch_is_rejected` — count/array 不一致被拒。
- `test_evidence_package_omits_raw_rows_and_keeps_source_hash` — Dataset-only 路径通过且不泄漏 raw rows。
- `test_evidence_package_includes_compact_battery_trends` — Battery/report-only 路径通过。

手动复用既有 dispatcher/test helper 生成实际产物并验证：
- dispatcher 生成的 MD-only package：`datasets_count=0`、`md_analysis_run_count=1`、schema 验证 **PASS**（`EV-d26ae8465972f719`）。
- 通过 `build_evidence_package(md_analysis_runs=[...])` 生成的 MD-only package：`datasets_count=0`、`md_analysis_run_count=1`、schema 验证 **PASS**。
- 全空包：`build_evidence_package()` 抛 `ValueError: provide at least one dataset, battery, statistics, XRD, XANES, EIS, cross-modal or DFT/MD Analysis Run report`。
- 手动 dataset-only 探针因使用了不存在的临时文件得到 `FileNotFoundError`，不作为结论；以仓库既有 dataset-only 测试 PASS 为准。

这些是 schema/contract 验证，不是科学数据验证；不代表 MD 结果或 UCAS 数据质量。

B 结论：Evidence Package `datasets=[]` 的 schema 冲突已修复（MD-only package 现可通过），但 focused suite 仍有 9 项非本修复目标的失败，整体 **BLOCKED**；未把 schema meta-validation 当作全量通过。

A/B 两个实现 worktree 均保持 clean；诊断分支只含报告与日志。

