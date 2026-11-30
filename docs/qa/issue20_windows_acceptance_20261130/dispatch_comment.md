## 本地 Windows Agent — 一次性完整验收任务（Tester-only）

**本任务由负责人明确授权现在启动。** 本评论覆盖此前“必须等 PR 合并后才开始 Windows 验收”的等待状态：允许先对下面冻结的 Draft 候选 SHA 做隔离环境验收；这只是候选版本验收，**不代表 PR 已合并，也不授权合并或改写任何 PR**。

目标：尽可能在同一轮中完成 Provider 本地全量测试、Pipeline→Data_analysis 真实 API 联调、真实已登记 Artifact 后处理、AnalysisRun/派生 Artifact/QC/Evidence 持久化、幂等与失败场景验证，并把可公开的完整证据直接发布回 GitHub。

### 1. 本轮必须使用的精确版本

| 模块 | 仓库 / PR | 分支 | 固定 SHA |
|---|---|---|---|
| 003 Provider | `Tuzhidingdong/Data_analysis#25` | `feat/pipeline-job-scoped-analysis-api-20261130` | `2a167cd0a432e1925b657e34d9be0e27ad15d0f3` |
| 003 集成基线 | `Tuzhidingdong/Data_analysis#22` | `integration/003-unified-baseline-20261130` | `613fcf6d0e6fad5d78b158d813c8ffa9a0e8d764` |
| 001 Caller + Producer | `Tuzhidingdong/Computation--pipeline#57`（其父基线是 PR #49） | `feat/job-scoped-data-analysis-caller-20261130` | `c47382d82a8f95b6f9e2aff8ccd9779913fdcd52` |
| 001 Producer 父提交 | `Tuzhidingdong/Computation--pipeline#49` | `feat/job-record-artifact-manifest-20261130` | `eeae3ad106eb9a1e104cea22c580ae6499f9f353` |
| 002 Builder + Reader 运行时 | `Tuzhidingdong/chem-scitoolkit` | 不使用可移动分支名 | `2f5a65d62529ba1477a185dd6d13c9a233fbdf06` |

契约固定为 `pipeline-job-analysis/1.0.0`，Provider 入口为 `data_analysis.pipeline_api.run_job_analysis(request, *, project_root)`。

先用 Git 验证所有 SHA 与远端一致，并验证 Pipeline PR #57 确实包含 PR #49 的父提交。若任何 refs 不匹配，停止该部分测试并报告实际值，不得自动切换到 main、最新分支或其他提交。

### 2. 环境准备：完全隔离，不污染用户现有环境

1. 在临时目录创建独立 clone/worktree；不要在用户正在使用的工作目录直接切换分支或覆盖文件。
2. 新建专用 Python venv，按各仓库当前 pyproject/workflow 要求安装依赖；不得修改全局 Python、现有 venv、现有依赖配置或 BAT。
3. 确认 chem-scitoolkit 实际安装来源对应精确 SHA `2f5a65d62529ba1477a185dd6d13c9a233fbdf06`；在同一个 venv 中实际 import `CP2KInputBuilder`、`read_cp2k_energy_file`，并验证 legacy tuple Reader 仍可用。
4. 对用户现存数据库和 Artifact Store 先做只读盘点。需要写入的测试数据库、AnalysisRun、Derived Artifact、Evidence 全部落在临时副本/隔离项目中；不得修改原始数据库或原始 Artifact 文件。
5. 记录 Windows 版本、Python 版本、依赖版本、三个仓库实际 HEAD、chem-scitoolkit 安装 SHA、完整命令和环境变量名称（不记录密钥值）。

### 3. 先跑完候选代码测试，不把本地测试冒充 Hosted CI

在上述精确 SHA 和隔离 venv 中：

- 按 Data_analysis PR #25 当前 workflow 执行全部测试：focused/new tests、完整 `pytest`、`compileall`；必须使用真实命令并保存完整 stdout/stderr、exit code。
- 按 Pipeline PR #57 当前 workflow 执行 caller 相关测试、完整 pytest 和 compileall；确认 PR #49 的 Job Record / Manifest 回归仍在。
- 执行 chem-scitoolkit 对应回归，特别是 Builder + named seven-field .ener Reader 同包 import、七字段映射、legacy tuple 兼容和 diffusion fitter import。
- 不允许删除/跳过失败测试来获得通过；遇到失败保留原始日志、失败用例、堆栈和复现命令。

说明：Provider Hosted Actions runs `46349138619` 和 `46349131366` 已由负责人各自触发过一次 rerun，但重跑后仍立即结束，job 仍无 runner ID、steps 和 logs。你可以记录这一状态，但**本地测试通过不能写成 GitHub Actions 通过**。

### 4. 真实跨仓库端到端验收（本任务核心）

在本机现有项目/Artifact Registry 中寻找真实、已登记、可追溯的 Job 和原始 CP2K/MD Artifact。优先覆盖：

- 一个真实 DFT Job：完整 Job Record、same-Job Artifact Manifest、SHA 与源 lineage；
- 若存在满足当前 Reader 限制的真实 MD Job，再执行 `md.rdf` 和 `md.msd`；不得为了凑数使用伪造轨迹。

**必须从 Pipeline 实际调用链发起**，使用 PR #57 的真实 caller/adapter 构造 request，再调用 PR #25 的公开 API；不能只手工拼一个 request JSON，也不能用 Mock/Recording/Stub 替代这次联调。验证流程：

1. Pipeline Job Record 中存在稳定 `job_record_id`、scheduler `job_id`、backend、完整同 Job Artifact 列表和 canonical manifest SHA。
2. Pipeline 发出的请求符合 v1.0.0；`selected_input_artifact_ids` 是完整清单的子集；Project Manifest SHA 与 Job Artifact Manifest SHA 分开；`manifest_id` 可缺省，不得伪造。
3. Data_analysis 只按 Artifact ID 通过自己的 Registry 重新解析所有 Manifest members；实际校验字节 SHA、size、format、role、direction、parent lineage 和 Job 绑定。确认 caller 提供的 path/URI 不会被当作权威路径直接打开。
4. 至少完成一个真实受支持操作，并在真实 API 路径中创建/读取 AnalysisRun、派生 Artifact 和 Evidence Package。
5. Pipeline 收到响应后，将完整 receipt 持久化到对应 Task 的 `result_json.analysis_receipt`；核对 request/job/manifest digest、AnalysisRun locator、实际 consumed inputs、派生 Artifact ID/SHA、operation/version、QC、Evidence ID/SHA 和 producer provenance 均可追溯。
6. 对 MD：只在真实 Artifact 符合当前支持条件时执行（固定拓扑多帧 XYZ、三维周期恒定 cell，且 cell/PBC/timestep/units/wrapping 等所需元数据有明确证据）。不满足就记录明确 blocker，不猜元数据、不补默认科学参数。
7. 对 DFT：按当前真实注册的 DFT operation 执行；未实现的 operation 应明确返回 unsupported/blocked，不得绕过 Registry 或调用未注册算法。

如果本机没有可用的真实 Job Record / Artifact 组合，**不要制造一个真实 Job、不要把合成 fixture 说成真实样本**。可以完成隔离的代码/API 测试，但真实样本验收必须标为 BLOCKED，并指出缺的是哪个真实记录、Artifact 或来源证据。

### 5. 同一轮完成幂等、拒绝路径和格式审计

在隔离数据库/副本上执行，不触碰原始数据：

- 相同 Job + operation/version + selected Artifact IDs/SHA + parameters/metadata，用相同 idempotency key 连续执行两次：确认返回相同 AnalysisRun/Derived Artifact/Evidence 引用，没有重复产物。
- 相同 key、不同 fingerprint：确认明确返回 `IDEMPOTENCY_CONFLICT`，且不覆盖已有产物。
- 对隔离副本逐一验证 missing Artifact、SHA/size 错配、cross-Job Artifact、重复 Artifact ID、role/format/parent 不匹配、unsupported operation；均应 fail-closed，并确认虚假 caller path 不会绕过 Registry。
- CP2K trajectory FORMAT：显式 PDB/DCD/ATOMIC 但仅有 XYZ 时必须拒绝；缺少 FORMAT 时记录 XMOL/defaulted；只有确有同 Job 转换来源及 provenance 的 XYZ 才可作为转换结果接受。
- 对失败请求核对 Pipeline 不会 fallback 到 legacy unscoped DFT API，且 blocked/failed receipt 与 blocking reasons 被保留。

### 6. QC 结果必须如实解释

Artifact Registry 完整性通过、文件能解析、AnalysisRun 成功，均不等于科学 QC 通过。当前 Provider 对没有独立 QC 证据的任务会返回 `scientific_quality_control=not_assessed`。请原样记录这个状态，不能把它改写成 passed/科学有效。本轮只验收软件链路、数据完整性、来源追溯和当前已实现的 QC 行为，不自行发明科学 QC 规则。

### 7. 安全边界

- Tester-only：**禁止修改任何产品源代码、测试代码、配置、依赖 pin、BAT、PR 分支或用户数据库**；发现 bug 只报告复现证据。
- 不合并 PR #25/#57/#49/#9，不推 main，不改写现有 PR 历史。
- 不 SSH/SCP，不提交 sbatch，不启动 CP2K，不连接/占用 HPC，不进行新的计算作业。
- 不上传真实输入结构、坐标、轨迹、原始日志、密钥或其他私有数据。公开证据只保留脱敏后的 ID/路径、SHA、格式/大小/角色、运行摘要及必要错误信息。

### 8. 交付与发布（必须直接回到 GitHub）

报告不能只留在本地，也不能让用户转交。请在 Data_analysis 仓库创建独立验收分支（先检查分支是否存在；存在时使用不覆盖的后缀），只提交脱敏后的验收材料，不改产品代码/既有 PR 分支。建议交付：

- `acceptance_report.md`：结论先行，按 Provider tests / Pipeline tests / real DFT / real MD / live API handoff / persistence / idempotency / fail-closed / QC 分项给出 PASS、FAIL 或 BLOCKED。
- `acceptance_summary.json`：机器可读汇总。
- 环境与精确 SHA 清单、完整命令记录、pytest/compileall 日志、端到端 stdout/stderr、exit code。
- 脱敏后的真实 Job Manifest 摘要、Provider response、AnalysisRun、Derived Artifact、Evidence JSON/schema 校验结果及 SHA 清单。
- 必要的关键截图/诊断图；截图不得泄露私有结构、坐标、密钥或敏感路径。

完成后在本 Issue #20 评论发布：验收分支名、提交 SHA、报告链接、实际运行的真实 Job 类型、每项 PASS/FAIL/BLOCKED、尚存阻塞及证据链接；并交叉评论 Data_analysis Issue #24、Computation--pipeline Issue #53 和 PR #25/#57。若任何部分无法执行，要明确写出真实阻塞，不得用合成测试、静态检查或“命令 exit 0”替代真实端到端结果。

**完成标准：** 一次报告覆盖本评论第 3–6 节全部可执行项目；无法执行的项目要有具体证据和原因。不要拆成多个未经协调的本地任务，也不要等用户把报告复制回来。
