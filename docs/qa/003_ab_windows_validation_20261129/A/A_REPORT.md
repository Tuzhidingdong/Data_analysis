# A — RDF self-pair 修复分支 Windows 验收

任务：PR #14 `issuecomment-7255222372` 步骤 A。tester only；未改源码/测试/依赖/实现分支，未运行真实 UCAS RDF/MSD、CP2K、HPC/SSH/Slurm。

## 固定目标与 checkout
- Branch：`fix/md-rdf-self-pair-20261129`，exact SHA `855f51cde1269797ef5325a101ed32565f1da610`（`git ls-remote refs/heads/...` 已核对）。
- 独立 detached worktree；测试前后 HEAD 均为该 SHA，`git status --short` 为空（安装产生的 egg-info/pycache 已清理）。
- `python -m pip install -e . --no-deps` 从该 worktree 执行，退出码 0；`data_analysis.__file__` 与 `data_analysis.md_operations.__file__` 均来自该 worktree，未串到 B。

## 环境
Windows 10；Python 3.12.4；pip 26.3；Git 2.56.0.windows.4；pytest 9.2.0；ASE 3.30.0；MDAnalysis 2.11.0；NumPy 2.5.5；SciPy 1.18.1；chem-scitoolkit 0.1.0。CST PEP 610 provenance：`url=https://github.com/Tuzhidingdong/chem-scitoolkit.git`、`vcs=git`、`commit_id=9fdc9d8010b854fd0a79daf912738150d4044f05`（精确匹配要求，未替换 fitter）。

## 命令与结果

| 命令 | 退出码 | 摘要 |
|---|---:|---|
| `python -m pytest tests/test_md_real_numerics.py -q -rs` | 1 | 1 failed, 7 passed |
| `python -m pytest tests/test_md_postprocessing.py::test_rdf_records_self_pair_exclusion_for_identical_selections -q -rs` | 0 | 1 passed |
| `python -m pytest tests/test_md_pipeline_contract.py -q -rs` | 1 | 6 failed, 25 passed |
| `python -m compileall -q src tests` | 0 | 通过 |

## 真实数值用例逐项（node ID / 执行状态）

`test_md_real_numerics.py` 共 8 个 node ID，全部执行、无 skip：

| 类别 | node ID | 状态 |
|---|---|---|
| 正交晶胞 InterRDF 独立参考 | `test_real_mdanalysis_interrdf_matches_independent_minimum_image_reference` | PASSED |
| identical-selection 自配对排除 | `test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs` | **FAILED**（`bin_counts` 第二个 frame 期望 `[0,2,0,2,0,2]`，实测 `[0,2,0,2,2,0]`） |
| partial-overlap typed blocker | `test_real_mdanalysis_interrdf_rejects_partially_overlapping_selections` | PASSED |
| CST fitter 1D/2D/3D | `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[1-20.0]` / `[2-10.0]` / `[3-6.666666666666667]` | 3 × PASSED |
| EinsteinMSD time-origin/stride/unit | `test_real_mdanalysis_einstein_msd_matches_time_origin_reference_and_stride_units` | PASSED |
| 三斜晶胞 InterRDF ASE 参考 | `test_real_mdanalysis_interrdf_matches_ase_reference_for_canonical_triclinic_cell` | PASSED |

契约层 `test_rdf_records_self_pair_exclusion_for_identical_selections` PASSED，但 FakeRDF/FakeMSD 测试不算真实数值算法验收。真实 identical-selection 数值用例仍失败，A 结论：**BLOCKED**（自配对修复未通过真实数值 gate）。

`test_md_pipeline_contract.py` 的 6 项失败仍为：5 项 `Distribution.version` 测试替身错误（4 × `test_b1_source_verification_reasons_flow_into_energy_capability[...]` + `test_legacy_dispatcher_signature_remains_compatible`）与 1 项 `test_embedded_extxyz_cell_change_between_frames_is_blocked` blocker code 期望不一致；A 分支未修复这些，也未在第 2 条命令范围内。

A 完成后 checkout HEAD 与 clean 状态已记录，再串行进入 B。

