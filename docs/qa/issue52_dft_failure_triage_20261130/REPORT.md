# Issue #52 Windows DFT 失败分类（tester-only / diagnostics）

## 结论摘要

- 在 PR #51 **精确 head `873aa220581bcef9f0cda92fa31c96e02f5e6b6f`** 上重新执行 Issue #30 的同一组 8 个测试文件。开跑前重新读取 PR HEAD，与 Issue 给定 SHA 一致；API tarball 的 158/158 blob 与 commit tree 逐一校验一致（`.agents/skills` 路径差异为打包差异，内容 SHA 相同）。
- 组合命令结果：**15 failed / 93 passed，退出码 1**。逐文件独立执行得到相同的 15 个失败 node ID，**无顺序依赖 / 交叉污染**。
- 与 base `5964f68f1b365b55467366646556ea6525b0f60b` 对比：**15 个失败完全相同，PR #51 未新增也未修复任何失败**；93 passed 比 base 的 91 passed 多 2，来自 PR #51 新增的 2 个通过测试。
- 分类结果：**TEST_FIXTURE_EXPECTATION_STALE 9 项、TEST_COMPATIBILITY 5 项、SCHEMA_OR_CONTRACT_MISMATCH 1 项**。当前证据**没有**指向 parser/数值产品缺陷的失败；唯一真实产品侧问题是 Evidence Package 生成器与已发布 schema/docs 的合同版本漂移。
- 可选依赖 `cp2k-output-tools` 确实未安装（MSVC 14.0 构建失败），但**它不是任何一项失败的原因**；两项 reader 测试失败于 fixture/monkeypatch 问题。可选 reader 覆盖仍为 ENVIRONMENT_BLOCKED，不能用 skip 冒充通过。
- 所有 15 项都可形成**独立最小开发任务**；本任务未修改任何产品代码、测试、schema、registry、workflow 或 golden fixture，PR #49/#51 保持 Draft 未合并。

## 1. 环境与命令

| 项目 | 实测值 |
|---|---|
| OS | Windows-10-10.0.19044-SP0 |
| Python | 3.12.4 (Anaconda, MSC v.1929 64 bit) |
| pytest | 9.2.0 |
| NumPy / SciPy / ASE | 2.5.5 / 1.18.1 / 3.30.0 |
| Matplotlib / Pillow / openpyxl / pandas | 3.11.2 / 13.0.0 / 3.1.5 / 3.1.1 |
| jsonschema / ruff | 4.26.0 / 0.17.6 |
| cp2k-output-tools / cp2k-input-tools | NOT_INSTALLED |
| 导入来源验证 | `data_analysis.*` 全部来自 `<QA_TREE>/src`，非 venv 旧安装包 |

精确命令（`<PY>`=venv Python，`<QA_TREE>`=隔离精确树；`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider` 保证不写回树）：

| 命令 | 退出码 |
|---|---|
| `curl … /pulls/51`（开跑前重读 head） | HTTP 200，head=`873aa220…` |
| `curl … /tarball/873aa220…` + `/git/commits/873aa220…` + `/git/trees/a60dfe70…?recursive=1` | HTTP 200，158 blobs，truncated=false |
| `<PY> verify_tree.py` | 0（158/158 一致） |
| `<PY> probe_env.py` | 0 |
| `<PY> -m pip install cp2k-output-tools==0.5.0` | **1**（`regex` wheel 构建失败，需 Microsoft Visual C++ 14.0） |
| `<PY> run_tests.py`（8 个文件逐个 + 组合） | 0（驱动脚本本身）；各 pytest 子命令退出码均为 1 |
| `<PY> analyze_failures.py` / `make_classification.py` | 0 |
| `<PY> capture_probes.py`（9 个诊断探针） | 0 |

完整 stdout/stderr 见 `logs/`（每个文件独立一对 + `combined_*`），均为 UTF-8、含全部 node ID、断言 diff 与 traceback。

## 2. 可复现结果（退出码均为 1）

| 测试文件 | 结果 |
|---|---|
| `tests/test_cp2k_pdos.py` | 2 failed / 37 passed |
| `tests/test_cp2k_scf_convergence.py` | 3 failed / 21 passed |
| `tests/test_cp2k_cube.py` | 2 failed / 13 passed |
| `tests/test_dft.py` | 1 failed / 5 passed |
| `tests/test_dft_artifact_api.py` | 2 failed / 3 passed |
| `tests/test_dft_readers.py` | 2 failed / 13 passed |
| `tests/test_dft_provenance_storage.py` | 2 failed / 0 passed |
| `tests/test_dft_evidence.py` | 1 failed / 1 passed |
| 组合 8 文件 | **15 failed / 93 passed** |

per-file 失败集合与组合失败集合完全相同（差集为空）→ 无 ORDER_DEPENDENCY。

## 3. 逐项分类（15 项）

| # | node ID（简写） | 分类 | 首个失败 | 能否独立最小任务 |
|---|---|---|---|---|
| 1 | `test_cp2k_pdos.py::test_curve_hartree_density_is_normalized_reciprocally_to_states_per_ev` | TEST_FIXTURE_EXPECTATION_STALE | `Cp2kPdosParseError: filename kind scope conflicts with the PDOS list header` | 是 |
| 2 | `test_cp2k_pdos.py::test_incremental_parser_enforces_line_header_column_and_row_caps[content3-limits3-row safety limit]` | TEST_FIXTURE_EXPECTATION_STALE | 期望 `row safety limit`，实际 `non-numeric content at line 7` | 是 |
| 3 | `test_cp2k_scf_convergence.py::test_cp2k_output_reader_is_built_in_and_registered` | TEST_FIXTURE_EXPECTATION_STALE | `-0.0517` vs `-0.0517469533 ± 5.2e-08` | 是（需负责人确认语义） |
| 4 | `test_cp2k_scf_convergence.py::test_generic_energy_prose_is_not_treated_as_force_eval_energy` | TEST_FIXTURE_EXPECTATION_STALE | `unsupported_format` vs `parsed` | 是 |
| 5 | `test_cp2k_scf_convergence.py::test_scf_output_commit_is_recoverable_without_dangling_artifacts[after_first_artifact_registration-1]` | TEST_FIXTURE_EXPECTATION_STALE（需 #57 交叉核对） | `assert 3 == (1 + 1)` | 是 |
| 6 | `test_cp2k_cube.py::test_negative_grid_counts_preserve_angstrom_coordinate_convention` | TEST_COMPATIBILITY | `pytest.approx() does not support nested data structures` | 是 |
| 7 | `test_cp2k_cube.py::test_nul_bytes_are_reported_before_ase_and_source_is_unchanged` | TEST_FIXTURE_EXPECTATION_STALE（Windows 保留文件名） | `source_unavailable` vs `corrupt_input` | 是 |
| 8 | `test_dft.py::test_force_table_requires_all_explicit_mapping_and_vector_columns` | TEST_FIXTURE_EXPECTATION_STALE | `delimited_text` vs `unknown` | 是 |
| 9 | `test_dft_artifact_api.py::test_resolver_rechecks_sha256_and_rejects_tampering` | TEST_FIXTURE_EXPECTATION_STALE | `artifact size mismatch: expected 18, found 19` vs `SHA-256 mismatch` | 是 |
| 10 | `test_dft_artifact_api.py::test_project_analysis_run_rejects_unregistered_or_tampered_output_artifacts` | TEST_COMPATIBILITY | `'bytes' object has no attribute 'read_bytes'` | 是 |
| 11 | `test_dft_readers.py::test_pdos_reader_uses_registered_cli_and_returns_units` | TEST_FIXTURE_EXPECTATION_STALE | `parse_failed` vs `parsed` | 是 |
| 12 | `test_dft_readers.py::test_cp2k_output_tools_is_an_explicit_alternate_reader` | TEST_COMPATIBILITY | `parse_failed` vs `parsed`（`fake_import() got an unexpected keyword argument 'package'`） | 是 |
| 13 | `test_dft_provenance_storage.py::test_project_provenance_verifies_registered_artifact_hash_and_persists_run` | TEST_COMPATIBILITY | `run_dft_operation() got multiple values for argument 'operation_id'` | 是 |
| 14 | `test_dft_provenance_storage.py::test_project_provenance_rejects_modified_registered_source` | TEST_COMPATIBILITY | 同上 | 是 |
| 15 | `test_dft_evidence.py::test_combined_dft_md_evidence_is_written_and_validates_as_a_real_instance` | SCHEMA_OR_CONTRACT_MISMATCH | schema `const '1.0.0'`，实例 `'1.1.0'` | 是（需负责人决策） |

机器可读逐项详情（含证据行号、最小修复建议、独立任务判定）：`classification.json`。

## 4. 关键证据与最小修复建议

1. **PDOS 头/文件名冲突**：fixture 头为 `Projected DOS for atom list 1`（`test_cp2k_pdos.py:33`），文件名却含 `k1` 原子种 token（`:137`）；`cp2k_pdos.py:353-354` 对 kind/list 冲突 fail-closed。最小修复：改 fixture 文件名或头，使 scope 一致；**不得**削弱 scope 校验。
2. **PDOS row-limit 断言**：`test_cp2k_pdos.py:487` 用转义的 `\\n` 字面量追加第三行，`probe_pdos_caps.py` 重现 `non-numeric content at line 7`，row-limit 错误被提前的非数值错误遮蔽。最小修复：改成真实换行。
3. **SCF 精度**：源行打印 `-5.17E-02` = `-0.0517`，而能量差为 `-0.05174695329998258`；`cp2k_scf.py:66-67` 明确保留 `cp2k_change_column`。测试期望的精度不在源记录中（`probe_scf_precision.py`）。最小修复：按源打印精度断言，或由负责人决定是否改为由能量重算并文档化；**不得**单纯放宽容差掩盖误差。
4. **CP2K 输出身份**：prose fixture 缺少 `PROGRAM STARTED` / `GLOBAL| RUN_TYPE` / `ENERGY|`（`inventory.py:171-175` 的识别条件），所以正确返回 `unsupported_format`。最小修复：给 fixture 增加合法 CP2K 标记，保留误导性 prose 行。
5. **SCF 恢复计数**：故障注入后 2 条记录（源+JSON），重试后 3 条（源+JSON+PNG），而测试已断言 `derived_artifacts` 有 2 项，故“最终总数=2”的期望自相矛盾（`probe_scf_recovery.py`）；journal 中 `registered_artifacts=[]` 但输出文件有 2 项（`probe_scf_journal.py`）。最小修复：修正期望计数；journal 记账单独交 #57 核对。
6. **pytest.approx 嵌套**：pytest 9.2.0 不支持嵌套序列，测试在 `test_cp2k_cube.py:131` 对二维 voxel vectors 使用 approx。最小修复：逐分量比较或用 `numpy.testing.assert_allclose`。
7. **NUL Cube fixture**：fixture 名为 `nul.cube`，在 Windows 是保留设备名，`Path.is_file()` 为 False → `source_unavailable/source_resolution`；改用 `cube_with_nul.cube` 后产品正确返回 `corrupt_input/nul_byte_preflight`（`probe_cube_nul2.py`）。Issue #30 真实损坏 Cube 也返回 `corrupt_input`。最小修复：改 fixture 文件名；**不得**把 corrupt 静默归类为 source unavailable。
8. **通用表格格式**：`delimited_text` 在 `formats.json:228-245` 已注册为 `.txt/.csv` 的通用候选（标注 `generic-table tests only`），测试期望 `unknown` 已过时。最小修复：期望 `delimited_text` 并断言 confidence 为非验证候选。
9. **resolver 篡改**：篡改内容长度从 18 变 19 字节，`artifact_store.py:80-82` 先做 size 检查。最小修复：用等长篡改或同时接受两类完整性错误；**不得**为迁就测试调整校验顺序。
10. **测试 helper 传参**：`_sha(path: Path)`（`:14`）被以 `b"forged output"` 调用（`:164`）。最小修复：直接 hash bytes 或写临时文件。
11. **PDOS CLI reader**：`formats.json` 中 `cp2k_pdos` 的候选顺序为 `cp2k-pdos-native` → `cp2k-output-tools`；probe 显示即使伪造 CLI 可用，仍选中 native 并因 fixture 无列头而 `parse_failed`（`probe_reader_pdos.py`）。最小修复：测试显式传 `reader_id="cp2k-output-tools"`，或给出合法列头；**不得**改 reader 优先级。
12. **importlib monkeypatch**：`fake_import(name)` 不接受 `package=` 关键字，产品导入路径带该参数 → `parse_failed`（`probe_reader_alt.py`）。最小修复：`def fake_import(name, package=None)`，或缩小 patch 范围。
13/14. **operation_id 重复传参**：测试同时以位置参数和 `operation_id=` 关键字调用 `run_dft_operation`（`test_dft_provenance_storage.py:41,102`），而签名为 `run_dft_operation(operation_id, **parameters)`。最小修复：删除重复关键字。
15. **合同版本漂移**：`evidence.py:681,706` 生成 `contract_version="1.1.0"`，而 `schemas/evidence_package.schema.json:955-956` 对 `scientific-evidence-export` 固定 `1.0.0`，且 `docs/DA3_ARCHITECTURE_DECISION.md:21`、`docs/INTEROPERABILITY_UPGRADE_REPORT.md:149` 明确消费者使用 1.0.0。最小修复：生成器回到 1.0.0，或由负责人正式批准 1.1.0 并**同步**更新 schema、docs 与消费者；**不得**只改 schema const 压掉断言。

## 5. 交给线上 #57 交叉核对

- 第 15 项是唯一真实产品侧合同漂移；是否升级合同需 owner 决定。
- 第 5 项涉及恢复 journal 记账，本地只能确认现象与计数，根因请静态审查判定。
- 第 3 项涉及 SCF change 列的科学语义（打印列 vs 由能量重算），需 owner 决策。
- 其余 12 项证据均指向测试 fixture/测试 API 用法，足以形成独立测试修复任务。

## 6. 边界声明

- 未修改任何产品代码、测试、schema、registry、workflow、golden fixture 或质量门禁。
- 未运行 CP2K / HPC / Slurm，未访问或上传用户 CP2K 原始目录。
- 日志仅含合成测试输出、失败栈与脱敏环境信息；所有私有路径/用户名已替换为占位符。
- PR #49 / #51 保持 Draft，未合并；本报告只发布在独立验收分支。
