# Issue #20 — 一次性 Windows 完整验收报告（tester only, 2026-11-30）

授权依据：Data_analysis Issue #20 comment `7269314629`。本轮为**候选 Draft SHA 验收**，不代表 PR 已合并；未修改任何产品代码、测试、配置、依赖 pin、BAT、PR 分支或用户数据库；未合并任何 PR；未 SSH/SCP、未 sbatch、未启动 CP2K、未连接 HPC。

## 0. 结论先行

| 分项 | 结果 |
|---|---|
| 固定 SHA 与 PR #57 → PR #49 祖先关系 | **PASS** |
| Provider 候选代码测试（DA PR #25） | **FAIL**：focused `33 failed, 166 passed`；full 因 `tests/test_eis.py` collection error 中断；`--continue-on-collection-errors` 为 `46 failed, 310 passed, 1 error`；compileall PASS |
| Pipeline 候选代码测试（CP PR #57） | **FAIL**：多个定向测试 PASS，但 full `39 failed, 418 passed, 3 skipped`；`test_scientific_planning_e2e.py` 定向 2 failed；compileall PASS |
| CST 回归（精确 pin `2f5a65d…`） | **PASS**：`46 passed`；Builder / seven-field reader / legacy tuple 同包 import 可用 |
| Live upstream handoff（PR57 real adapter → PR25 API） | **FAIL**：DA synthetic force-table live test 因 PR25 拒绝 `source_class=synthetic_test` 失败；CST live builder PASS |
| 真实 DFT Job 端到端 | **BLOCKED**：本机没有含 `job_record_id` 的真实 Job Record / same-Job Artifact Manifest；不得伪造 |
| 真实 MD Job 端到端 | **BLOCKED**：无满足条件的真实 Job 与轨迹来源证据；不得补元数据 |
| 隔离 live API：幂等/冲突/fail-closed/FORMAT | **PASS**：25 项契约测试全部通过（隔离临时项目，非真实样本） |
| QC 语义 | 保留 `scientific_quality_control=not_assessed`；未自行宣称科学 QC 通过 |
| 总体处置 | **BLOCKED / 未通过候选验收**：存在可复现的代码缺陷与真实样本缺口，不可合并或标记为就绪 |

Hosted Actions runs `46349138619` / `46349131366` 仍无 runner ID、steps 与可读日志；本报告的本地测试结果不等于 GitHub Actions 通过。

## 1. 精确版本与祖先核对（全部通过）

| 模块 | 固定 SHA | 实测 |
|---|---|---|
| DA PR #25 `feat/pipeline-job-scoped-analysis-api-20261130` | `2a167cd0a432e1925b657e34d9be0e27ad15d0f3` | API tarball tree `c73ee8ec…`，147/147 blob 一致 |
| DA PR #22 `integration/003-unified-baseline-20261130` | `613fcf6d0e6fad5d78b158d813c8ffa9a0e8d764` | tree `6cdef8ba…`，blob 全部一致 |
| CP PR #57 `feat/job-scoped-data-analysis-caller-20261130` | `c47382d82a8f95b6f9e2aff8ccd9779913fdcd52` | git detached worktree，clean |
| CP PR #49 `feat/job-record-artifact-manifest-20261130` | `eeae3ad106eb9a1e104cea22c580ae6499f9f353` | git detached worktree，clean |
| CST commit | `2f5a65d62529ba1477a185dd6d13c9a233fbdf06` | git detached worktree，clean |

PR #57 的 base 即 PR #49 head；`compare(PR49...PR57)` = `ahead 2, behind 0, merge_base=eeae3ad…`，确认 PR #57 包含 PR #49 父提交。所有 PR 仍 Draft/open/unmerged。

DA 仓库 git-over-HTTPS 在本机被重置，因此 DA 两份 checkout 经认证的 GitHub API tarball 获取并逐 blob 校验；每个 tarball 检出内建立本地完整性 baseline commit，仅用于跟踪工作树清洁度，不冒充上游 SHA。证据：`da_checkouts.json`、`da25_checkout.json`。

## 2. 隔离环境

- Windows 10 Enterprise G build 19044；CPython 3.11.10；pip 24.0；pytest 9.2.0。
- 专用 venv：`F:\cp2k practical\outputs\da_issue20_20261130\venv003`（从机器现有 CPython 3.11 创建，未触碰全局 Python、现有 venv、依赖配置或 BAT）。
- DA 依赖安装：先按 workflow 执行 `pip install -e ".[dev,eis,tabular,science-analysis,neware,plotting,dft,md]"`，因 `cp2k-output-tools==0.5.0` 要求 `regex<2022.0` 且 Windows/CPython 3.11 无对应 wheel、缺少 MSVC 编译环境而失败；随后安装除 `dft` 外 extras 成功，并以 `--no-deps` 安装 `cp2k-input-tools==0.9.3` / `cp2k-output-tools==0.5.0` 及 click/Jinja2/pint/pydantic/transitions。`pip check` 仍报告两项不兼容：`numpy 2.4.6` 与 `regex 2026.11.25` 不满足 cp2k-output-tools 0.5.0 的 pin。此环境偏差如实记录，未修改 pin。
- CP 依赖：`pip install -r requirements-literature-acquisition.txt` 成功。
- 版本：ase 3.30.0、jsonschema 4.26.0、numpy 2.4.6、pandas 3.1.1、MDAnalysis 2.11.0、chem-scitoolkit 0.1.0、PyMuPDF 2.2、python-docx 1.2.0、requests 2.34.2。完整 `logs/environment_inventory.txt`。
- CST PEP 610：`direct_url.json` = `{"url":"https://github.com/Tuzhidingdong/chem-scitoolkit.git","vcs_info":{"commit_id":"2f5a65d…","requested_revision":"2f5a65d…","vcs":"git"}}`；`md_reader_capabilities()` 返回 `source_verified=true`、`source_sha=2f5a65d…`。安装时对 git URL 使用了**进程级** `GIT_CONFIG_COUNT` URL rewrite，指向本机同一精确 commit 的镜像 clone（因为直连 clone 被网络重置）；未改全局 git 配置，未伪造 SHA 或 URL。`CP2KInputBuilder`、`read_cp2k_energy_file`、`calculate_diffusion_coefficient` 在同一 venv 实际 import 成功；legacy tuple reader 签名 `(ener_file_path) -> pandas.DataFrame` 可用。

## 3. 候选代码测试（真实命令，未删/未跳过失败）

### DA PR #25

| 命令 | exit | 结果 |
|---|---|---|
| workflow focused pytest（14 个文件） | 1 | `33 failed, 166 passed in 7.43s` |
| `pytest -q` | 2 | `tests/test_eis.py` collection error：`re.error: missing ), unterminated subpattern at position 4` |
| `pytest -q --continue-on-collection-errors`（补充诊断） | 1 | `46 failed, 310 passed, 1 error` |
| `compileall -q src` | 0 | 无错误 |

主要失败根因（均保留完整堆栈在日志中）：
1. `src/data_analysis/artifact_store.py:45` 使用 `PureWindowsPath` 但 import 只含 `Path, PurePosixPath` → `NameError`，导致 10 项 managed-handoff/Artifact 解析失败（候选代码缺陷，非环境）。
2. `build_evidence_package()` 输出 `contract_version=1.1.0`，测试与 schema 期望 `1.0.0`，导致 13 项 evidence 契约失败（候选代码/测试不一致）。
3. `tests/test_eis.py` 因 `src/data_analysis/eis.py:27` 的正则 `r"\\s*(?:/|\\(|...)"` 中 `\\(` 被当作字面反斜杠+分组起始，导致 unmatched group（候选代码缺陷）。
4. 其余失败包括 figure axis label、neware 目录、DFT resolver tampering 消息、legacy dispatcher 状态、B1 source reason 文案等；未逐项修补，日志逐条保留。

### CP PR #57

| 命令 | exit | 结果 |
|---|---|---|
| real DA artifact-chain integration（`PIPELINE_DATA_ANALYSIS_SOURCE_ROOT=''`） | 0 | 1 skipped（Hosted 约定，非通过） |
| `test_scientific_planning_e2e.py` | 1 | 2 failed, 4 passed |
| `test_source_preprocessor.py` + `test_preprocessing_pipeline.py` | 0 | 4 passed |
| `test_project_pipeline_e2e.py` | 0 | 3 passed |
| `test_task4b_joint_e2e.py` | 0 | 6 passed, 11 subtests |
| `test_model_recipe_planner.py` + `test_project_model_flow.py` | 0 | 39 passed, 14 subtests |
| `pytest -q`（full） | 1 | `39 failed, 418 passed, 3 skipped, 140 subtests` |
| `compileall -q pipeline_contracts tests examples` | 0 | 无错误 |

Full suite 失败包含 `test_real_workflow.py`、`test_workflow.py` 的多个用例、`test_scientific_planning_e2e.py` 2 项、`test_scientific_reasoning_engine.py` 2 项。已保存全部失败节点与堆栈（`logs/cp_full.txt`、`test_summaries.json`）。典型环境/候选问题包括 vendored SKILL.md SHA-256 mismatch（Windows 行尾）、Packmol 缺失、sqlite 锁/window 调度语义等；未删测试、未改代码。

### CST

`pytest -q tests` → exit 0，`46 passed, 1 warning`。

## 4. 隔离 live API handoff、幂等、fail-closed

- `pytest -v -rs tests/test_pipeline_job_analysis_api.py tests/test_cp2k_trajectory_format_contract.py tests/test_chem_scitoolkit_unified_pin.py` → **25 passed**：
  - Job Manifest canonicalization、两个 Manifest SHA 分离、manifest_id 可缺省、digest tampering、member 子集、Registry 重新解析、size/SHA、幂等 fingerprint conflict 不覆盖、missing manifest id 非 readiness gate、unregistered operation 不 fallback、derived Artifact 复用不覆盖、response 使用 caller v1.0.0 字段。
  - FORMAT：PDB/DCD/ATOMIC 显式拒绝，缺失 FORMAT → XMOL/defaulted，同 Job 转换来源需 source hash/parent lineage。
  - CST unified pin：Builder + named seven-field reader 同包 import；legacy tuple reader 语义保留。
- 这些使用隔离临时项目与真实 API 实现，但**不是真实样本**；不替代真实 Job 端到端。

## 5. 真实样本端到端：BLOCKED

只读盘点结果（`real_inventory.json`）：
- 10 个本地 `*.sqlite`：没有任何 `job_records`/`job`/`analysis` 表或行。
- 10 个 DA Artifact Registry 共 37 个已登记 Artifact：均为合成/验收夹具或导入样本；**没有任何记录含 `job_record_id` 或 same-Job Artifact Manifest 绑定**（JSON 全量扫描只命中 schema 定义文件）。
- 因此不存在“真实 DFT Job + 完整同 Job Artifact Manifest + SHA/lineage”组合；也不存在满足当前 Reader 限制并带明确 cell/PBC/timestep/units/wrapping 来源证据的真实 MD Job。

按派单要求，未制造真实 Job、未把合成 fixture 说成真实样本、未补默认科学参数。**真实 DFT 与真实 MD 端到端均为 BLOCKED**，缺的是真实 Job Record、同 Job Manifest 与其来源证据，而非命令未执行。

此外，PR #57 的 `OptionalLiveUpstreamIntegrationTests::test_live_data_analysis_synthetic_force_table_path` 在设置 `DATA_ANALYSIS_SOURCE_ROOT` 后真实执行但失败：PR #25 的 `register_inputs()` 拒绝 `source_class="synthetic_test"`（`ValueError: unsupported source_class`），说明两分支间存在接口语义不一致；同组 CST live builder 测试 PASS。

## 6. QC 与安全边界

- 当前 Provider 对缺少独立 QC 证据的任务返回 `scientific_quality_control=not_assessed`；本报告原样保留，未改写为 passed 或科学有效。
- 未运行 CP2K/HPC/SSH/Slurm；未创建 Slurm job；未读取或上传密钥；未修改原始数据库或原始 Artifact；所有写入仅发生在隔离临时项目/副本。
- 未合并 PR #25/#57/#49/#9，未推 main，未改写任何 PR 历史。

## 7. 交付清单

- `acceptance_report.md`（本报告）、`acceptance_summary.json`
- `environment_inventory.txt`、`sha_inventory.json`
- `logs/*.txt`：全部命令 stdout/stderr、exit code、pytest 摘要与失败节点
- `da_checkouts.json`、`da25_checkout.json`、`real_inventory.json`、`test_summaries.json`
- `scripts/`：可复现命令与只读盘点脚本

## 8. 给线上 Agent 的最小修复建议（不自行修改）

1. `artifact_store.py` 补 `PureWindowsPath` import 或改用 `PurePath` 判定绝对路径。
2. 统一 evidence `contract_version`：Provider 输出与 schema/test 固定为 `1.0.0`（Issue 指定契约 `pipeline-job-analysis/1.0.0`）。
3. 修复 `eis.py` `_UNIT_SUFFIX` 正则转义（`\\(` → `\(`，`\\)` → `\)` 等）。
4. 对齐 PR #57 live 测试的 `source_class` 与 PR #25 接受的枚举，或更新测试用例；不得为了让测试通过而放宽 Registry 安全校验。
5. 提供真实 Job Record / same-Job Artifact Manifest 后，再在隔离副本上完成真实 DFT（及满足条件的 MD）端到端验收。
