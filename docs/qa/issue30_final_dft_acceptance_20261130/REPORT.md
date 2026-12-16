# Issue #30 Windows 真实目录最终验收：DFT P0/P1/P2 集成回归

**结论：整体 BLOCKED（P1 PASS、P2 PASS_WITH_WARNINGS、P0 BLOCKED）。不得宣布三项功能全部通过。**

- 唯一测试对象：Integration PR #49（Draft），分支 `integration/dft-visualization-p0-p1-p2-20261130`，**精确 HEAD `5964f68f1b365b55467366646556ea6525b0f60b`**。
- 目标真实目录：`<SOURCE_ROOT>/slab_111_UO2_energy_slab`（29 个文件；全程只读）。
- 本轮仅 tester-only：未修改生产代码/算法/集成分支；未运行 CP2K / HPC / SSH / Slurm；未提交任何原始 TIFF/XLSX/PDOS/Cube/OUT 文件。
- 源目录前后 custody：29/29 文件 SHA-256、大小、mtime_ns 均未变化（PASS）。

## 1. 环境与版本来源

| 项目 | 实测值 |
|---|---|
| OS | Windows 10 10.0.19044-SP0 |
| Python | 3.12.4 (Anaconda, MSC v.1929 64-bit) |
| 执行树 | 上述精确 HEAD 的 GitHub API tarball；158/158 blob 的 git SHA-1 与 commit tree 逐一相符 |
| tarball 路径差异 | `.agents/skills/.../SKILL.md` 被打包为 `skills/.../SKILL.md`，内容 blob SHA `d3e5cac5…0c6d` 完全一致，非内容差异 |
| numpy / scipy / matplotlib | 2.5.5 / 1.18.1 / 3.11.2 |
| ase / Pillow / openpyxl / pandas | 3.30.0 / 13.0.0 / 3.1.5 / 3.1.1 |
| pytest / jsonschema / ruff | 9.2.0 / 4.26.0 / 0.17.6 |
| cp2k-output-tools / cp2k-input-tools | NOT_INSTALLED（`regex` wheel 构建需 Microsoft Visual C++ 14.0） |
| DA 项目根 | 新建隔离 `<QA_PROJECT>`；仅复制 Issue #26 的 29 条外部引用 Artifact 记录（只读指向源目录），并附加由本树 `detect_format(Path)` 确定性推导的 `format_id`/`format` 元数据；未复制任何源数据字节 |

`git clone` / `git fetch` 因 HTTPS 网络 `Empty reply from server` / `Failed to connect to github.com:443` 失败，故改用已认证的 GitHub API tarball + tree blob 校验，不降低 SHA 精确性。

## 2. 可复现命令与退出码

| 命令（`<PY>` 为上述 venv Python，`<QA>` 为本验收目录） | 退出码 |
|---|---|
| `curl -H "Authorization: Bearer …" /issues/30` | HTTP 200 |
| `curl … /tarball/5964f68…` + `/git/trees/5964f68…?recursive=1` | HTTP 200；174 entries / 158 blobs / truncated=false |
| `<PY> <QA>/acceptance/setup_project.py` | 0 |
| `<PY> <QA>/acceptance/phase1.py` | 0 |
| `<PY> <QA>/acceptance/phase2.py` | 0 |
| `<PY> <QA>/acceptance/verify_outputs.py` | 0 |
| `<PY> <QA>/acceptance/finalize_checks.py` | 0 |
| `<PY> <QA>/acceptance/cli_probe.py operations` | 0 |
| `<PY> <QA>/acceptance/cli_probe.py readers` | 0 |
| `<PY> <QA>/acceptance/cli_probe.py capabilities` | 0 |
| `<PY> -m pytest -q tests/test_cp2k_pdos.py … tests/test_dft_evidence.py` | 1（15 failed / 91 passed，补充证据，非验收依据） |

`cli_probe.py` 把精确执行树的 `src` 置于 `sys.path[0]` 后调用 `data_analysis.dft_cli.main()`，避免 venv 中旧安装包抢先导入。

## 3. 第一阶段：首轮缺口闭环

### 3.1 `AttributeError: 'str' object has no attribute 'open'` 的解释与实测

根因在**首轮 tester 脚本本身**，不是产品代码：Issue #26 `phase_b.py:94` 写的是 `detect_format(str(resolve_artifact_path(...)))`，而本树 `inventory.detect_format(path: Path, …)` 内部对 `Path` 调用 `.open()`。本轮实测：

- `detect_format(str(path))` → `AttributeError: 'str' object has no attribute 'open'`（首轮错误原样复现）。
- `detect_format(Path(path))` → `cp2k_pdos`（纠正后成功）。
- `open_artifact(root, aid)` 是 `@contextmanager`；直接对其返回值调用 `.open()` → `AttributeError: '_GeneratorContextManager' object has no attribute 'open'`。
- 正确用法 `with open_artifact(root, aid) as fh: fh.read(...)` → `readable=true`，头 48 字节为 `# Projected DOS for atomic kind CU …`。

**必须分开记录的三层结果（29 个真实 Artifact ID 全部实测）**：

| 层级 | 结果 |
|---|---|
| resolver / hash：`load_artifact_record` + `resolve_artifact_path` + 全文件 SHA-256 复算 | 29/29 PASS |
| API open/read：`open_artifact(project_root, artifact_id)` 上下文内读全量并复算 SHA-256 | 29/29 PASS |
| Reader parse：`read_dft_file` 的原生 `status` | PASS 1、PARTIAL 0、PARSE_FAILED 10、UNSUPPORTED_FORMAT 11、TOOL_UNAVAILABLE 7 |

resolver/hash 验证**不等于** API open 成功，更不等于 Reader parse 成功；本轮三层独立记录，未互相冒充。

### 3.2 状态统计不一致的修正

首轮把「`read_dft_file` 未抛异常」硬编码为 `reader_status="PASS"`，导致 17 条 `reader_status=PASS` 但 `reader_summary.status` 为 `reader_unavailable`/`unsupported_format`。本轮统计直接取自 reader 的原生 `status`，得到上表分布；未把所有记录美化为 PASS。

### 3.3 已有 TIFF/XLSX 的真实只读打开

| 文件 | 实测 |
|---|---|
| `pdos_1.tiff` / `pdos_2.tiff` / `pdos_3.tiff` | Pillow 13.0.0 打开并 `load()` 成功；2187×2622；缩略图目视确认为 PDOS 图（Total/s/p/d/f 曲线 + 费米虚线） |
| `pdos_1.xlsx` / `pdos_2.xlsx` / `pdos_3.xlsx` | openpyxl `read_only=True, data_only=True` 成功；Sheet1，2001 行 × 13 列；表头 `Energy, Tdos1, Tdos2, S1, S2, P1, P2, D1, D2, F1, F2, Efermi`；首 400 行数值 5187 个，范围 -16.0 … ~5e-21 |

DA 未注册通用 `tiff_image` / `excel_workbook` Reader，故在 DA Reader API 层状态为 TOOL_UNAVAILABLE；但用现成 Pillow/openpyxl **实际文件可读且有有效 DOS 数据**，不能因 DA 未注册 Reader 就判定文件不可读。已输出脱敏元数据与 5 张缩略图（见 `thumbnails/`，不含原始数据）。

### 3.4 十个 `.pdos` 与 `slurm-11561824.out`

- 10 个 `.pdos` 每个 356 行：2 行头 + 354 行数据、7 列（MO 索引、本征值、占据、s/p/d/f）；头为 `# Projected DOS for atomic kind CU ... E(Fermi) = -0.050049 a.u.` 或 `# Projected DOS for list N of 1 atoms ...`；本征值范围 -0.369641 … 0.32332 a.u.，占据 0…1。
- **关键**：列头写作 `MO Eigenvalue [a.u.] Occupation`，而本树 `cp2k_pdos.py:271-274` 只识别 `MO Energy[...] Occupation` 或 `Energy[...]`，因此全部 10 个文件在 Reader 层失败（见 P0）。
- `slurm-11561824.out`：543 行；第 183 行 `*** SCF run converged in 25 steps ***`；第 157–181 行是 25 条带标签 SCF 表行；第 291 行 `ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -2309.780261651846558`；第 542 行 `PROGRAM STOPPED`（路径已脱敏）。存在真实 SCF/能量数据，可以绘图。

### 3.5 ASE 版本与 Cube 组成（分离记录）

- ASE 实测 **3.30.0**。
- `aimd-ELECTRON_DENSITY-1_0.cube`：native reader 解析 shape `[63,63,135]`、origin `[0,0,0]` Å、voxel vectors `[[0.16310406,0,0],[-0.08155203,0.14125221,0],[0,0,0.16416294]]` Å、parsed composition `Cu:48`；Cube 语法未声明标量场角色/单位 → `role/name/unit=unknown`，warning 明确保留。
- Handoff 外部元数据 `sample_id_raw="UO2 slab 111"`、`test_type_raw="CP2K slab calculation (external)"` 单独记录。**不认定 `Cu:48` 就是 UO2**：parsed composition 是 Reader 观察，样品标签是外部元数据，二者不一致不是自动改判依据。
- `aimd-v_hartree-1_0.cube` 含 NUL 字节，`dft.cube.read` 返回 `corrupt_input`（见 P2），未静默修复源文件。

## 4. 第二阶段：P0/P1/P2 真实端到端

### P0 — PDOS：**BLOCKED**

两次真实尝试（ALPHA_k1 + BETA_k1；ALPHA_list1）均为：

- Artifact ID → resolver 与 `open_artifact` 均 PASS；
- Reader parse：`Cp2kPdosParseError: PDOS header exceeds the configured 256-line limit`；
- plot operation：`ValueError: CP2K PDOS parse failed for Artifact <ID>: Cp2kPdosParseError: PDOS header exceeds the configured 256-line limit`，失败阶段为 `_run_cp2k_pdos_plot_impl` 的 Reader 步骤（`dft_pdos_plot.py:503`），**未产生任何派生 PDOS 图**。
- 根因：真实文件列头 `MO Eigenvalue [a.u.] Occupation` 不被 `cp2k_pdos.py` 的列头正则识别，parser 一直把 356 行当作头扫描直至 256 行上限；可选 `cp2k-output-tools` reader 不可用。
- 测试中显式传入 `calculation_family="ground_state_dft"`（tester 依据 PDOS 头中 `E(Fermi)` 的显式断言，非已验证的输入 Artifact 关联），但解析在 family 判定之前即失败；未使用任何 mock/伪造数据。

### P1 — CP2K OUT/SCF：**PASS**

- Artifact `ART-MNG-4A44F491CE9543F97345`（SHA `f8103855…3f110`）→ `stdlib-cp2k-out` 解析 PASS。
- 1 个 segment `run-001-scf-001`、**25 条 SCF 迭代**（源行 157–181）、1 条 `Total FORCE_EVAL` 能量（源行 291，单位 hartree）；SCF 表单位 a.u.，convergence state `converged`；无 restart/多 segment。能量 change 列直接取源文件打印值（如 `-2.31E+03`），非推算或编造。
- `dft.scf.convergence.plot` → `status=completed`；派生 `scf_records.json`（`ART-5B7948508C954F7D`，SHA `c887f82b…032`）与 `scf_convergence_a_u.png`（`ART-4FC629C12A9A4391`，SHA `91404307…680`）；缩略图目视确认两栏：总能量曲线与 change 列曲线，图例为 `run-001-scf-001`。
- 逐条源行号、单位、收敛状态、limitations 均在 `evidence.json` / `phase2_result.json` 中保留。

### P2 — Cube volume/slice：**PASS_WITH_WARNINGS**

- 好文件 `aimd-ELECTRON_DENSITY-1_0.cube`（`ART-MNG-A2A788BE0EBE9A93AB91`）→ `dft.cube.read` `status=parsed`：shape `[63,63,135]`，origin/vectors 如上，voxel_count 535,185，field role/name/unit 均 `unknown`（`identity_basis=unknown`），warning 明示 Cube 语法无法区分电子密度/静电势等。
- NPY volume `ART-CE5E28A04D0047B7` 与 metadata `ART-465BAB7B644B470B` 注册成功；数组实测 dtype float32、有限值 535185/535185、min/max/mean 见 `verify_outputs.json`。
- `dft.cube.slice.plot`（z, index 67, coordinate 10.998917 Å）→ `status=completed`：PNG `ART-7A4F133DFE74472B`（SHA `8e3a775c…d57`）、TIFF `ART-A0E2D51370E143E7`（SHA `048af3aa…ea38`）、SVG `ART-FFECFB768FC5464C`、slice metadata `ART-98C2C4B3DC484E2E`、preflight `ART-BC248596344A4E75`。缩略图目视确认为标量场热力图（色标 1e-8 量级），**不是原子计数图**；图中明示 `Field role: unknown` 与 `Unknown field value`。
- 损坏文件 `aimd-v_hartree-1_0.cube`（`ART-MNG-13B323A1A6A6A9ADB07E`）→ `status=corrupt_input`，`failure_stage` 为 NUL 扫描，错误 `Cube source contains NUL bytes; ASE parsing was not attempted and source bytes were not modified`；未静默修复。
- 科学元数据缺口：字段角色/单位未知，图可生成但不能标成电子密度定量图；此项按 PASS_WITH_WARNINGS 而非无条件 PASS。

## 5. 派生 Artifact / 事件 / 界面链路

- 共 **9 个 generated Artifact** 注册在隔离项目 registry，全部有 `parent_artifact_ids`、`provenance.operation_id`、SHA-256、parse_status/limitations；`dft.analysis_run.persist` 记录与 append-only events 已写入（详见 `analysis_runs/`、`registry/events/events.jsonl` 的脱敏摘要）。
- **UI/结果界面**：精确树中不存在 `ui/viewer/dashboard/html/templates/web/frontend` 类文件（扫描结果为空）。因此只能验证 artifact registration / provenance 链路（registry 记录 + events + analysis runs），**无法给出界面可见性 PASS**。结论：`UI_NOT_PRESENT_IN_EXACT_TREE`，请集成负责人确认呈现层由哪个外部组件承担。

## 6. 补充：单元测试（不作为验收结论）

在相同 venv（pytest 9.2.0）对 8 个 DFT 测试文件执行：**15 failed / 91 passed**，退出码 1。失败包含：可选 `cp2k-output-tools` 未安装；`pytest.approx` 不支持嵌套序列（pytest 9 行为）；`contract_version=1.1.0` 与 schema `const 1.0.0` 不符；SCF 数值容差 `-0.0517` vs `-0.0517469533`；损坏 Cube 的 `source_unavailable` vs `corrupt_input`；`delimited_text` vs `finite_displacement_force_table` 等。这些失败**未用于**抵消或替代上面的真实数据结论，需由在线开发 agent 分类修复。

## 7. 交给在线 agent 的最小阻塞清单

1. **P0 硬阻塞**：扩展 `cp2k_pdos.py` 列头识别以支持真实 CP2K `MO Eigenvalue [a.u.] Occupation` 布局（或提供可用的官方 reader）；当前真实 10/10 `.pdos` 均 PARSE_FAILED，无法完成任何 PDOS 图。
2. **P2 元数据阻塞**：Cube 标量场角色/单位无法由语法确定，需在调用侧提供可审计的显式元数据；当前只能 PASS_WITH_WARNINGS。
3. **UI 链路**：精确树无呈现层；需说明生成图在何处可见或由哪个外部组件注册展示。
4. **单元测试 15 项失败**：按环境依赖 / pytest 版本 / schema 版本 / 真实数值缺陷分类处理。

## 8. 边界声明

- 未上传任何原始 TIFF/XLSX/PDOS/Cube/OUT 文件；仅发布脱敏元数据、SHA-256、摘要数值、日志与缩略图。
- 未修改源文件、未写回集成候选、未修改生产算法/测试/配置；所有脚本仅在独立验收目录。
- 未运行 CP2K / HPC / SSH / SCP / Slurm / 作业提交。
- Issue #30 应保持开放，直到 P0 阻塞与整体结论由在线负责人复核。
