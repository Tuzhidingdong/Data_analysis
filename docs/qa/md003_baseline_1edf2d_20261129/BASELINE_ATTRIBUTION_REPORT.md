# 003-BASELINE-C — 全仓库失败与 Ruff 基线归因

任务：Data_analysis PR #14 `issuecomment-7255017695`。tester only：只读基线测试/归因；未修改代码、测试、依赖、Git 分支或 PR；未连接 HPC/SSH/Slurm，未运行 CP2K，未读取或上传真实科研轨迹。

## 1. 固定比较对象与环境

| 树 | SHA | checkout |
|---|---|---|
| 原始父基线（PR #12 base） | `1edf2d28ee7d16df02ebceeeaae53d3c43c8cc11` | 独立 detached worktree，clean |
| 当前已验收组合树 | `f82c8447117b95bb8618069b3c81b4e160088d73` | 独立 detached worktree，clean |

同一 Windows 10、同一隔离 venv（Python 3.12.4，pip 26.3，Git 2.56.0.windows.4）。测试前后 `git rev-parse HEAD` 均为对应 SHA，生成的 egg-info/pycache 已清理，`git status --short` 为空。

版本：ruff 0.17.6、ASE 3.30.0、MDAnalysis 2.11.0、chem-scitoolkit 0.1.0（PEP 610 仍是 `9fdc9d8010b854fd0a79daf912738150d4044f05`）、pytest 9.2.0、jsonschema 4.26.0。

为确保各树加载自身源码，顺序切换 editable install 并验证 `data_analysis.__file__`：

| 树 | 安装命令 | 退出码 | `data_analysis.__file__` 指向 |
|---|---|---:|---|
| baseline | `python -m pip install -e ".[dev,eis]"` | 0 | baseline worktree `src/data_analysis` |
| final | `python -m pip install -e ".[md,dev,eis]"` | 0 | final worktree `src/data_analysis` |

baseline `pyproject.toml` 没有 `md` extra；但 ASE/MDAnalysis 等依赖已在同一 venv 中由 final extra 安装，两个 checkout 均真实加载自身源码，未因依赖版本不同造成不可比较。该打包差异已记录。

## 2. 三命令结果（两树分别执行）

| 树 | `python -m pytest -q -rs` | `python -m ruff check src tests` | `python -m compileall -q src tests` |
|---|---|---|---|
| baseline `1edf2d` | exit 1；**11 failed, 101 passed** | exit 1；**69 errors**（42 fixable） | exit 0 |
| final `f82c844` | exit 1；**21 failed, 166 passed** | exit 1；**97 errors**（56 fixable） | exit 0 |

Focused/full 结果来自各自树的完整 stdout/stderr；见同目录 raw logs（脱敏）。

## 3. pytest 失败归因（按 node ID + 断言 + 源码差异核对）

- **既有基线问题（11 项，两树均失败）**：`test_extra_table_fields_fail_instead_of_being_dropped`、`test_force_table_requires_all_explicit_mapping_and_vector_columns`、`test_project_analysis_run_rejects_unregistered_or_tampered_output_artifacts`、`test_project_provenance_verifies_registered_artifact_hash_and_persists_run`、`test_project_provenance_rejects_modified_registered_source`、`test_headerless_input_requires_explicit_mapping_and_sign`、`test_impedance_units_are_explicitly_converted_to_ohm`、`test_frequency_unit_is_detected_or_explicitly_declared_and_converted`、`test_missing_and_invalid_values_are_counted`、`test_refuses_extra_fields_and_raw_output_path`、`test_openreadout_vendor_scan_route_is_complete_and_provenanced`。
- **本次引入 / 当前树新失败（10 项，baseline 中无对应 node ID）**：
  - `test_b1_source_verification_reasons_flow_into_energy_capability[missing_direct_url-direct_url.json is missing]`
  - `test_b1_source_verification_reasons_flow_into_energy_capability[missing_vcs_info-no verifiable Git vcs_info.commit_id]`
  - `test_b1_source_verification_reasons_flow_into_energy_capability[wrong_commit-installed]`
  - `test_b1_source_verification_reasons_flow_into_energy_capability[wrong_repository-installed source is not]`
  - `test_legacy_dispatcher_signature_remains_compatible`
  - `test_embedded_extxyz_cell_change_between_frames_is_blocked`
  - `test_xyz_preflight_blocks_embedded_pbc_mismatch`
  - `test_reader_unavailable_is_a_typed_blocker`
  - `test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit`
  - `test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs`
- **被本次提交修复的失败**：0（baseline-only = 0）。
- 注：这些新 node ID 来自本次新增/扩展的 MD 测试与源码（diff 显示 `tests/test_md_*.py` 全部为新增，`src/data_analysis/md_operations.py` 与 `md_readers.py` 为新增），因此归为“当前树新失败”，而不是“原本通过的基线测试被改坏”。

### 当前树关键失败归属

| 类别 | node ID / 证据 | 归属 |
|---|---|---|
| 5 项 `Distribution.version` 测试替身错误 | 4 × `test_b1_source_verification_reasons_flow_into_energy_capability[...]` + `test_legacy_dispatcher_signature_remains_compatible` | 新；Python 3.12 `importlib.metadata.version()` 调用 fake `distribution()` 返回对象无 `.version` 属性。测试替身与运行时 API 交互问题；未改测试。 |
| blocker code / operation status 期望不一致 | `test_embedded_extxyz_cell_change_between_frames_is_blocked`（实际 `XYZ_TOPOLOGY_OR_FRAME_INVALID` vs 期望 `VARIABLE_CELL_UNSUPPORTED`）、`test_xyz_preflight_blocks_embedded_pbc_mismatch`（实际 `XYZ_TOPOLOGY_OR_FRAME_INVALID` vs 期望 `PBC_METADATA_MISMATCH`）、`test_reader_unavailable_is_a_typed_blocker`（`tool_unavailable` vs `blocked`）、`test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit`（`blocked` vs `completed`） | 新；测试期望与当前实现返回码/状态不一致。 |
| RDF identical-selection 数值不匹配 | `test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs`（`assert_allclose` 3/6 bins 不匹配） | 新；真实 MDAnalysis 数值用例失败，未用 Fake 替代。 |
| Evidence Package `datasets=[]` schema 冲突 | 手动用既有 helper 生成实例并以 `evidence_package.schema.json` 验证，报 `[] should be non-empty`（`datasets` 违反 `minItems: 1`） | 新；schema 从 baseline 到 final 扩展 185 行，dispatcher 生成的实例未满足新 schema；属 schema/contract 冲突，不是 pytest node。 |

## 4. Ruff 归因（rule/path/line）

| 分类 | 数量 |
|---|---:|
| 两树均存在（exact rule+path+line） | 64 |
| 当前树新引入（exact rule+path+line） | 31 |
| baseline 有但 final 无（exact triple） | 3 |

3 项 baseline-only exact triple 的 `rule+path` 在 final 中仍存在，仅行号随新增代码位移，归类为“既有问题行号迁移”，不是被修复。新增 31 项的规则分布：`I001` 6、`RUF012` 4、`F821` 4、`RUF046` 4、`TRY004` 4、`UP035` 3、`BLE001` 2、`FURB188`/`F841`/`SIM103`/`FURB192` 各 1。其中新增 `rule+path` 17 项，主要来自新增 `md_operations.py`、`md_readers.py` 与新增 MD 测试文件；逐条 rule/path/line 见 `ruff_classification.csv`。

## 5. 源码差异支撑

`git diff --stat 1edf2d..f82c844`：18 files changed, 4941 insertions(+), 14 deletions(-)。新增 `src/data_analysis/md_operations.py`、`md_readers.py`、`tests/test_md_*.py`；扩展 `schemas/evidence_package.schema.json`（+185）与 `analysis_run.schema.json`（+36），修改 `pyproject.toml`、registries、`evidence.py`、`inventory.py`。这支撑上述“新 node ID / 新 ruff 规则路径来自本次提交”的判断。

## 6. 结论清单

- **本次引入的回归/新失败（pytest）**：10 项，见第 3 节列表。
- **既有基线问题（pytest）**：11 项，两树相同 node ID 与断言，非本次 MD 修改造成。
- **被修复的问题**：0。
- **Ruff**：既有 64 exact + 3 行号迁移；本次新增 31 exact（17 个新 rule+path）。
- **不可比较项**：无依赖版本导致的不可比较；baseline 缺 `md` extra 属打包差异，已记录但不影响两树源码加载判定。
- 本任务只做归因，不修改生产代码或测试，不绕过门禁。报告与分类数据已发布到 diagnostics 分支。

