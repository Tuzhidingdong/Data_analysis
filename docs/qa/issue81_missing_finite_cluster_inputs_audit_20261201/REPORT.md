# Issue #81 来源证据审计：缺失 finite-cluster model inputs

**审计性质：本地只读来源证据审计。未修改任何文件；未创建新 Run；未运行 Planner/Builder/计算；未生成结构；未做 Approval/Freeze/Artifact 注册；未猜测科学值。**

## 审查范围（项目相关来源）

| 来源 | 类型 | 大小(bytes) | SHA-256 |
|---|---:|---:|---|
| `corr_dft_v4_2_intake_filled.toml` | toml | 66650 | `ccfeb6ccf20df750b4a5b7c5ab735ecf6f8de7623947544eca2e137bdbfbad48` |
| `project_profile.json` | json | 4552 | `6be3875aeaf7b4c9a3440567974c8414330a11b2637f49cd21a22dc3ee5d728b` |
| `CORR_DFT_Computational_Plan_v4.1_Frozen.docx` | docx | 330696 | `eaa40442835c533833d5328745b07517237ed1df08b7f78fb2fd137b7cff3ef6` |
| `CORR_DFT_Computational_Plan_v4.1_WP1Count_Rev.docx` | docx | 330915 | `d24ab56cbc8a411102b431858cbf47a8742b1fdf8727e8b0dc2cbc95b1c1f7ee` |
| `CORR_DFT_Computational_Plan_v4.1_Frozen_Rev1.docx` | docx | 331499 | `39b9573f7c4a0e7acb5310546b8422fdad2059cbe14b1b8174ce46c1c0386315` |

说明：DOCX 三份均为项目相关 CORR v4.1 计划文档；核心模型描述（Cu13 二十面体簇、同一簇用于 SnCu-20）一致。Issue #80 新 Run 使用 owner intake TOML；TOML construction 字段均为注释模板，未填实际值。

## 逐项核查表（Cu-20 / SnCu-20）

| 字段 | Cu-20 | SnCu-20 | 说明 |
|---|---|---|---|
| `model_recipe.composition` | PRESENT | UNIQUELY_DERIVABLE | Cu-20 有明确 Cu13 formula/atom_count；SnCu-20 由 DOCX “相同 Cu13 团簇”唯一可解析，但 TOML/profile 未单独填写其 cluster formula。 |
| `model_recipe.construction_steps.parameters.shape` | PRESENT | UNIQUELY_DERIVABLE | DOCX 明确“二十面体 Cu13 团簇”；SnCu-20 为“相同/同一二十面体 Cu13 团簇”。需映射到 schema 允许的 shape token。 |
| `model_recipe.construction_steps.parameters.element` | PRESENT | UNIQUELY_DERIVABLE | 簇为 Cu13，构造元素为 Cu；SnCu-20 支持体含 Sn，但簇仍为同一 Cu13。 |
| `model_recipe.construction_steps.parameters.lattice_constant_angstrom` | MISSING | MISSING | 未找到任何明确晶格常数值；30/34 Å 为盒子尺寸，不是晶格常数。 |
| `model_recipe.construction_steps.parameters.vacuum_angstrom` | MISSING | MISSING | 未找到明确 vacuum_angstrom；30/34 Å 为非周期盒子尺寸，不可当真空层。 |
| `shape_specific_parameters` | INDIRECT_ONLY | INDIRECT_ONLY | 形状已指向 icosahedron，但壳层数等 shape_parameters 未在来源中显式给出；不能用常识换算判为唯一解析。 |

## 关键证据摘录（locator + excerpt SHA-256）

### Composition / Shape / Element

| 来源 | locator | 支持结论 | excerpt SHA-256 |
|---|---|---|---|
| `corr_dft_v4_2_intake_filled.toml` | systems.Cu-20.cluster.formula line 281; manifest EvidenceRef intake-field-3848c59e4486b4e3599d | Cu-20 cluster formula = Cu13 (PRESENT) | `a61b829c1455ba220fc817e24a051a4bf2bf8154f4a4b49f5aa8cce2a166773a` |
| `corr_dft_v4_2_intake_filled.toml` | systems.Cu-20.cluster.atom_count line 261; manifest EvidenceRef intake-field-8fe8eb58a13847b42ce8 | Cu-20 cluster atom_count = 13 (PRESENT) | `cf9fb5a04d36f35d5e434643840efa490901ce4fd46f07965d8e272b3a10c8f5` |
| `CORR_DFT_Computational_Plan_v4.1_Frozen.docx` | Paragraph 17 (Normal); Table 4 Row 1 Cu-20/SnCu-20 | “同一二十面体 Cu13 团簇”；Cu-20 “二十面体 Cu13”；SnCu-20 “相同 Cu13 团簇” | `7dea6d3fcf7a73e73e6c199ac15cc9a18cacc5d6c215ba7049b126050c42eaac` |
| `CORR_DFT_Computational_Plan_v4.1_WP1Count_Rev.docx` | Paragraph 17; Table 4 Row 1 | same model statement | `5a811266fb3ac4ed9eed8f39375afadbe454f299e813a8a58a34bfa2aeaf56d9` |
| `CORR_DFT_Computational_Plan_v4.1_Frozen_Rev1.docx` | Paragraph 17; Table 4 Row 1 | same model statement | `5a811266fb3ac4ed9eed8f39375afadbe454f299e813a8a58a34bfa2aeaf56d9` |
| `project_profile.json` | systems.Cu-20.cluster.formula/atom_count | Cu13, 13 | `f3faf5dddf821157090126f9f1a50a100339aa57fd4121b55cdca12f7f9f1087` |
| `corr_dft_v4_2_intake_filled.toml` | systems.Cu-20.construction.element/shape/lattice_constant_angstrom/vacuum_angstrom/shape_parameters/model_type lines 318-329 commented templates | Cu-20 construction params not filled (MISSING) | `fe835f14395375eba38bc002a5fd25604369985b51389a252d2ced8480d5d3dd` |
| `corr_dft_v4_2_intake_filled.toml` | systems.SnCu-20.construction.element/lattice_constant_angstrom/model_type/shape/shape_parameters/vacuum_angstrom lines 414-425 commented templates | SnCu-20 construction params not filled (MISSING) | `fe835f14395375eba38bc002a5fd25604369985b51389a252d2ced8480d5d3dd` |

### Lattice constant / Vacuum

- 未在审查来源中找到 `lattice_constant_angstrom` 的明确数值/单位/相/条件。DOCX/PROFILE 中的 30.0/34.0 Å 是非周期盒子尺寸（PERIODIC NONE + MT），不是晶格常数，也不是 vacuum_angstrom。
- TOML construction.lattice_constant_angstrom 与 construction.vacuum_angstrom 在 Cu-20/SnCu-20 均为注释模板，`missing=stage_blocker`。

## 冲突/歧义检查

- 未发现 Cu13 团簇组成/二十面体形状的来源冲突；三份 DOCX 与 TOML/profile 在 Cu-20 簇组成上一致。
- SnCu-20 的簇组成在 DOCX 中明确为“相同 Cu13 团簇”，但 TOML/profile 未单独填写 SnCu-20 cluster formula/atom_count；这不是数值冲突，而是字段缺省/需确认的映射问题。
- 未发现 lattice constant 或 vacuum 的冲突值；状态为缺失。

## Owner 必须决定/确认的最小问题

1. Confirm SnCu-20 finite-cluster composition is Cu13 (same as Cu-20) as explicitly stated in DOCX, and record as project-approved input.
2. Confirm shape is icosahedral for both Cu13 clusters and provide schema-allowed shape token.
3. Confirm construction element is Cu for both finite clusters (including SnCu-20, where Sn is in support, not the Cu13 cluster).
4. Provide lattice_constant_angstrom for the Cu finite cluster construction if required by the selected builder path; no value found in project sources.
5. Provide vacuum_angstrom for the finite cluster construction if required; 30/34 Å are cell sizes, not vacuum.
6. If shape is icosahedral, provide shape-specific parameters (e.g. shell count) as explicit source-backed/owner-confirmed values; not stated in sources.

## 禁止事项遵守声明

- no file edits
- no TOML/Manifest/Profile/Run modification
- no new Run
- no Planner run
- no Builder/geometry/calculation
- no Approval/Freeze/Artifact registration
- no guessing of scientific values

