# XRD 多相定量分析（QPA）与诊断边界

QPA 使用 GSAS-II 在 Rietveld refinement 中由相尺度提取的质量分数及标准不确定度，并为每个精修 CIF 计算 SHA-256、记录空间群。输入精修方法为 Le Bail 或 Pawley 时，本实现不把自由反射强度解释为结构化 Rietveld 相质量分数，报告为 `BLOCKED`。

## 未加入内标

当 `internal_standard=None`：

- `normalization_basis` 固定为 `crystalline_phases_only`；
- `amorphous_content_assessed` 固定为 `false`；
- `warnings` 明确声明：**晶相质量分数归一化至 100% 不包含非晶相。**

此时各晶相百分数总和为 100%，不能据此声称样品中不存在非晶相，也不能将该结果解释为绝对质量含量。

## 已知配比内标

```python
internal_standard = {
    "phase_name": "corundum",
    "known_weight_fraction": 0.10,
}
```

`known_weight_fraction` 指内标在最终加标样品中的已知质量分数（0–1），不是相对于原始粉末的质量比。令内标理论掺量为 `w_s,added`，精修得到的晶相内部内标分数为 `w_s,cryst`，则总晶相分数估计为 `w_cryst,total = w_s,added / w_s,cryst`，非晶含量估计为 `1 - w_cryst,total`。各相绝对分数为其晶相内部归一化分数乘以 `w_cryst,total`。

绝对分数 ESD 使用一阶误差传播；在 GSAS-II 输出没有提供完整相分数协方差时，报告会明确说明暂按零协方差近似，不能把它误读为包含所有系统误差的置信区间。若结果推导出负非晶含量，会 fail-closed 抛出异常，提示检查内标掺量与精修结果。

## 输出

- `phase_fractions.csv`：相名、晶相归一化分数/ESD、（可用时）绝对质量分数/ESD、CIF SHA-256、空间群、内标标识及归一化基准。
- `qpa_report.json`：上述结果、内标相和理论掺量、非晶含量评估状态、warnings 与限制。
- `refinement_diagnostics.json`：残余正峰、晶胞变化、负 Biso、参数相关性、仪器校准及择优取向风险。

## 独立诊断器

诊断器只使用 Python 数值运算，不导入 GSAS-II。默认局部正残差阈值为稳健估计噪声标准差的 4 倍；晶胞相对偏移超过 3% 报警；参数相关系数绝对值超过 0.90 报警；March–Dollase 参数相对 1.0 偏离超过 0.10 或检测到残差不对称时提示 QPA 偏差风险。阈值可按数据质量显式调整。

若 `instrument_profile_calibrated=False`，诊断器会禁止输出绝对晶粒尺寸和微应变。最终 QC 状态为 `passed`、`review_required` 或 `failed`。**`converged=True` 仅表示精修数值过程收敛，不代表 `scientific_qc="passed"`。**
