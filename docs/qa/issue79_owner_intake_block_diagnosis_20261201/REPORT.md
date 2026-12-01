# Issue #79 只读诊断：PR #148 后本地仍阻塞的直接原因

**结论：本地实际加载的确实是 PR #148 精确 HEAD；旧 Inventory 错误未复现。当前阻塞点已移到 Planner，原因是真实输入未提供 `model_type` 与 `scientific_role` 的可溯源确认（`MODEL_FAMILY_UNRESOLVED`、`MODEL_SCIENTIFIC_ROLE_MISSING`），不是旧 checkout、不是错误 import、不是 filename/SHA mismatch、不是 Profile mismatch、也不是 legacy source key 直接导致。不能宣称 PR #148 的真实本地验收失败。**

执行者：本机 Windows Local Agent，tester-only / 只读诊断。未改 Pipeline 代码/测试/配置/依赖/本地 checkout；未改原 TOML、Manifest、Profile 或历史 Run；未重跑完整流程、未新建 Run、未调用 Builder/Calculator/xTB/MACE/CP2K/DFT/HPC/Slurm；未做 Approval/Freeze/Artifact 注册。

## A. 实际执行代码核实（最高优先级）

| 项 | 实测 |
|---|---|
| 独立 worktree（脱敏） | `<TEMP>\opencode\cp148_wt` |
| `git rev-parse HEAD` | `cec2b1317d56418fc7fc22c6ce7dd4b295169c67` |
| 当前 branch | `HEAD`（detached） |
| `git status --short` | 空（clean） |
| `sys.executable` | `<QA_RUN>\venv312\Scripts\python.exe`（CPython 3.12.4, Anaconda） |
| `pipeline_contracts.project_pipeline.__file__` | `<TEMP>\opencode\cp148_wt\pipeline_contracts\project_pipeline.py` |
| 模块所在仓库 HEAD | `cec2b1317d56418fc7fc22c6ce7dd4b295169c67` |
| import 是否来自该 worktree | 是 |
| 与 Required exact HEAD 是否一致 | 是 |

PR #148 GitHub HEAD 重读仍为 `cec2b1317d56418fc7fc22c6ce7dd4b295169c67`（base `4737c364…`），分支 `fix/corr-v41-owner-intake-handoff-20261201`。因此 A.5 的停止条件未触发，继续 B/C。

补充：`src125`/`src127` 是无 `.git` 的 tarball 提取目录，属于 Issue #74 旧运行；用户常用 checkout `<WORKSPACE>\Computation--pipeline` 当前 HEAD 为 `70850c97…`（qa 分支），**不是**本次 PR #148 运行所用代码。

## B. 真实错误证据

PR #148 重测的本地结果文件（只读）显示：

- 调用入口：`python da146_acceptance.py`（脚本内 `sys.path.insert(0, WT)` 指向 `cp148_wt`），`ProjectPipeline(STATE=artifacts/issue146_owner_intake_20261201/workflow.sqlite, OUT=.../project_runs)`，Run `project-9db8a87d64fc4888`。
- `build_structure_inventory` → **INVENTORY_READY**，inventory SHA `d1c12fff576a4a6328add5843338f8f765398cbb2186ff713dd972fc789cd295`，12 个 target，`error=null`。
- `select_structure_targets(mode=all)` → **SELECTION_RECORDED**，12 selected，`builder_invoked=false`，`artifact_registered=false`。
- `prepare_manifest_model_planning` → **BLOCKED**；Planner status `BLOCKED`，recipe 为 `None`，`decision_proposals=0`，`decision_records=0`，`implementation_gaps=[]`。
- 完整 structured blocker（脱敏字段名/值）：
  - `evidence_gaps[0].code=MODEL_FAMILY_UNRESOLVED`，`field_path=model_recipe.model_type`
  - `evidence_gaps[1].code=MODEL_SCIENTIFIC_ROLE_MISSING`，`field_path=model_recipe.target_definition.scientific_role`
  - `planning_input_sha256=aa6dd9221edbc11fa8a68854e8db5385acafcbf63712b4c286c6e3a3e482cdfa`
  - `planner_result_sha256=d524a448815d94c5ed18d17292fbfac722a85eb44d6477009ad762ffbddac5a6`
  - `workflow_created=false`
- **本次没有 Python exception / traceback**：`exception=null`；阻塞是 Planner 返回的结构化 evidence gaps，不是异常。
- 错误分类：**保留文件名/旧 Inventory 错误不是本次错误**。旧错误 `ValueError: Task 1 planning input does not preserve exact Project/Run/Manifest/DOCX identity` 只出现在 Issue #74 的旧运行日志 `stage_b.txt:14`，调用栈为 `run_stage_b.py:54 → src127/pipeline_contracts/project_pipeline.py:950`。PR #148 代码中的对应校验在 `cp148_wt/pipeline_contracts/project_pipeline.py:1027`，消息已改为 `...Manifest/source identity`，本次**未触发**。

## C. 旧 Run 来源记录只读核对

Run `project-9db8a87d64fc4888`（原始目录与 PR #148 副本内容一致）：

| 项 | 实测 |
|---|---|
| Project ID | `corr_dft_v4_1` |
| Project Run ID | `project-9db8a87d64fc4888` |
| Manifest 文件 SHA-256 | `4e1508fae58885ebb0217a415073f4843581a45dca697eeed9291f218f5e10a9` |
| WorkflowStore `manifest_json` canonical SHA | `877da585b063f9bd61c0dd2802c270db60e97abf720439fa1f1b39bbd692ed5f`，与 Run 内 Manifest 文件的 canonical SHA **相等** |
| `intake_source.source_type` | `owner_intake` |
| `intake_source.file_name`（basename） | `corr_dft_v4_2_intake_filled.toml` |
| 保留输入文件 basename | 完全一致 |
| TOML 实际 SHA / `intake_source.sha256` / `source_document.sha256` / ingest `source_sha256` | 四者全部等于 `ccfeb6ccf20df750b4a5b7c5ab735ecf6f8de7623947544eca2e137bdbfbad48` |
| `DOCX_INGEST.outputs` 字段名 | `source_docx`、`source_sha256`、`source_size_bytes`（`source_docx` 是历史键名，实际指向 TOML；无 `frozen_docx_sha256`） |
| `frozen_docx_sha256` | Manifest 与 stage outputs 中均为 `null` |
| Project Profile 来源 | Manifest `profile_overlay.profile_source=projects/corr_dft_v4_1/project_profile.json`，`profile_version=1.0.0`，`source_kind=profile` |
| Profile 一致性 | overlay `values` canonical SHA `87df8bd348eb905a9ea6d042f6afca9135382a1cef437d20aadfbbab40be20d5`；PR #148 worktree 内 profile 文件 SHA `6be3875aeaf7b4c9a3440567974c8414330a11b2637f49cd21a22dc3ee5d728b`、canonical SHA 相同、`values_equal_overlay=true` |

PR #148 的 Task 1 identity 复核文件另记：`schema_version=manifest-planning-input/v1`、`project_id_match=true`、`project_run_id_match=true`、`manifest_sha_match=true`、`source_type=owner_intake`、`source_document_sha_matches_toml=true`、`frozen_docx_sha_is_null=true`、`owner_evidence_ref_count=70`、`total_evidence_ref_count=70`、`all_owner_refs_have_locator=true`、`profile_not_relabelled_as_owner_claim=true`。

因此 C 中列出的常见候选根因（filename mismatch、SHA mismatch、Manifest identity mismatch、Profile mismatch、legacy source key）均**不成立**。

## D. 未重跑声明

按任务 D，未重跑完整流程、未重建 Manifest、未新建 Project Run、未执行 Selection/Planner、未写入原 Run；所有 sqlite 连接使用 `mode=ro`，所有读取只读。若继续推进必须写入新 Run 或调用会修改 Run 的方法，本任务到此停止。

## 根因结论

直接原因：**PR #148 已成功把 `owner_intake` provenance 贯通到 Inventory/Selection；真正剩余的阻塞在 Planner，因为真实 TOML 没有提供 `model_recipe.model_type` 与 `model_recipe.target_definition.scientific_role` 的可溯源确认**。这与 Issue #99 中 owner 后续确认这两项的情形同类；在本 Run 中它们仍是未知，故 Planner 正确返回 `BLOCKED`，不生成 ModelRecipe、不建立 workflow。

排除项：旧 checkout（实际 HEAD 精确匹配）、错误 Python import（模块来自该 worktree）、legacy source key（新代码已按 owner_intake 分支处理）、filename/SHA/Profile/Manifest identity 不一致（全部实测一致）。

## 下一步最小动作（不自行执行）

1. 由 owner 在**新的 immutable Project Run** 上提供 SHA-256 绑定的 user-statement EvidenceRef，并加入两条 `USER_CONFIRMED` planning 记录：`model_type`（例如 `FINITE_CLUSTER`）与 `scientific_role` 原文；沿用 Issue #99 已验证的 `plan_model_recipe_from_context` + `plan_project_run` 路径。
2. 若团队希望复用同一个 Run，需由线上先发布支持“已有 Run 上追加 user-statement overlay 并重跑 Planner”的公开接口再授权；本地 tester 不得自行改历史 Run。
3. 本任务不做代码修复，不伪造两个字段，不宣称 PR #148 本地验收失败。
