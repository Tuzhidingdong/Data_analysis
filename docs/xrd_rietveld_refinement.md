# GSAS-II 无 GUI 粉末衍射精修

本阶段新增的后端通过 `GSASIIscriptable` 调用 GSAS-II，不启动 GUI。GSAS-II 的 `.gpx` 工程可在 GUI 中打开并继续检查/编辑。适配器支持主 Python 环境延迟导入、显式 `gsas2_path`，以及通过 `gsas2_python` 指向独立解释器的子进程模式。

## 输入与调用

调用方必须显式提供观测粉末谱、一个或多个结构 CIF、X 射线波长（Å）和几何类型。适配器不会推断 Cu Kα。可选的 GSAS-II 仪器参数文件应为 `.instprm`；`high_accuracy` 模式强制要求它。若输入谱文件本身不包含可读仪器信息，fast/balanced 模式也必须提供匹配的仪器参数文件，否则 GSAS-II 无法建立有效的 profile model。

```python
from data_analysis.xrd_refinement import refine_xrd

result = refine_xrd(
    "scan.xy",
    ["phase_a.cif", "phase_b.cif"],
    "derived/refinement_run_01",
    wavelength_angstrom=1.5406,
    geometry="bragg_brentano",  # or debye_scherrer
    method="rietveld",          # rietveld, le_bail, pawley
    profile_mode="balanced",    # fast, balanced, high_accuracy
    instrument_profile_path="instrument.instprm",
    gsas2_python="/opt/gsas2/bin/python",  # optional isolated interpreter
    initial_shift=-100.0,                 # optional Shift/DisplaceX seed in micrometres (GSAS-II units)
    # refine_zero=None, lock_shift=False, lock_cell=False,
    # profile_broadening_mode="auto",
)
```

当 GSAS-II 不可用且未指定可用的独立解释器时，返回 `status="BLOCKED"`、`reason_code="tool_unavailable"`、`engine="gsas2"` 和 `install_extra="xrd-gsas2"`。主环境与 GSAS-II 的 NumPy/SciPy 依赖不兼容时，优先使用独立解释器，不要在主环境中强制替换科学计算栈。

## Windows 隔离环境部署记录（GSAS-II 5.11.2）

在 Windows 的独立 conda 环境中运行 GSAS-II 时，注意以下四个已验证的避坑点：

1. **安装 PyCifRW。** 在实际运行 GSAS-II 的隔离环境中安装 `PyCifRW`（例如 `python -m pip install PyCifRW`）；缺少它时，GSAS-II 的 CIF phase reader 可能为空，导致 CIF phase 无法正常载入。
2. **MKL 原生崩溃时改用 OpenBLAS。** 若 `numpy.linalg.inv` 在 Windows 上触发原生异常（例如退出码/异常码 `0xC06D007F`），应在该隔离环境中切换为 OpenBLAS 构建的 NumPy（及匹配的 SciPy），而不是继续沿用触发崩溃的 MKL 构建。可用 `numpy.show_config()` 核对实际链接的 BLAS。
3. **清理 `.instprm` 文件。** 文件中只保留 GSAS-II 能识别的仪器参数记录；不要追加 GSAS-II 不识别的注释行或人工说明，否则可能导致仪器参数读取失败。
4. **必须保留 `Polariz.` 参数。** `.instprm` 必须包含 `Polariz.`（例如 `Polariz.:0.7`）。GSAS-II 5.11.2 缺少该参数时可能在初始目标函数评估中报 `:0:Polariz.`，并输出全零 `y_calc`；检查 `project.lst` 定位问题。适配器只记录缺参 warning，不会擅自改写用户的 `.instprm` 文件；全零 calculated profile 会被 fail-closed 拦截，不生成 completed 报告。

这些设置应作用于 `xrd-gsas2` 等隔离环境，不要求替换 Data_analysis 主环境的数值计算栈。

## 阶段策略

- `fast`：Background + Scale，随后放开 Zero、样品位移和晶胞参数。适合先检查峰位/尺度和输入质量。
- `balanced`（默认）：先 Scale/Background，再 Zero/样品位移/晶胞，然后仪器峰形展宽，最后 Rietveld 的原子各向同性 Debye–Waller 参数及可选择优取向。
- `high_accuracy`：使用 balanced 阶段，并在最后的位移参数阶段前增加晶粒尺寸/微应变展宽阶段；强制提供 `.instprm`。此模式不自动保证仪器 profile 已标定；校准状态必须单独通过 `instrument_profile_calibrated=True` 声明。

### 防共线默认值、初值与消融开关

未显式指定时，未标定仪器 profile（`instrument_profile_calibrated=False`）会锁定 `Zero`，只释放几何对应的样品位移 `Shift`（Bragg-Brentano）或 `DisplaceX`（Debye-Scherrer）；这避免将高度相关的 Zero 与位移同时交给最小二乘。校准 profile 时，默认可以释放 Zero。用户显式设置 `refine_zero=True` 仍会同时放开 Zero 和位移，但报告会记录潜在共线 warning。

`refine_xrd()` 和 `da-xrd refine` 还支持：

- `initial_shift` / `--initial-shift`：在精修前写入 GSAS-II Sample Parameters 的 Shift 或 DisplaceX 初值（单位为 μm）。
- `refine_zero=None|True|False` / `--refine-zero`、`--lock-zero`：选择是否释放 Zero；默认按仪器 profile 校准状态决定。
- `lock_shift=True` / `--lock-shift`：锁定位移；`lock_cell=True` / `--lock-cell`：锁定晶胞，支持位移/晶胞消融对照。
- `profile_broadening_mode` / `--profile-broadening-mode`：`auto`、`single_w`、`single_x`、`full_uvwxy`。未标定时 `auto` 只释放 W；已标定时释放 U/V/W/X/Y。显式模式可用于展宽参数消融。

精修后会在 `refinement/bragg_positions.json` 自动导出观测 2θ 范围内的各相 Bragg 刻线位置，并把 SHA-256 写入报告 artifacts。优先使用 GSAS-II 精修后的反射列表；不可用时尝试按精修晶胞重建并加入 Zero/位移修正。绘图命令会自动发现该文件，不必再手工传入；若没有可用文件会在 warnings 中说明。手工指定时使用 `da-xrd plot-rietveld --bragg-positions-json ...`。对于噪声谱，`da-xrd plot-phase-comparison --min-prominence VALUE` 可过滤低 prominence 的自动未解释峰；默认不设阈值以保持旧行为。

若计算谱在最强观测净峰位置的净峰高低于观测净峰的 35%，精修报告会提示检查初始峰位重叠与展宽，并建议检查 `--initial-shift` 或尝试单展宽项。该提示只属于数值诊断，不改变 `scientific_qc: "not_assessed"` 的边界。

各阶段记录 `stage_name`、`r_wp`、`r_exp`、`gof`、`converged`。其中 `converged` 取 GSAS-II 最后一个最小二乘步骤的收敛标志；`Rexp` 在 GSAS-II 未直接提供时按其 GOF、观测点数、变量数及 restraint 项数推导。GSAS-II 的原子 Uiso/Debye–Waller refinement flag 是其脚本接口支持的各向同性位移参数；其与 Biso 的换算关系为 `Biso = 8π² Uiso`（单位按 Å²）。报告不把 Uiso 数值误标为 Biso。

`pawley` 是 Pawley 强度精修，GSAS-II 中不能同时精修 histogram scale 和 Pawley reflection intensities；适配器因此清除 histogram Scale flag。Le Bail/Pawley 的自由反射强度不被本实现冒充为 Rietveld 相尺度，因此 QPA 会明确标记为 BLOCKED，不输出伪质量分数。

## 文件安全与输出

调用前输出目录必须为空。全部 GSAS-II 工程、`.bak`、中间和临时文件固定在 `output_dir/refinement/`。主要文件：

- `refinement/project.gpx`：可由 GSAS-II GUI 打开的精修项目。
- `refinement/refined_structure.cif`：结构导出（多相时为包含全部独立 `data_` 数据块的多块 CIF，并同时保留各相独立 CIF）。
- `refinement/calculated_profile.csv`：`two_theta_deg, y_obs, y_calc, y_bkg, y_diff`。
- `refinement_report.json`：逐阶段指标及输出文件 SHA-256。

所有产物使用独占创建语义，拒绝覆盖已有输出。输出目录应当为每次独立精修创建新的目录。

## 科学限制

精修成功或数值收敛不能单独证明模型正确。背景模型、仪器 profile、吸收/微吸收、粒度、择优取向、相模型完整性和试样制备都会影响结果。残余峰、异常晶胞、负位移参数或高度相关参数必须人工复核。未经仪器 profile 标定，不报告绝对晶粒尺寸或微应变。
