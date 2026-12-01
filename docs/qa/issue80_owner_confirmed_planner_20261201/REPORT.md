# Issue #80 本地真实输入验收：新 immutable Run + owner-confirmed Planner 字段

**结论：`MODEL_FAMILY_UNRESOLVED` 与 `MODEL_SCIENTIFIC_ROLE_MISSING` 两个原始 Planner gap 已清除。Planner 仍为 `BLOCKED`，当前真实 CORR Owner Intake 输入缺少有限团簇建模/构建参数（composition、shape、element、lattice_constant_angstrom、vacuum_angstrom）。**

执行者：本机 Windows Local Agent，tester-only / real-input acceptance。未改 Pipeline 代码/测试/配置/依赖；未改原 TOML/Manifest/Profile/历史 Run；未运行 CP2K/DFT/HPC/Slurm/Builder；未做 Approval/Freeze/Artifact 注册；未上传原始 TOML/Manifest/Evidence/坐标或绝对用户路径。

## A. 代码与输入核实

| 项 | 实测 |
|---|---|
| PR #148 worktree（脱敏） | `<TEMP>/opencode/cp148_wt` |
| `git rev-parse HEAD` | `cec2b1317d56418fc7fc22c6ce7dd4b295169c67` |
| `git branch` | `HEAD`（detached） |
| `git status --short` | 空 |
| `sys.executable` | `<QA_RUN>/venv312/Scripts/python.exe`（CPython 3.12.4） |
| `pipeline_contracts.project_pipeline.__file__` | `<TEMP>/opencode/cp148_wt/pipeline_contracts/project_pipeline.py` |
| module repo HEAD | `cec2b1317d56418fc7fc22c6ce7dd4b295169c67` |
| import 来自该 worktree | 是 |
| 与 Required exact HEAD 一致 | 是 |

真实输入：`<OWNER_INTAKE_TOML>`，SHA-256 `ccfeb6ccf20df750b4a5b7c5ab735ecf6f8de7623947544eca2e137bdbfbad48`（与 Issue #74/#79 同一实测值一致），size 66650 bytes。仅本地只读使用，未上传。

## B. 新 immutable Project Run

| 项 | 实测 |
|---|---|
| 新 Project Run ID | `project-dbd951668355435c` |
| Run root（脱敏） | `<WORKSPACE>/outputs/da_issue80_20261201/runs/project_runs/project-dbd951668355435c` |
| 创建方式 | `compile_v41_intake` + `ProjectPipeline.start_from_compilation(..., project_id="corr_dft_v4_1", compiler="corr_dft_v4_1_intake")` |
| Run 状态 | `RUNNING` |
| 历史 Run `project-9db8a87d64fc4888` | 未复用、未修改 |

## C. Owner-confirmed 字段（复用，不重问，不从 TOML 推断）

来源：Issue #99 owner comment `https://github.com/Tuzhidingdong/Computation--pipeline/issues/99#issuecomment-7281534207`，comment body SHA-256 `b03a72f232ee3b3b03fc02ff0f30a48e639ed0187b2a79c09e9ee6a4c0bfcc9d`。

Run-scoped user-statement EvidenceRef（schema-validated）：

```json
{
  "evidence_id": "USER-CONFIRM-ISSUE99-7281534207-ISSUE80",
  "source_type": "user_statement",
  "source_uri": "https://github.com/Tuzhidingdong/Computation--pipeline/issues/99#issuecomment-7281534207",
  "source_sha256": "b03a72f232ee3b3b03fc02ff0f30a48e639ed0187b2a79c09e9ee6a4c0bfcc9d",
  "locator": {"kind": "record", "value": "issue-99#issuecomment-7281534207:model_recipe.target_definition.scientific_role+model_type"}
}
```

注入的 `USER_CONFIRMED` model_requirements（仅追加到 planning input overlay，不改原 Manifest）：

| field_path | value（摘要/SHA） |
|---|---|
| `model_recipe.model_type` | `FINITE_CLUSTER`（sha256 `1bbfeec1fe9b3e525a2df5872886b2dfc1da6b817e6b86fd3b67f3ff9fce0c5a`） |
| `model_recipe.target_definition.scientific_role` | owner 原文（sha256 `3c1f0b7e9bc9c70a36395140919e303e6664801029ea58810da802fccc2c77ab`） |

## D. 执行链与结果

| 步骤 | 结果 |
|---|---|
| `compile_v41_intake` | `compilation_status=REVIEW_PENDING`；intake_source.type=`owner_intake`；claims=241, evidence=70 |
| `start_from_compilation` | 新 Run 创建成功，status `RUNNING` |
| `build_structure_inventory` | `INVENTORY_READY`，12 targets，inventory SHA `ca5f6a7ac5215c7c270812408303143d2163e45a3bc7d5dbef4c237ad0177f3c` |
| `select_structure_targets(mode=all)` | `SELECTION_RECORDED`，12 selected，`builder_invoked=false`，`artifact_registered=false` |
| `adapt_manifest_for_scientific_planning` | `manifest-planning-input/v1`，70 evidence refs，canonical SHA `1b4b536b785ffa9246f0ed72b24c061e1129dd5b001ffc9c2cb12f2d33a296eb` |
| `plan_model_recipe_from_context(overlay)` | **BLOCKED** |
| `plan_project_run(..., defer_model_generation=True)` | `planning_status=BLOCKED`, `recipe_status=None` |

## E. Planner 结果（结构化）

- Planner status: `BLOCKED`
- `decision_proposals`: 0
- `decision_records`: 0
- `implementation_gaps`: []
- `candidate_pipeline_result`: `null`
- 原始两个 gap：`MODEL_FAMILY_UNRESOLVED` **已清除**，`MODEL_SCIENTIFIC_ROLE_MISSING` **已清除**。

| # | code | field_path | message | minimum_question | related_evidence_refs |
|---|---|---|---|---|---:|
| 1 | `FINITE_CLUSTER_COMPOSITION_MISSING` | `model_recipe.composition` | `null` | Provide the actual cluster composition explicitly; a whole-system formula is not a substitute for cluster composition. | 71 (owner_intake, user_statement) |
| 2 | `MODEL_CONSTRUCTION_INPUT_MISSING` | `model_recipe.construction_steps.parameters.shape` | `null` | Provide a source-backed shape or select an evidenced alternative construction route. | 71 (owner_intake, user_statement) |
| 3 | `MODEL_CONSTRUCTION_INPUT_MISSING` | `model_recipe.construction_steps.parameters.element` | `null` | Provide a source-backed element or select an evidenced alternative construction route. | 71 (owner_intake, user_statement) |
| 4 | `MODEL_CONSTRUCTION_INPUT_MISSING` | `model_recipe.construction_steps.parameters.lattice_constant_angstrom` | `null` | Provide a source-backed lattice_constant_angstrom or select an evidenced alternative construction route. | 71 (owner_intake, user_statement) |
| 5 | `MODEL_CONSTRUCTION_INPUT_MISSING` | `model_recipe.construction_steps.parameters.vacuum_angstrom` | `null` | Provide a source-backed vacuum_angstrom or select an evidenced alternative construction route. | 71 (owner_intake, user_statement) |

持久化规划产物（新 Run 内，未发布正文）：

| artifact | status | sha256 |
|---|---|---|
| `model_recipe.json` | BLOCKED | object_sha256 `d0e2b590f77d23489f2917c1a02251adf26b4f7bbf3af5d595b5997f22964cc7`；canonical `9bd44feed6e9a5a2bc7849851514f939efaa70250bd30c23920f24b59e6c9b25` |
| `model_recipe_planning_result.json` | BLOCKED | file `06422f0f4c20fe23aa5cda9e2873f5c4124921dc60101cbaf6a9f74608783d05`；canonical `9d0d83a81d400f03a5da56e344aa436b8577d7096fc09cd8bc833afff6e44e2e` |
| `planning_bundle.json` | BLOCKED | object_sha256 `64a25bad0750c69aa4020f2be854c57becb854f77ed0e606a17a4ae7fa7540d2`；canonical `f5ee57a3872e17466f94d1f1668fb1c0fd600024eade319418be26e40f182380` |

## F. 分类与最小下一步

- 分类：`ORIGINAL_TWO_GAPS_CLEARED_PLANNER_BLOCKED_ON_MISSING_MODELING_PARAMS`
- 最小下一步：由 owner 在新 immutable Run 上提供 source-backed / user-confirmed 的 `composition`、`shape`、`element`、`lattice_constant_angstrom`、`vacuum_angstrom`（及 shape-specific 必需参数，如适用），作为 SHA-256 绑定的 Run-scoped evidence/decision；tester 不得从 TOML 推断或伪造这些值。确认后再重跑 Planner。
- 未执行：CP2K/DFT/HPC/Slurm/Builder、Approval/Freeze、Artifact 注册、原始文件修改。