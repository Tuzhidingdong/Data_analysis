# Data_analysis Issue #26 — 外部 CP2K slab 真实数据只读读取与可视化验收

测试时间：2026-11-30（Windows 10 build 19044）。tester only：未开发算法、未改 Reader/生产代码、未改原始目录或任何文件；未把 Pipeline JobRecord/Manifest 缺失当作拒绝读取的理由；未运行 CP2K/HPC/SSH/Slurm；未上传原始计算数据。

## 0. 结论摘要

- 外部目录 29 个文件全部只读盘点、SHA-256 记录；通过 Data_manager Handoff v1.0.0 **只读外部引用**方式全部登记为 Artifact（29/29，未复制源文件）。
- 逐个 Artifact 走了“ID → registry → resolver → open → 字节/SHA 校验 → Reader”链路；**29/29 custody PASS**，Windows 路径解析修复生效。
- Reader 结果：`PASS 1`（`aimd-ELECTRON_DENSITY-1_0.cube`，ASE gaussian_cube）、`FAIL 1`（`aimd-v_hartree-1_0.cube` 解析失败）、`UNSUPPORTED_FORMAT 10`、`TOOL_UNAVAILABLE 17`。
- 仓库确有绘图实现；本次用现有 `figure_style/figure_plotting/figure_preflight/figure_manifest` 从真实读出的 cube 原子组成生成了 TIFF+SVG，preflight 20/20 PASS，并生成缩略 PNG 供 GitHub 查看。没有 DFT 专用图表 operation，这是具体缺口。

## 1. 固定版本与环境

- 仓库：`Tuzhidingdong/Data_analysis`，PR #25 exact HEAD `7db1b0ab9ecc3270603f5456c7f554475ec98f1a`（`git ls-remote refs/pull/25/head` 核对，clean）。
- 数据目录：`<WORKSPACE>\hyy\read_test\slab_111_UO2_energy_slab`（报告中仅保留相对名）。
- 独立 venv：Python 3.12.4；pip 26.3；Data_analysis 0.3.0；chem-scitoolkit 0.1.0（本地可编辑安装，PEP 610 commit `2f5a65d62529ba1477a185dd6d13c9a233fbdf06`，即 PR #25 `md` extra pin）；ASE 3.30.0；NumPy 2.5.5；SciPy 1.18.1；matplotlib 3.11.2；jsonschema 4.26.0；pytest 9.2.0；MDAnalysis **NOT_INSTALLED**；cp2k-output-tools **NOT_INSTALLED**；`pip check` → `No broken requirements found.`
- `pip install -e ".[md,dev,eis]"` 首次失败：VCS 克隆 chem-scitoolkit 超时（GitHub HTTPS `Connection timed out after 300039 ms`）。改用本地 clone 到 pinned commit 后 `pip install -e <local CST>` 成功；未伪造 direct_url.json。
- `pip install cp2k-output-tools==0.5.0` 失败：构建依赖 `regex` 需要 Microsoft Visual C++ 14.0（`error: Microsoft Visual C++ 14.0 or greater is required`）。因此 `.pdos` / `cp2k_output` reader 均不可用，不能笼统写“依赖冲突”。

## 2. 阶段 A：外部目录盘点

29 个文件，无符号链接（未跟随）。按内容/来源分类：

| 类别 | 文件（相对路径） |
|---|---|
| 计算输入 | `aimd.inp`, `dft.inp`, `motion.inp` |
|  scheduler/辅助脚本 | `batch.sh`, `sub.sh` |
| 调度日志（含 CP2K 输出） | `slurm-11561824.out` |
| 重启/二进制字段 | `aimd-RESTART.wfn`, `aimd-RESTART.wfn.bak-1`, `aimd-S_SPIN_1-1_0.csr` |
| cube/密度与势 | `aimd-ELECTRON_DENSITY-1_0.cube`, `aimd-v_hartree-1_0.cube` |
| 结构 | `aimd.cif`, `aimd.pdb` |
| PDOS 数据 | `aimd_pdos-ALPHA_k1-1.pdos`, `aimd_pdos-ALPHA_list1-1.pdos` … `aimd_pdos-BETA_list4-1.pdos`（10 个） |
| 外部图像/表格 | `pdos_1.tiff`, `pdos_2.tiff`, `pdos_3.tiff`, `pdos_1.xlsx`, `pdos_2.xlsx`, `pdos_3.xlsx` |

同一计算任务的证据：文件名均以 `aimd*` 为前缀，cube/wfn/pdos 与 `aimd.inp` 的 project 名一致（由 `aimd.inp` 文本可见）；`slurm-11561824.out` 是同目录唯一调度日志。但目录中没有 JobRecord/Manifest，**不据此断言完整 Job 关系**；仅标记为“可能同一任务，依据文件名前缀与工程名一致”。

完整相对路径、大小、SHA-256、检测格式见 `evidence.json` 与 `file_manifest.json`。

## 3. 阶段 B：真实外部文件读取

### 托管与路径修复

使用 `data_analysis.managed_handoff.import_managed_handoff(project_root, handoff_path, storage_root)` 导入 Data_manager Handoff v1.0.0 只读外部引用：29 imported / 0 skipped / 0 failed，`source_files_copied=false`。`artifact_store.py` 导入 `PureWindowsPath`（line 1），`_safe_relative_path` 拒绝绝对/盘符路径；`managed_handoff._resolve_managed_file` 同样用 `PureWindowsPath` 校验。对真实 Windows 目录下 29 个外部引用，`resolve_artifact_path` 与 `open_artifact` 全部成功，说明 Windows 路径解析修复在本目录生效。

### 逐文件状态

| 文件 | 状态 | 说明 |
|---|---|---|
| `aimd-ELECTRON_DENSITY-1_0.cube` | **PASS** | `gaussian_cube` / `ase`，grid `[63,63,135]`，48 atoms，field_role=None，warning 说明 caller-supplied metadata |
| `aimd-v_hartree-1_0.cube` | **FAIL** | `gaussian_cube` / `ase`；`ValueError: could not convert string to float: '0.1\x00...'`，二进制/格式解析失败 |
| `aimd.inp`, `dft.inp`, `motion.inp` | `UNSUPPORTED_FORMAT` / `TOOL_UNAVAILABLE` | 检测 `cp2k_input`/`unknown`；`cp2k-input-tools` 未安装 → `reader_unavailable`（两个 `.inp` 检测为 unknown 的无 reader） |
| `slurm-11561824.out` | `UNSUPPORTED_FORMAT` | 检测 `cp2k_output`，reader `ase` 已注册但无该格式适配器；`cp2k-output-tools`/`cp2k-parser` 不可用 |
| 10 × `.pdos` | `TOOL_UNAVAILABLE` | 检测 `cp2k_pdos`，无可用 reader（cp2k-output-tools 安装失败） |
| 2 × `.wfn` + `.csr` | `UNSUPPORTED_FORMAT` | 内容签名未识别为支持格式 |
| `aimd.cif` | `UNSUPPORTED_FORMAT` | 检测 `cif`，ASE reader 已注册但无 cif 适配器 |
| `aimd.pdb` | `UNSUPPORTED_FORMAT` | 未识别为支持 DFT 格式 |
| 3 × `.tiff` + 3 × `.xlsx` | `TOOL_UNAVAILABLE` | 检测 `tiff_image` / `excel_workbook`，无已注册可用 reader |

统计：PASS 1、FAIL 1、UNSUPPORTED_FORMAT 10、TOOL_UNAVAILABLE 17、NOT_TESTED 0。所有文件 custody SHA 读前=registry=resolver=源文件，源目录 29 个文件运行前后 SHA 未变。完整逐文件表见 `evidence.json`。

复现命令（核心）：

```
python -c "from data_analysis.managed_handoff import import_managed_handoff; import_managed_handoff('<project>','<handoff.json>','<data-root>')"
python -c "from data_analysis.artifact_store import resolve_artifact_path, open_artifact; from data_analysis.dft_readers import read_dft_file; ..."
```

## 4. 阶段 C：现有可视化能力与实跑结果

### 盘点

- 绘图模块：`figure_style.py`（`load_style_profile`, `publication_style`, `resolve_font_family`）、`figure_plotting.py`（`create_fixed_figure`, `style_axes`, `export_figure`, `plot_dual_axis`）、`figure_preflight.py`（`preflight_figure`, CLI `main`）、`figure_manifest.py`（`build_figure_manifest`）、`figure_presets.py`（`load_plot_preset`）、`figure_labels.py`；另有 `eis.py:363 plot_eis`、`md_operations.py:986 _save_publication_plot`、`sample_time_series.py`/`scientific_analysis.py` 的业务绘图路径。
- operation 注册：`figure.preflight`、`eis.plot`、`condition.response.figures`；**未发现 DFT 专用图表 operation**。因此不把 MD RDF/MSD 或 condition-response 图强套到 DFT 数据。

### 实际生成

输入：阶段 B 唯一 PASS 的 cube Artifact `ART-MNG-A2A788BE0EBE9A93AB91`（SHA `1c3f7f3a…0d481e`）。调用既有 API：

```
publication_style(profile) → create_fixed_figure(17.0,10.0,profile)
→ ax.bar(element_counts) → style_axes → export_figure(mode="draft")
→ preflight_figure → build_figure_manifest
```

生成：
- `external_slab_cube_composition.tiff`（300 dpi，TIFF/LZW，sRGB ICC）
- `external_slab_cube_composition.svg`（可编辑文字/矢量）
- `external_slab_cube_composition_thumb.png`（从 TIFF 直接缩放，供 GitHub 查看，SHA `c6082e04…af0a`）

`preflight_figure`：20/20 checks PASS（fixed_canvas、axis_units、font_resolution、output_formats、tiff/svg ICC/DPI/physical size、editable text、vector content 等）。字体 Arial 实测可用（`C:\Windows\Fonts\arial.ttf`）。

限制：DA cube Reader 只暴露 grid shape、atom count 48、原子符号与 warning，**未暴露场数值/field_role=None**；因此本图是“解析出的原子组成”，不是电子密度切片。不把它包装成密度可视化。

### 具体断点（针对 DFT 可视化缺失）

1. **数据解析**：`.out`/`.pdos` 需要 `cp2k-output-tools==0.5.0`，本机因 regex 编译缺 MSVC 无法安装；ASE 对 `slurm-*.out` 检测为 cp2k_output 但无 adapter；`v_hartree.cube` ASE 解析失败。
2. **标准化**：cube Reader 不返回密度场数组与坐标元数据（field_role=None），无法映射 x/y/场值。
3. **operation 注册**：无 `dft.*plot`/`dft.energy.plot` 等 operation；只有通用 figure engine 与 EIS/MD/condition 图。
4. **参数/变量映射**：无 CP2K 输出 → Plot Plan 的映射规则。
5. **调用/调度/落盘/UI**：本次通用 figure engine 落盘链路可用（TIFF+SVG+manifest+preflight PASS）；用户端看不到此前结果的具体断点是“没有生成任何 DFT 图”，而非落盘/展示失败。

## 5. 区分事实与判断

- 已验证事实：29 文件登记、custody、逐 Reader 状态、1 张通用图生成并 preflight PASS、源目录未变。
- 代码静态判断：DFT 专用 plot operation 缺失；cube Reader 不暴露场；`.out` 需 cp2k-output-tools 但安装受阻。
- 未测试：MDAnalysis RDF/MSD（未安装，也不适用本 DFT 数据）、EIS plot（不适用）、condition-response（不适用）、真实 CP2K 执行（未授权）。

## 6. 最小修复建议（不实施）

1. 提供可在 Windows 安装的 `cp2k-output-tools==0.5.0`（可用 wheel 或无 C 扩展的 regex 约束），或为 `slurm-*.out`/`.pdos` 注册可用 reader。
2. cube Reader 返回标准化场数组 + 坐标/单位元数据；或新增专用 DFT cube 切片 operation。
3. 新增 DFT 图表 operation 与 Plot Plan 映射（如 energy/PDOS/density slice），并接入 figure manifest/preflight。

原始 DOCX/私有路径/凭据均未上传；报告只含相对路径、SHA、版本与脱敏元数据。

