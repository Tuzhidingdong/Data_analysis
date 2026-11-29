# 003-C-FIX — Windows 精确版本验收报告（tester only）

派单：PR #14 comment `7255403694`（实现报告 `7255326372`）。角色：独立测试，不开发、不修代码；未运行真实 UCAS RDF/MSD、CP2K、HPC、SSH 或 Slurm；未修改实现分支、PR #14 head/metadata 或任何代码分支。

## 0. 结论摘要

| 项目 | 结果 |
|---|---|
| 目标 SHA `18cc63908da1766d2c019ab5cda7347751771f3f` 源码身份 | VERIFIED（API tarball，tree `ae91517c95ca56a7f3dd92eee0a53e82989d356c`，85/85 blob 一致） |
| Python import 路径来自该检出 | PASS |
| `python -m pytest -q -rs tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py` | exit **1**；`4 failed, 47 passed in 1.97s` |
| 9 个指定 node | **6 PASS / 3 FAIL** |
| 全部 4 项失败相对起始基线 `f82c844…` | **均为既有基线失败，非 C-FIX 引入**（基线为 `10 failed, 41 passed`） |
| `python -m compileall -q src tests` | exit **0**，无错误 |
| 安全门禁（PEP 610 来源 / commit） | 未弱化：`source_verified=false`、`source_sha=null`、CP2K energy reader `available=false` |
| variable-cell / PBC mismatch / optional reader blocker | 指定 node 均 PASS |
| 测试后 checkout 状态 | HEAD 与测试前一致，`git status --porcelain` 为空，无 pycache/egg-info/pytest cache 残留 |

## 1. 目标与环境

- Repository：`Tuzhidingdong/Data_analysis`（private）
- Branch：`fix/md-test-contract-regressions-20261129`
- Exact code HEAD：`18cc63908da1766d2c019ab5cda7347751771f3f`
- Starting baseline：`f82c8447117b95bb8618069b3c81b4e160088d73`
- 提交元数据：parent = `f82c844…`，提交信息首行 `Fix MD dispatcher contract regressions`，作者日期 2026-11-29T11:43:30Z

本地已有 DA 仓库先做只读检查，未 reset/clean/覆盖：
- `local_e2e_hpc_20261129\checkouts\da` HEAD `1edf2d28…`，有既存未跟踪 `src/data_analysis/__pycache__/`（未触碰）
- `pr15_phase2_acceptance_20261129\repos\da` HEAD `1edf2d28…`，clean

Git-over-HTTPS 到 github.com 在本机被重置，因此目标源码通过认证的 GitHub API tarball 获取（与之前验收一致）；以 API commit/tree/blob 重建比对证明源码与精确 SHA 完全一致。为跟踪工作树清洁度，在 tarball 检出目录内建立**本地完整性基线 commit** `30ca2aa4a4cd6fac4bafabf3d17228f7a1101a7e`（它不是上游 SHA；上游身份由 tree/blob 匹配证明）。证据：`cfix_source_verification.json`。

环境（完整输出 `logs/cfix_environment.txt`）：

- Windows 10 Enterprise G build 19044
- Python 3.12.4；pip 24.0；pytest 9.2.0
- NumPy 1.26.4 → `D:\Anaconda\Lib\site-packages\numpy\__init__.py`
- SciPy 1.13.1 → `D:\Anaconda\Lib\site-packages\scipy\__init__.py`
- ASE 3.29.0 → `D:\Anaconda\Lib\site-packages\ase\__init__.py`
- MDAnalysis 2.11.0 → `F:\cp2k practical\outputs\da_pr14_acceptance_20261129\venv\Lib\site-packages\MDAnalysis\__init__.py`
- chem-scitoolkit 0.1.0 → editable `file:///C:/Users/Administrator/.gemini/config/skills/chem-scitoolkit`；`direct_url.json` 无 `vcs_info.commit_id`
- `data_analysis.__file__` = `F:\cp2k practical\outputs\da_pr14_acceptance_20261129\cfix_src\src\data_analysis\__init__.py`（确认 import 来自目标检出，不是旧 editable 安装）

CST 来源校验输出：`chem_scitoolkit_expected_source_sha=9fdc9d8010b854fd0a79daf912738150d4044f05`，`chem_scitoolkit_source_sha=null`，`chem_scitoolkit_source_verified=false`，CP2K energy reader `available=false`，理由为 `installed source is not https://github.com/Tuzhidingdong/chem-scitoolkit`。未伪造 provenance。

## 2. 命令与退出码

| 命令 | exit | 结果 |
|---|---|---|
| `python -m pytest -q -rs tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py` | 1 | `4 failed, 47 passed in 1.97s` |
| `python -m compileall -q src tests` | 0 | 无错误 |
| 补充（仅用于逐 node 状态）：`python -m pytest -v -rs <同上两个文件>` | 1 | 同上 4 失败 |

原始日志：`logs/cfix_focused_pytest.txt`、`logs/cfix_compileall.txt`、`logs/cfix_verbose_nodes.txt`；控制台 `logs/cfix_console.txt`。

## 3. 9 个指定 node 逐项状态

| # | node | C-FIX `18cc639` | 基线 `f82c844` | 分类 |
|---|---|---|---|---|
| 1 | `test_b1_source_verification_reasons_flow_into_energy_capability[missing_direct_url-direct_url.json is missing]` | PASS | FAIL | C-FIX 修复 |
| 2 | `[wrong_repository-installed source is not]` | PASS | FAIL | C-FIX 修复 |
| 3 | `[missing_vcs_info-no verifiable Git vcs_info.commit_id]` | **FAIL** | FAIL | 既有基线失败 |
| 4 | `[wrong_commit-installed]` | PASS | FAIL | C-FIX 修复 |
| 5 | `test_legacy_dispatcher_signature_remains_compatible` | **FAIL** | FAIL | 既有基线失败 |
| 6 | `test_embedded_extxyz_cell_change_between_frames_is_blocked` | PASS | FAIL | C-FIX 修复 |
| 7 | `test_xyz_preflight_blocks_embedded_pbc_mismatch` | PASS | FAIL | C-FIX 修复 |
| 8 | `test_reader_unavailable_is_a_typed_blocker` | PASS | FAIL | C-FIX 修复 |
| 9 | `test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit` | **FAIL** | FAIL | 既有基线失败 |

小计：6 PASS / 3 FAIL；C-FIX 相对基线把 5 个 node 从 FAIL 修为 PASS，没有把任何 PASS 变成 FAIL。

额外失败（不在指定 9 node 内）：`test_msd_requires_time_basis_and_wrapping_declaration` 在 C-FIX 与基线均 FAIL。

## 4. 失败证据与分类

完整 stdout/stderr 和第一个完整 traceback 保存在 `logs/cfix_focused_pytest.txt` / `logs/cfix_verbose_nodes.txt`。逐项：

1. `test_legacy_dispatcher_signature_remains_compatible`
   - `tests/test_md_pipeline_contract.py:244`：`AssertionError: assert 'blocked' == 'completed'`
   - 基线 `f82c844` 同样 FAIL → **既有基线失败**，非 C-FIX 引入；本机 CST provenance 不可验证也可能影响 reader 可用性，但未经修改代码无法进一步归因。

2. `test_b1_source_verification_reasons_flow_into_energy_capability[missing_vcs_info]`
   - `tests/test_md_pipeline_contract.py:532`：期望原因 `no verifiable Git vcs_info.commit_id`，实际 `chem-scitoolkit source revision mismatch: expected 9fdc9d80…, installed unknown`
   - 两者均为 fail-closed，差异是原因文案；基线同样 FAIL → **既有基线失败**（依赖环境：本机 CST 为 file:// editable，无 VCS commit）。

3. `test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit`
   - `tests/test_md_postprocessing.py:371`：`AssertionError: assert 'tool_unavailable' == 'completed'`
   - 基线同样 FAIL → **既有基线失败**；本机 CST 来源未验证，fitter 被判不可用，属于依赖环境影响因素。

4. `test_msd_requires_time_basis_and_wrapping_declaration`（额外）
   - `tests/test_md_postprocessing.py:395`：期望 `COORDINATE_WRAPPING_UNSPECIFIED`，实际 `DIFFUSION_FITTER_UNAVAILABLE`
   - 基线同样 FAIL → **既有基线失败**；同样受本机 CST 来源未验证影响。

分类结论：**没有一项失败可归因于 C-FIX 引入**；4 项均为既有基线失败，其中 3 项与本机 CST PEP 610 来源不可验证直接相关。按要求未修复、未改代码或测试。

## 5. 门禁与边界核验

- PEP 610 来源校验仍要求 `https://github.com/Tuzhidingdong/chem-scitoolkit` 与精确 commit `9fdc9d80…`；未验证时 reader 保持 unavailable/fail-closed，没有弱化。
- `test_embedded_extxyz_cell_change_between_frames_is_blocked` 与 `test_xyz_preflight_blocks_embedded_pbc_mismatch` 均 PASS → variable-cell / PBC mismatch 仍按明确 blocker 拒绝。
- `test_reader_unavailable_is_a_typed_blocker` PASS → optional reader 仍为 typed blocker，未伪装成功。
- 未运行真实 UCAS RDF/MSD、CP2K、HPC、SSH、Slurm；未使用用户科研数据。

## 6. 测试后完整性

- `git rev-parse HEAD` 前后均为本地基线 `30ca2aa4a4cd6fac4bafabf3d17228f7a1101a7e`（上游 SHA 身份由 tree 匹配证明）。
- `git status --porcelain` 前后均为空；`__pycache__` 数 0、`.pytest_cache` 不存在、无 egg-info 残留。
- 未把日志或 pycache 留在代码检出内；日志全部保存在检出目录之外。

## 7. 证据路径

- `REPORT.md`（本报告）、`results.json`
- `logs/cfix_environment.txt`、`logs/cfix_focused_pytest.txt`、`logs/cfix_compileall.txt`、`logs/cfix_verbose_nodes.txt`、`logs/cfix_baseline_focused_pytest.txt`、`logs/cfix_baseline_verbose_nodes.txt`、`logs/cfix_console.txt`
- `cfix_source_verification.json`、`cfix_node_comparison.json`
- `scripts/cfix_prepare.py`、`scripts/run_cfix.ps1`、`scripts/compare_nodes.py`
