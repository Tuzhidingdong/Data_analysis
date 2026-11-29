# 003-A3 Windows 验收（SHA 校正后，`6a96cf2…`）

任务：Data_analysis PR #14 `issuecomment-7256053358`（校正 `issuecomment-7255439643` 的旧 SHA）。tester only：未改代码/测试/依赖/配置/实现分支或 PR；未放宽断言、改 expected、skip、集成 A3、标 Ready/合并；未运行真实 UCAS RDF/MSD、CP2K、HPC/SSH/Slurm。

## 1. SHA 校正与 checkout
- 最终验收目标（本轮实测）：`6a96cf2e9daaaaddfc9524856ae69bb7fb631ae8`。
- 旧目标 `a5c5cd135ba4c6f39e8ef258c22a892908b72fa5` **未测试**（本轮开始前未开展 A3，因此没有旧结果需要保留）。
- 远端 `fix/md-rdf-self-pair-20261129` 当前 HEAD `3d8de73bf2ce2ee7f1bbd5acb0b8712e0a952bd6`（报告提交）；`git merge-base --is-ancestor 6a96cf2… 3d8de73…` = true，即目标 SHA 是该分支祖先中的精确实现提交。
- 独立 detached worktree；测试前后 HEAD 均为 `6a96cf2…`，`git status --short` 为空（pycache/egg-info 已清理）；未 reset/clean/覆盖既有工作区。
- `python -m pip install -e . --no-deps` 退出 0；`data_analysis.__file__` 与 `data_analysis.md_operations.__file__` 均来自该 worktree。

## 2. 环境核实（实测）
Windows-10-10.0.19044-SP0；Python 3.12.4；pip 26.3；Git 2.56.0.windows.4；MDAnalysis 2.11.0；ASE 3.30.0；NumPy 2.5.5；SciPy 1.18.1；pytest 9.2.0；CST 0.1.0。CST PEP 610：URL `https://github.com/Tuzhidingdong/chem-scitoolkit.git`，`vcs=git`，`commit_id=9fdc9d8010b854fd0a79daf912738150d4044f05`。全部与要求一致，未标记 NOT VERIFIED。

## 3. 命令与退出码

| 命令 | 退出码 | 摘要 |
|---|---:|---|
| `python -m pytest tests/test_md_real_numerics.py -q -rs` | 1 | 1 failed, 8 passed |
| `python -m pytest tests/test_md_postprocessing.py::test_rdf_records_self_pair_exclusion_for_identical_selections -q -rs` | 0 | 1 passed |
| `python -m compileall -q src tests` | 0 | 通过 |

## 4. 全部 node ID 状态（无 SKIP）

| node ID | 状态 |
|---|---|
| `test_real_mdanalysis_interrdf_matches_independent_minimum_image_reference` | PASSED |
| `test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs` | PASSED |
| `test_real_mdanalysis_interrdf_near_edge_precision_is_characterized_against_ase` | **FAILED** |
| `test_real_mdanalysis_interrdf_rejects_partially_overlapping_selections` | PASSED |
| `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[1-20.0]` | PASSED |
| `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[2-10.0]` | PASSED |
| `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[3-6.666666666666667]` | PASSED |
| `test_real_mdanalysis_einstein_msd_matches_time_origin_reference_and_stride_units` | PASSED |
| `test_real_mdanalysis_interrdf_matches_ase_reference_for_canonical_triclinic_cell` | PASSED |

## 5. `A3_NEAR_EDGE_TRACE` / `A3_NEAR_EDGE_ASE_REFERENCE` 原始证据摘要

两条打印行已完整保存在 raw log，关键实测值：

- 坐标 dtype：`float32`（MDAnalysis XYZReader 回读）。frame1 坐标示例 `[1.100000023841858, 1.0, 1.0]`、`[3.0999999046325684, 1.0, 1.0]`、`[6.099999904632568, 1.0, 1.0]`。
- 逐 pair（有向 9 对，含 3 对角）：frame0 capped 距离 `[0, 2.0000000596, 5.0000001490, 2.0000000596, 0, 3.0000000894, 5.0000001490, 3.0000000894, 0]`；cartesian 距离 `[0,2,5,2,0,3,5,3,0]`。frame1 capped `(0,1)/(1,0)=1.9999999404`，`(0,2)/(2,0)=5.0000001490`，`(1,2)/(2,1)=3.0000000894`；cartesian 对应 `1.9999998808`、`5.0`、`3.0`。
- histogram：frame0 raw before exclusion `[3,0,2,2,0,2]` → after diagonal exclusion `[0,0,2,2,0,2]`；frame1 raw `[3,2,0,2,0,2]` → after `[0,2,0,2,2,0]`；排除的对角 self-pair 为 `[[0,0],[1,1],[2,2]]`。
- InterRDF `interrdf_raw_counts=[0,2,2,4,0,4]`，`interrdf_rdf=[0.0, 9.822133630814113, 3.618680811352568, 3.716482995443178, 0.0, 1.5110974816637097]`，volume cumulative `3456.0 Å³`。
- 独立 ASE reference：`frame0 bin_counts=[0,0,2,2,0,2]`、`frame1=[0,2,0,2,2,0]`，`aggregate_bin_counts=[0,2,2,4,2,2]`；normalization pair count=6，denominator/shell volumes 已打印；六对有向 pair 的 bin index frame0 `[2,5,2,3,5,3]`、frame1 `[1,4,1,3,4,3]`。
- 注意 InterRDF capped aggregate `[0,2,2,4,0,4]` 与 ASE reference aggregate `[0,2,2,4,2,2]` 在 bin 4/5 仍不同；此差异与先前 A2 的 RDF 数值差异一致，但本轮测试在更早的断言处中止，未继续比较该差异。

## 6. 失败原因（精确）

`test_real_mdanalysis_interrdf_near_edge_precision_is_characterized_against_ase` 在 `tests/test_md_real_numerics.py:413` 失败：

```
assert [(0, 0), (1, 1), (2, 2)] == [[0, 0], [1, 1], [2, 2]]
At index 0 diff: (0, 0) != [0, 0]
```

测试把 `capped_distance_pairs` 生成的 **tuple** pair 与期望的 **list** pair 直接比较，类型不一致；实际排除的三个对角 pair 内容正确。按边界未修改测试、expected、断言或容错，也未继续跳过该断言去构造通过结论。trace 原始输出已保留，交回线上复审。

## 7. 结论

环境全部 verified；`identical_selection_excludes_self_pairs` 与契约 self-pair 测试 PASS，compileall PASS。但 near-edge 新增用例因 tuple/list 类型断言失败，full real_numerics gate 为 **BLOCKED**；且从 trace 可见 InterRDF capped bin 4/5 与 ASE reference 仍有差异，需线上复审。未集成 A3，PR #14 保持 Draft/open/unmerged。测试后 worktree HEAD 精确且 clean。

