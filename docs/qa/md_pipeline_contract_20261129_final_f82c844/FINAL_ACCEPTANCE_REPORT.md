# Data_analysis 003 combined B1+B2 — Windows 最终验收（精确 SHA `f82c844…`）

任务来源：Data_analysis PR #14 `issuecomment-7253882969`。角色：tester only；未开发代码、未改源码/测试/schema/依赖/registry/PR、未运行 CP2K、未连接 SSH/HPC/Slurm、未运行真实 UCAS RDF/MSD、未上传原始科研数据或私有路径。

## 0. 最终结论：**BLOCKED**（组合验收未通过）

- 软件测试层：**BLOCKED**（focused 与 full suite 均有失败；ruff 97 errors）。
- 真实已注册数据解析层：**PASS**（UCAS-C1 `.ener` Artifact 真实 reader 成功，七字段精确匹配）。
- 科学 QC：**NOT_ASSESSED**（未做、也不应基于现有元数据做 RDF/MSD）。

## 1. 精确 checkout 与环境

- 仓库：`Tuzhidingdong/Data_analysis`，PR #14 分支 `feat/md-pipeline-contract-20261129`，detached HEAD `f82c8447117b95bb8618069b3c81b4e160088d73`（`git ls-remote refs/pull/14/head` 已核对，未测 `9f600bc…`/`970633ae…`）。
- 测试前后 `git rev-parse HEAD` 均为该 SHA；`git status --short` 为空。安装过程中产生的 `scientific_data_analysis.egg-info` 与 `__pycache__` 为生成物，已在最终校验前清理，源码树未改。
- 复用 PR #12 准备的隔离 venv（路径脱敏为 `<workspace>\venv-md-003`）；Windows 10，基础与 venv Python 3.12.4，pip 26.3，Git 2.56.0.windows.4。
- venv 版本：Data_analysis 0.1.0、chem-scitoolkit 0.1.0、ASE 3.30.0、MDAnalysis 2.11.0、NumPy 2.5.5、SciPy 1.18.1、pytest 9.2.0、jsonschema 4.26.0、ruff 0.17.6。

### 安装命令与结果

```
python -m pip install -e ".[md,dev,eis]"        # 退出码 0
python -m pip install "jsonschema>=4.26,<5"    # 退出码 0
```

从精确最终树执行；未替换 CST commit、未移除 provenance gate、未用本地 editable CST 冒充。

## 2. Source verification / PEP 610（PASS）

- `direct_url.json`：`url=https://github.com/Tuzhidingdong/chem-scitoolkit.git`、`vcs_info.vcs=git`、`vcs_info.commit_id=9fdc9d8010b854fd0a79daf912738150d4044f05`。
- `md_reader_capabilities()`：`chem_scitoolkit_source_verified=true`，`chem_scitoolkit_source_sha=9fdc9d8010b854fd0a79daf912738150d4044f05`。
- B2 `data_analysis.md_operations.md_capabilities()`：`chem_scitoolkit_source_verified=true`、`chem_scitoolkit_source_sha=9fdc9d8010b854fd0a79daf912738150d4044f05`；`md.msd` 的 `chem_scitoolkit_diffusion_fit=true` 且 `chem_scitoolkit_source_verified=true`，与 B1 同一 SHA。
- 旧环境报告的 BLOCKED 来自 PR #12 父树常量 `87a061…`；最终 SHA 已改为 `9fdc9d8…` 并暴露 verified 字段，旧结论不适用于本树。

## 3. 必需测试命令与结果（精确退出码/耗时）

| 命令 | 退出码 | 耗时 s | 摘要 |
|---|---:|---:|---|
| `python -m pytest tests/test_inventory.py -q -rs` | 0 | 0.249 | 8 passed |
| `python -m pytest tests/test_md_energy_semantics.py -q -rs` | 0 | 0.406 | 13 passed |
| `python -m pytest tests/test_md_postprocessing.py -q -rs` | 1 | 2.056 | 3 failed, 17 passed |
| `python -m pytest tests/test_md_pipeline_contract.py -q -rs` | 1 | 2.427 | 6 failed, 25 passed |
| `python -m pytest tests/test_md_real_numerics.py -q -rs` | 1 | 2.166 | 1 failed, 6 passed |
| `python -m pytest -q -rs` | 1 | 4.415 | 21 failed, 166 passed |
| `python -m compileall -q src tests` | 0 | 0.093 | 通过 |
| `python -m ruff check src tests` | 1 | 0.066 | Found 97 errors（56 fixable） |

Focused 结果不与 full suite 混同。ruff 可用并已真实执行，不是 unavailable。

## 4. 五个关键真实数值用例（必须执行，不跳过）

`tests/test_md_real_numerics.py` 共 7 个 node ID，全部执行、无 skip；五个关键类别：

| 类别 | node ID | 状态 |
|---|---|---|
| MDAnalysis InterRDF 正交盒子独立参考 | `test_real_mdanalysis_interrdf_matches_independent_minimum_image_reference` | PASSED |
| identical-selection 自配对排除 | `test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs` | **FAILED**（`assert_allclose` RDF 数组不匹配，3/6 bins） |
| CST diffusion fitter 1D/2D/3D fit-window | `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[1-20.0]` / `[2-10.0]` / `[3-6.666666666666667]` | 3 × PASSED |
| MDAnalysis EinsteinMSD time-origin/stride/unit | `test_real_mdanalysis_einstein_msd_matches_time_origin_reference_and_stride_units` | PASSED |
| MDAnalysis 标准三斜盒子 RDF 参考 | `test_real_mdanalysis_interrdf_matches_ase_reference_for_canonical_triclinic_cell` | PASSED |

FakeRDF/FakeMSD 契约测试未计入数值证据。一个关键真实数值用例失败，因此该 gate 为 BLOCKED；未改测试或实现来强制通过。

## 5. Schema / dispatcher

- `jsonschema.Draft202012Validator.check_schema()`：`analysis_run.schema.json`、`evidence_package.schema.json` 均 PASS（`$schema=draft/2020-12`）。
- 通过仓库既有 helper（`tests/test_md_pipeline_contract.py::_project` / `_install_fake_rdf` / `_run_pipeline`）生成真实 Evidence Package 实例，用 `evidence_package.schema.json` 验证：**FAIL**，`ValidationError: [] should be non-empty`（`datasets` 违反 `minItems: 1`）；这是 schema/contract 层面的 BLOCKED，不是科学 QC。
- dispatcher 幂等与冲突测试：`test_same_idempotency_request_reuses_artifacts_run_and_evidence`、`test_same_idempotency_key_with_changed_parameters_fails_closed`、`test_same_idempotency_key_with_changed_source_metadata_fails_closed` 均 PASSED（3 passed）。

## 6. 已注册 UCAS-C1 `.ener` Artifact（真实 reader，PASS）

在既有授权本地研究 workspace 中找到已注册 Artifact，未创建新 Artifact、未复制原始文件：

| 项 | 值 |
|---|---|
| Artifact ID | `ART-C75F93FECC50408C` |
| source SHA-256 | `0453242c3e054d0e97868d69fba580ea4019cddafca2fdebefa7757fc07dd54a` |
| registry 文件大小 | 19,912 bytes |
| reader API / ID | `my_sci_toolkit.simulation.cp2k.read_cp2k_energy_file` / `chem-scitoolkit-cp2k-energy` |
| 已验证 CST source SHA | `9fdc9d8010b854fd0a79daf912738150d4044f05` |
| 行数 | 151（`n_records=151`，与 CST structured reader 151 行一致） |
| 七字段 | `step`, `time_fs`, `kinetic_energy_hartree`, `temperature_K`, `potential_energy_hartree`, `conserved_quantity_hartree`, `used_time_s` 全部存在且与 pinned CST reader 对应列逐值精确匹配 |
| 单位 | step=1, time=fs/ps, energy=hartree, temperature=K, used_time=s |
| 时间单调 | true |
| 读前/读后源 SHA | 相同，Artifact 未变 |
| `total_energy` alias | 不存在 |

该结果只证明解析/托管兼容，不代表热力学或轨迹科学 QC。未对 UCAS 数据运行 RDF/MSD：现有数据缺明确 topology/atom mapping、坐标单位、timestep/wrapping、有效 3×3 cell/PBC，按指令停止，不创建 derived Artifact/Analysis Run。

## 7. 失败分类与阻塞清单

- 软件测试失败（21 项 full suite）中包含既有 DA 侧缺陷/测试期望不匹配（CSV Sniffer、force-table 检测、EIS、XRD、provenance-test 双参数等），以及本树新增 MD 侧失败：
  - 5 项 `Distribution.version`/monkeypatch 相关（Python 3.12 `importlib.metadata.version()` 调用 fake `distribution()` 返回对象无 `.version`）——测试替身与环境交互问题。
  - blocker code 期望不匹配：`XYZ_TOPOLOGY_OR_FRAME_INVALID` vs `VARIABLE_CELL_UNSUPPORTED` / `PBC_METADATA_MISMATCH`。
  - status 期望不匹配：`tool_unavailable`/`blocked` vs `blocked`/`completed`。
  - 1 项真实 MDAnalysis InterRDF 数值不匹配（关键 gate）。
- ruff 97 errors（未自动修复）。
- dispatcher Evidence Package `datasets=[]` 不满足 schema `minItems=1`。
- 科学 QC：NOT_ASSESSED，缺拓扑/单位/时间基准/cell/PBC 权威元数据。

## 8. 最终状态

**BLOCKED** —— PEP 610 来源验证、B1/B2 capability、真实 `.ener` Artifact 解析均 PASS；但 focused/full 测试、关键真实数值用例之一、ruff 与 dispatcher Evidence Package schema 验证未通过。未合并任何 PR，未切换 ready-for-review，未运行 CP2K/HPC/Slurm 或真实 UCAS RDF/MSD。

原始 stdout/stderr 与机器可读结果见同目录日志（已脱敏）。

