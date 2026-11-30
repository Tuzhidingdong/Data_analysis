# Pipeline 001 ↔ 003 Job Artifact / Evidence Contract

**状态：`pipeline-job-analysis` v1.0.0 字段契约已冻结；003 实现候选见 Data_analysis PR #25（Draft，CI 待确认）**  
**日期：2026-11-30（UTC+8）**  
**目标：** 为同一 Pipeline Job 的完整 Artifact 清单、003 分析执行、AnalysisRun、Derived Artifact 和 Evidence Package 建立可审计、可幂等、fail-closed 的交接边界。

本文件只定义接口设计和当前差距，不代表接口实现完成，也不授权 Windows 验收、HPC 连接或 CP2K 执行。

## 1. 职责与不可跨越的边界

| 系统 | 权威职责 | 不得由其替代 |
|---|---|---|
| Pipeline 001 | Project Run / Workflow Task / Job Record 生命周期；确定一次 Job 的权威 Artifact 清单；发起分析请求并持久化结果引用 | 不复制 003 Artifact Registry、Reader、QC 或 Evidence Builder |
| Pipeline 002（chem-scitoolkit） | 结构/有限体系 Builder、CP2K 输入/输出验证及其工具版本证据 | 不拥有 Project Run、全局 DAG、Artifact/Evidence 生命周期或 HPC 调度 |
| Pipeline 003（Data_analysis） | 注册 Artifact 的解析与 SHA 复核、Reader/Operation、AnalysisRun、QC、Derived Artifact、Evidence Package | 不扫描目录猜测 Job 成员，不创建/重建 001 Job，不做 HPC 调度 |

**权威来源规则：** 001 Job Record 是本次 Job 成员关系的唯一上游来源。003 只能消费随请求显式提交、且能在 003 Artifact Registry 中按 Artifact ID 重新解析和复核的成员。目录扫描、文件名相关性、相邻目录、调用者提供的任意路径，都不能建立 Job 归属。

## 2. 本轮核对的精确基线与状态

### Pipeline 003 — Data_analysis

- 仓库：`Tuzhidingdong/Data_analysis`
- 集成候选：PR #22，分支 `integration/003-unified-baseline-20261130`
- 候选 HEAD：`613fcf6d0e6fad5d78b158d813c8ffa9a0e8d764`
- 状态：Open / Draft / 未合并；这是本设计稿的基线，不是已冻结发布版。
- 统一基线文档：`docs/003_UNIFIED_BASELINE.md`
- 当前通用请求/响应：`schemas/data_analysis_request.schema.json` 与 `schemas/data_analysis_response.schema.json`，均为 contract 1.0.0。
- PR #16 的 Job-scoped MD API：分支 `feat/cp2k-md-auto-metadata-20261129`，HEAD `562ac689610387bc5076ec9f0087762056423b7b`。该 API 的 `run_md_operation(..., job_artifacts=...)` 已要求显式提供来自一个 Job Record 的成员清单，并校验每项 Job 引用、Artifact ID、SHA、格式、语义角色和已登记路径；它不扫描目录，也不按文件名推断成员。

### Pipeline 001 — Computation--pipeline

- Issue #34 仍 Open；Manifest-first / prepared-input 整合候选为 PR #37。
- PR #37 分支：`integration/manifest-prepared-input-handoff-20261130`
- PR #37 当前候选 HEAD：`8b37fa336ae5aa2a056fe1dc2291ea1a467c7c1c`
- PR #37 仍为 Open / Draft。该 HEAD 的 Hosted Actions run `46326114108`（DFT profile validation）和 `46326114149`（Mock adapter contracts）均成功；这只证明该分支的 Hosted 测试，不等于跨仓库 Artifact/Evidence 闭环或 Windows 验收通过。
- 当前可见 Pipeline-side模型文件 `pipeline_contracts/models.py`（blob `d0608e95a1e46ea662aeea239f4649830e079cf9`）定义了 `JobReference(job_id, task_id, backend_id)`、`HpcJobRecord` 和 `AnalysisRequest`。当前 `HpcJobRecord` 有 `output_artifacts`，`AnalysisRequest` 有选定的 `input_artifacts` 和 `upstream_job_reference`，但没有显式的 `job_record_id` 与完整 `job_artifacts` 字段。
- 当前 `WorkflowStore` 将 Task/Attempt/Event 和执行结果持久化在 SQLite；执行结果可保存 `output_artifacts`。但现有结构不能据此证明它持久化了包含输入、全部输出、角色与成员关系的完整权威 Job Artifact 清单。
- 当前 `real_workflow.py` 的 Data_analysis 分析调用把选中的 Artifact 作为 `input_artifacts=(artifact,)` 传递，并传入 `upstream_job_reference`；没有把同一 Job 的完整清单交给 003。

**判定：001 现有模型尚未满足本 Issue 的输入契约。** PR #37 的 Hosted CI 为绿不能替代 Job Record 模型与完整清单的冻结。

### Pipeline 002 — chem-scitoolkit

- Builder / Validator 候选：PR #1，分支 `dft-finite-cluster-production-interfaces`，HEAD `fcdb0405b0336a50bab46947039a700505a2a00a`。
- 接口审计文档：PR #7，HEAD `81172da72d0230e4f6f0e2ee8fd20e77b7b99941`；文档建议 PR #1 作为当前 Builder/Validator pin。
- `build_finite_system` 返回 CP2K 输入文本；生成文件、Artifact 注册和 Project Run 生命周期仍由 001/003 负责。
- .ener 命名字段 Reader 候选：PR #5，HEAD `9fdc9d8010b854fd0a79daf912738150d4044f05`。Data_analysis PR #22 当前 `pyproject.toml` 的 `md` extra 正是 pin 到该 SHA。
- PR #1 和 PR #5 **不能当作一个已集成版本使用**：GitHub compare 显示两分支 `diverged`，PR #5 相对共同祖先只有 1 个提交，而 PR #1 分支领先 16 个提交。两者在同一 Python 环境中通过同一 `my_sci_toolkit` distribution 安装时，不能同时靠两个互不相同的 Git URL pin 保证两套 API 都存在。

**判定：002 的 Builder 与 Data_analysis 当前声明的 chem-scitoolkit Reader 依赖还没有统一到一个可安装、可复现的 commit。** 需要 002 提供一个包含所需 Builder 和 Reader API 的整合 SHA；003 的 md extra 与 001 安装/运行文档随后必须共同 pin 到同一个 SHA（或明确设计并验收隔离环境，不能默认存在）。

## 3. 当前 1.0.0 契约的缺口

003 当前通用 request 1.0.0 包含 `input_artifact_ids`、`operation_ids`、`parameters`、`pipeline_context.upstream_job_reference`、`pipeline_task_id` 和 `idempotency_key`。response 1.0.0 返回 AnalysisRun IDs、output Artifact IDs、Evidence Package path/SHA/schema version、warnings/blocking reasons 和状态汇总。

这适合普通单/多输入分析请求，但**不足以表达“这些 Artifact 是同一 Job Record 的完整权威成员集合”**。仅靠 `upstream_job_reference` 字符串，无法证明某个 Artifact 属于该 Job；仅传 selected input IDs，也无法解析需要联合读取的 CP2K `.inp/.out/.restart/.ener` 与 position XYZ。

需要同时解决以下差距：

1. 明确稳定的 `job_record_id`，不得把 scheduler `job_id`、Pipeline `task_id`、`project_run_id` 互相替代。
2. 将同一 Job 的完整 Artifact 清单作为独立字段持久化并传递；selected inputs 只是完整清单的子集。
3. 每个成员必须绑定 Artifact ID、SHA-256、format、role 与相同 Job 身份；不能让调用者用任意路径或文件名创建归属。
4. 明确计划 CP2K 版本与输出实际观察到的 CP2K 版本；保留检查证据，不以配置值冒充运行时版本。
5. 在 AnalysisRun 与 Evidence 中保存输入/输出 Artifact ID + SHA、operation/version/parameters、Reader/依赖版本、QC 状态和来源 Job Record。
6. 明确重试、幂等与重复请求冲突行为；禁止重试覆盖既有派生结果或 Evidence。

## 4. 建议的字段级请求契约

建议在通用 request 1.0.0 之外增加**Job-scoped request 1.0.0**（或待版本策略确认后将通用契约升级至 1.1.0）。这是设计建议；在 001 字段命名和 002 依赖 SHA 未冻结前，不生成伪装成已生效的 JSON Schema。

### 4.1 请求顶层

| 字段 | 类型/要求 | 语义 |
|---|---|---|
| `contract_id` / `contract_version` | 固定字符串 | 独立标识 Job-scoped 请求版本；不改变现有 1.0.0 消费者 |
| `request_id` | 非空字符串 | 一次提交的唯一标识 |
| `project_root` | 由 003 本地 API 接收 | 仅用于定位 003 的项目注册库；不授权访问任意路径 |
| `project_run_id` | 非空字符串 | 001 的 Project Run 身份 |
| `workflow_run_id` | 可空字符串 | 若 001 当前模型有独立 Workflow Run，则填写；不得用 Task ID 冒充 |
| `task_id` / `stage_id` | 非空字符串 | 001 的工作流 Task/Stage 身份 |
| `job` | 对象 | `job_id`、`job_record_id`、`backend_id`、`task_id`；明确 scheduler Job 与持久化 Job Record 的区别 |
| `producer` | 对象 | 001 repo、branch、commit SHA、Job Record schema/API version |
| `job_artifacts` | 非空数组 | 同一 Job Record 的完整、权威成员清单，见 4.2 |
| `selected_input_artifact_ids` | 非空唯一 ID 数组 | 本次 operation 实际选择的输入；必须是 `job_artifacts` 的子集 |
| `operation_id` / `operation_version` | 非空字符串 | 003 注册的操作及版本 |
| `parameters` / `metadata` | 对象 | 调用方确认的参数/元数据；不能覆盖或伪造 Artifact 注册记录中的事实 |
| `idempotency_key` | 非空字符串 | 由 001 对同一 Job + operation + 参数组合稳定生成 |
| `output_policy` | 对象 | 派生 Artifact 与 Evidence Package 的输出要求 |

### 4.2 Job Artifact 成员

每一项至少包含：

| 字段 | 类型/要求 | 处理规则 |
|---|---|---|
| `artifact_id` | 非空字符串 | 003 Registry 中已登记的不可变 Artifact ID |
| `sha256` | 64 位十六进制 | 必须与 003 Registry 记录及实际字节复核一致 |
| `format_id` | 注册格式 ID | 不接受仅由文件扩展名推断出的格式 |
| `role` | 受控语义角色 | 例如 `cp2k_input`、`cp2k_output`、`restart`、`energy`、`position_trajectory`、`force_trajectory`、`stdout`、`stderr` |
| `job_reference` | 与顶层 Job 完全相同 | 003 对每一项执行同 Job 校验 |
| `size_bytes` | 非负整数 | 与 Registry 和文件实际大小核对 |
| `media_type` | 可选字符串 | 仅作类型/展示辅助，不替代 `format_id` |
| `parent_artifact_ids` | 唯一 ID 数组 | 保留派生/输入结构 lineage |
| `reported_locator` | 可选 URI/路径字符串 | 仅作为上游报告的定位信息；**不能作为文件访问授权** |

完整清单必须包含该 Job 的所有已注册输入/输出成员，而不是只包含当前分析选中的一两个 Artifact。若 Job Record 指向了一个尚未注册到 003 的文件，003 必须返回 `MISSING_ARTIFACT` / blocked，不能扫描目录补齐。

### 4.3 结构、元素、版本与执行元数据

- 结构/元素映射：优先从已注册的 CP2K 输入、结构 Artifact 和 Parser 证据读取；调用者元数据只可补充来源明确且与解析结果无冲突的信息。冲突必须进入 `METADATA_AMBIGUITY` 或 `METADATA_SOURCE_CONFLICT`。
- CP2K 版本：分开记录 `planned_version` 与 `observed_version`；后者必须来自该 Job 的可信输出/执行证据，二者不一致须阻断对应验证。
- 执行时间：记录 Job 提交/开始/结束时间及来源；不得从文件 mtime 推断作业时间。
- stdout/stderr：作为独立注册 Artifact 成员传递其 ID/SHA/role；不要把完整日志字符串塞进 Job Record 或 API 请求。
- producer provenance：001 repo/branch/commit、Job Record ID、backend、scheduler Job ID、Task/Run ID。
- consumer provenance：003 repo/commit、Data_analysis package version、Reader/Operation ID+version、Python/MDAnalysis/ASE/chem-scitoolkit 版本。

### 4.4 003 的读取约束

1. 先验证顶层 Job 身份、清单非空、成员 ID 唯一、所有成员 `job_reference` 一致。
2. 对每个 Artifact ID 通过 003 官方 Artifact Store resolver 重新定位；核对 registry 记录、字节数、SHA-256、format、role、父子 lineage。请求中的 path/URI 不得直接打开。
3. 校验 selected inputs 是清单子集，且操作所需角色恰好满足 cardinality（例如唯一 CP2K input、唯一 position trajectory；可选 .out/.restart/.ener 按 Parser 契约判定）。
4. 任一成员缺失、重复、跨 Job、SHA/size 不匹配、symlink/越界路径、格式/角色不支持或元数据冲突时，fail closed；不得退化为目录扫描或文件名猜测。
5. 只把被实际消费的 Artifact 记为 AnalysisRun 的 input lineage；同时将完整 Job 清单的 canonical digest / Job Record ID 记入 provenance，方便追溯清单完整性。

## 5. 建议的 Analysis Result / Evidence 契约

返回内容至少包括：

| 字段 | 语义 |
|---|---|
| `request_id`、`job_record_id`、`project_run_id`、`task_id` | 精确回指请求和上游记录 |
| `status` | `completed` / `partial` / `blocked` / `failed`，只描述执行结果 |
| `analysis_run_id` | 003 持久化 AnalysisRun 的稳定 ID |
| `input_artifacts[]` | 实际被消费的 Artifact ID、SHA、format、role |
| `job_artifact_manifest_sha256` | 顶层完整 Job Artifact 清单的 canonical SHA-256 |
| `derived_artifacts[]` | 每个派生 Artifact ID、SHA、format、role、parent IDs |
| `operation` | operation ID/version、parameters、effective parameters |
| `software` | 003 commit/package、Reader、CP2K Parser、MDAnalysis、ASE、chem-scitoolkit 版本 |
| `qc` | 独立 QC 状态、检查项、warnings/errors；禁止把 parse success 等同于 scientific QC pass |
| `evidence_package` | Evidence Package ID、SHA-256、schema version、持久化 locator |
| `provenance` | Job/Run/Task 身份、producer/consumer、started/finished time、source/derived hashes |
| `blocking_reasons[]` | 稳定错误码、消息、相关 Artifact ID |

建议稳定错误码：`MISSING_ARTIFACT`、`ARTIFACT_SHA_MISMATCH`、`ARTIFACT_SIZE_MISMATCH`、`CROSS_JOB_ARTIFACT`、`UNSUPPORTED_FORMAT`、`ROLE_MISMATCH`、`PARSE_FAILURE`、`METADATA_AMBIGUITY`、`METADATA_SOURCE_CONFLICT`、`QC_BLOCKED`、`IDEMPOTENCY_CONFLICT`。内部异常可不同，但 003 对上游必须归一化到版本化错误码。

`analysis_success` 不是错误码；执行成功也不能替代独立的 parse/QC/analysis-eligibility 状态。

## 6. 幂等、重试和持久化语义

- 001 为同一 `job_record_id + operation_id/version + selected Artifact IDs/SHA + canonical parameters + metadata` 生成稳定 `idempotency_key`。
- 003 对请求规范化后的内容计算 fingerprint。相同 key + 相同 fingerprint：返回既有 AnalysisRun/Derived Artifact/Evidence 引用（或可验证地恢复既有响应），不重复产生输出。
- 相同 key + 不同 fingerprint：返回 `IDEMPOTENCY_CONFLICT`，不覆盖旧结果。
- 不同 request_id 但相同 idempotency key/fingerprint：按同一逻辑请求处理，并返回既有结果；保留请求审计记录。
- 临时 IO/基础设施失败允许用同一 key 重试；源 Artifact 缺失、SHA 错配、格式不支持、元数据歧义和 QC blocked 不允许通过重试绕过。
- Derived Artifact 和 Evidence 只能追加登记，禁止覆盖既有对象；所有派生对象必须记录 parent Artifact IDs/SHA 与 operation/version/parameters。
- 001 必须持久化完整上游 Job 清单及其 canonical digest；003 必须在 AnalysisRun/Evidence 记录中回传并保存该 digest。

## 7. 实现前置条件与验收顺序

以下条件全部满足后，才允许从本设计稿进入接口源码实现：

1. **001 冻结 Job 模型：** Issue #34 主集成候选完成必要复审；明确 Project Run、Workflow Run、Task/Stage、scheduler Job ID、稳定 Job Record ID 的字段与语义；持久化同一 Job 的完整 Artifact 清单（包含输入、所有已注册输出、SHA、format、role、size、parent lineage）；给出 schema/API version、owner、PR/branch/HEAD SHA。
2. **002 冻结单一可安装 pin：** 在不丢失兼容性的前提下，把 PR #1 finite-system Builder/Validator 与 Data_analysis 所需 PR #5 named .ener Reader 对齐到一个可安装 commit；更新双方依赖声明并核对真实 import API。若采用隔离环境，必须提供并验证明确的跨环境调用协议。
3. **003 冻结基线：** PR #22 集成分支确定；PR #16 的 `job_artifacts` API 与 PR #22 统一基线完成兼容整合；明确通用 request 1.0.0 的兼容策略（新增独立 job-scoped contract 或升级版本）。
4. **接口实现：** 在 003 分支实现字段/schema/API、错误码归一化、幂等持久化和端到端合成测试；001 按冻结模型接线，不另建 Artifact Store。
5. **跨仓库集成冻结：** 001/002/003 的 PR、branch、HEAD SHA 与 schema/API owner 一并记录；任何依赖 SHA 改变都必须重跑相应契约测试。
6. **Windows 验收：** 仅在上述实现合并到指定集成分支且 SHA 冻结后启动。Local Agent tester-only，不得修改代码/配置/依赖；使用明确指定的真实注册 Artifact，检查完整 Job 清单到 Evidence 回传。
7. **HPC 边界：** 本 Issue 不授权 SSH/SCP/sbatch/CP2K 或任何 HPC 资源操作；不得把 Windows 本地验证扩大为远程计算。

## 8. 当前结论

现在可以完成的是契约设计与差距登记；现在不能诚实宣称的是线上接口闭环和 Windows 验收。

当前至少有两个明确阻断：
- 001 候选模型没有稳定 `job_record_id` / 完整 `job_artifacts` 请求字段与持久化清单；
- 002 Builder PR #1 和 Data_analysis 所 pin 的 Reader PR #5 不在同一整合 commit 上。

因此本文件先以独立设计稿交付。实现开始门槛不是“某个 PR 有绿灯”，而是三个仓库的精确契约与单一依赖版本已固定。

---

## 9. 2026-11-30 契约冻结与双边实现状态（本节优先于历史快照结论）

本节更新本设计稿在 Issue #24 / Pipeline Issue #53 并行实现后的真实状态。第 2、7、8 节中的“当前缺少 Job Record”“002 pin 尚未统一”“实现尚不可开始”等内容是 2026-11-30 早期设计审计时的历史快照；**以下精确 PR / SHA 和 v1.0.0 字段契约覆盖这些旧结论**。本节不把两个 Draft PR 的并行实现等同于已合并的跨仓库闭环。

### 9.1 冻结的共享 API

- Contract ID：`pipeline-job-analysis`
- Contract version：`1.0.0`
- Data_analysis 公开入口：`data_analysis.pipeline_api.run_job_analysis(request, project_root=...)`。
- 与 Pipeline PR #57 对齐的真实 v1.0.0 字段：producer 使用 `pipeline_commit`，不重复要求嵌套 `workflow_run_id`（顶层请求与完整 Job Reference 仍需一致）；`output_policy` 使用 `persist_derived_artifacts=true`、`create_evidence_package=true`；成功回执使用 `consumed_input_artifacts[]` 与嵌套 `operation={operation_id, operation_version, effective_parameters}`。003 同时保留旧 `input_artifacts` / flat operation 字段作为兼容别名。
- Request / response Schema：`schemas/pipeline_job_analysis_request.schema.json`、`schemas/pipeline_job_analysis_response.schema.json`
- Manifest 内容寻址：
  - Project Manifest 身份：`project_run_id + producer_provenance.manifest_sha256`
  - 同一 Job 的完整 Artifact 清单摘要：`job_artifact_manifest_sha256`（规范化 Job Manifest 的独立 SHA-256）
  - 两个摘要代表不同对象，不能互相填充或比较相等。
  - `manifest_id` 仅为可选兼容字段；没有它不能单独阻断 readiness，也不得把 SHA 伪装成 ID。
- Producer lineage 必须包含 Pipeline repo/branch/commit、Job Record schema version、Project Run/Workflow Run、Project Manifest SHA、原始 Word/DOCX SHA、CalculationPlan ID/SHA 和 approved model Artifact ID/SHA。Manifest 中的每个成员使用完整一致的 Job Reference、Artifact ID、SHA、format、semantic role、size、parent IDs 和 direction。
- 003 按 Artifact ID 对完整清单逐项重新解析/校验；selected IDs 只是本次 operation 消费子集。请求中提供的 path/locator 不是访问授权，禁止目录扫描回填。
- AnalysisRun 区分实际消费的 input IDs 与完整 Manifest provenance；Evidence 保存 request/job/digest 对应的 lineage 和派生引用。解析成功不代表 scientific QC 通过，未评估时必须保持 `not_assessed`。
- 相同 idempotency key + 语义 fingerprint 可复用持久化结果；不同 fingerprint 冲突不得覆盖。不同 request_id 不应改变相同请求的语义 fingerprint。

### 9.2 Pipeline 001 caller 实现候选

- Producer：Computation--pipeline PR #49，分支 `feat/job-record-artifact-manifest-20261130`，HEAD `eeae3ad106eb9a1e104cea22c580ae6499f9f353`。
- Caller：Computation--pipeline [PR #57](https://github.com/Tuzhidingdong/Computation--pipeline/pull/57)，分支 `feat/job-scoped-data-analysis-caller-20261130`，HEAD `c47382d82a8f95b6f9e2aff8ccd9779913fdcd52`，Draft / 未合并。
- Pipeline Issue #53 已确定 `manifest_id` 可选，并要求 Pipeline 保存完整 AnalysisRun / Derived Artifact / QC / Evidence 回执，不得静默退回旧的 unscoped API。
- PR #57 精确 HEAD Hosted CI：run `46347210351`，conclusion `success`（`completed`）；其 Issue #53 交付记录称执行 `unittest discover`、完整 `pytest -q`、`compileall` 与现有项目 E2E regressions。该测试不包含真实 Data_analysis API 的跨仓库 live sample。
- Data_analysis Issue #24 和 Pipeline Issue #53 必须保持同一 contract ID/version 与字段名；任何变更应在两边同步审议。

### 9.3 Pipeline 002 统一依赖 pin

- 唯一固定 chem-scitoolkit commit：`2f5a65d62529ba1477a185dd6d13c9a233fbdf06`。
- 该 commit 统一提供 CP2K Builder、named seven-column `.ener` Reader、legacy tuple Reader 和 diffusion fitter；003 的 `pyproject.toml`、Reader 运行时 PEP 610 source check、Reader Registry 与 API smoke test 均应使用同一个 SHA。
- 不把 PR #1 / PR #5 分支分别安装成两个互相漂移的同名 package；不把 package version 字符串代替 Git commit 来源证据。

### 9.4 Pipeline 003 实现候选

- Data_analysis PR #22 基线：`integration/003-unified-baseline-20261130` @ `613fcf6d0e6fad5d78b158d813c8ffa9a0e8d764`。
- Data_analysis [Issue #24](https://github.com/Tuzhidingdong/Data_analysis/issues/24) 实现候选：[PR #25](https://github.com/Tuzhidingdong/Data_analysis/pull/25)，分支 `feat/pipeline-job-scoped-analysis-api-20261130`，最新 HEAD `2a167cd0a432e1925b657e34d9be0e27ad15d0f3`，Draft / 未合并。
- PR #25 增加 Job-scoped API/Schema、AnalysisRun/Evidence provenance、现有 DFT operation dispatch、`md.rdf/md.msd` dispatch、CP2K trajectory FORMAT fail-closed、统一 chem-scitoolkit pin 与回归用例。它不重写 MD/DFT 算法、不提交 HPC Job、不启动 CP2K。
- PR #25 初始 HEAD `88674b05` 的 CI run `46348557774` 两次 Attempt 均未提供执行 steps/logs。字段对齐后的 exact HEAD `2a167cd0` 触发 pull_request run `46349138619` 和 push run `46349131366`；两者在创建后约 2–3 秒内结束，Job 无 runner ID、无 steps、日志 Blob 不存在，commit combined status 为空。结论是 `infrastructure-not-executed`，不是代码测试失败，也不是 PASS；尚无真实执行过的 exact-HEAD 测试证据。
- Hosted CI 通过前，PR #25 保持 Draft；即使 CI 通过，也不等于有真实注册 Artifact 的 CP2K/MD 样本验收。

### 9.5 交付顺序与仍未完成项

1. PR #25 exact-HEAD Hosted CI 必须由真实 runner 实际执行 focused tests、完整 pytest 和 compileall；当前两个触发 run 均未启动步骤，需先解决 Actions runner / job 分配，再复核代码测试结果。
2. PR #25 与 Pipeline PR #57 分别完成复审；caller 必须按上述 Schema 校验 request/response correlation，并在 WorkflowStore 持久化完整回执。
3. 两边合并到各自约定的集成基线后，冻结三仓库精确 SHA、Schema 版本和安装命令；再做跨仓库 live API 集成。
4. 按 Issue #20 再进入 Windows tester-only 真实 Artifact 验收；此阶段才核验真实 CP2K/MD Artifact → Reader/Operation → AnalysisRun → QC → Derived Artifact → Evidence → WorkflowStore 回传。
5. 本轮线上 PR 没有执行 SSH/SCP/sbatch、没有启动 CP2K 或占用 HPC，也没有声称 Windows/真实科研样本已验收。

**结论：** 字段契约已从设计稿冻结为 v1.0.0，并已分别有 001 caller 与 003 provider 的 Draft 实现候选；跨仓库 live integration 和 Issue #20 的 Windows 真实数据验收仍未完成。
