# 003-FIX-A2-WIN — 精确 SHA Windows 数值复验

任务：Data_analysis PR #14 评论 `issuecomment-7255439643`，由 `issuecomment-7255525144` 解锁启动。tester only：未修改任何源码、测试、依赖、配置或实现分支/PR；未运行真实 UCAS RDF/MSD、CP2K、HPC/SSH/Slurm；遇到差异保留 traceback 并停止，未改算法或放宽容差。

## 1. 精确 checkout 与环境

- Repository/branch：`Tuzhidingdong/Data_analysis` / `fix/md-rdf-self-pair-20261129`
- Exact HEAD：`c633f2eb85a426a4ab7b99a41d7d27db0d4f641d`（`git ls-remote refs/heads/fix/md-rdf-self-pair-20261129` 已核对）
- 独立 detached worktree；测试前后 HEAD 均为该 SHA，`git status --short` 为空（生成物 pycache/egg-info 已清理）
- `python -m pip install -e . --no-deps` 从该 worktree 执行，退出码 0；`data_analysis.__file__` 与 `data_analysis.md_operations.__file__` 均来自该 worktree
- Windows 10；Python 3.12.4；pip 26.3；Git 2.56.0.windows.4；pytest 9.2.0；ASE 3.30.0；MDAnalysis 2.11.0；NumPy 2.5.5；SciPy 1.18.1；CST 0.1.0
- CST PEP 610：URL `https://github.com/Tuzhidingdong/chem-scitoolkit.git`，`vcs=git`，`commit_id=9fdc9d8010b854fd0a79daf912738150d4044f05`；未替换 fitter

## 2. 命令与退出码

| 命令 | 退出码 | 摘要 |
|---|---:|---|
| `python -m pytest tests/test_md_real_numerics.py -q -rs` | 1 | 1 failed, 7 passed |
| `python -m pytest tests/test_md_postprocessing.py::test_rdf_records_self_pair_exclusion_for_identical_selections -q -rs` | 0 | 1 passed |
| `python -m compileall -q src tests` | 0 | 通过 |

## 3. 全部 node ID 逐项状态

`test_md_real_numerics.py` 共 8 个 node ID，全部执行，无 skip：

| node ID | 状态 |
|---|---|
| `test_real_mdanalysis_interrdf_matches_independent_minimum_image_reference` | PASSED |
| `test_real_mdanalysis_interrdf_identical_selection_excludes_self_pairs` | **FAILED** |
| `test_real_mdanalysis_interrdf_rejects_partially_overlapping_selections` | PASSED |
| `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[1-20.0]` | PASSED |
| `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[2-10.0]` | PASSED |
| `test_real_pinned_cst_diffusion_fitter_uses_fit_window_dimension_and_units[3-6.666666666666667]` | PASSED |
| `test_real_mdanalysis_einstein_msd_matches_time_origin_reference_and_stride_units` | PASSED |
| `test_real_mdanalysis_interrdf_matches_ase_reference_for_canonical_triclinic_cell` | PASSED |

## 4. identical-selection 逐 pair/bin 证据

失败用例中，以下断言在到达失败行之前均通过：

- 每帧明确排除且仅排除 `[[0,0],[1,1],[2,2]]` 三个对角 self-pair；保留六个有向 pair `(0,1),(0,2),(1,0),(1,2),(2,0),(2,1)`。
- 逐 pair bin index：frame 0 `[2,5,2,3,5,3]`，frame 1 `[1,4,1,3,4,3]`；与前一轮 A2 修复目标一致。
- frame bin counts：`[0,0,2,2,0,2]` 与 `[0,2,0,2,2,0]`；aggregate `[0,2,2,4,2,2]`。
- normalization pair count per frame = 6；normalization denominator 与解析公式 `atol/rtol=1e-12` 一致；`self_pair_policy=exclude_identical_index_pairs` 与 `normalization=MDAnalysis InterRDF norm='rdf'` 保留并通过。
- production InterRDF 的 distance bins 与独立参考一致（`atol=1e-12`）。

**失败点**：production `result["result"]["rdf"]` 与独立 ASE/reference `expected_rdf` 逐 bin 比较（`rtol=1e-6`, `atol=1e-10`）不匹配 2/6 个元素：

| bin | production actual | independent reference |
|---:|---:|---:|
| 4 | `0.0` | `1.1271300887819473` |
| 5 | `1.5110974816637097` | `0.7555487408318549` |

其余四个 bin 值一致：`[0, 9.822134, 3.618681, 3.716483]`。完整 traceback 与数值证据保存在 raw log。按指令未修改生产算法、未放宽容差、未删除断言、未 skip。

## 5. 结论

A2 修复使参考 bin counts / 逐 pair bin index 与预期一致，但**生产 InterRDF 与独立参考的 RDF 数值仍有两 bin 差异**，因此真实数值 gate **BLOCKED**。契约层 self-pair exclusion 测试 PASS，compileall PASS；FakeRDF/FakeMSD 不计入数值证据。未运行真实 UCAS RDF/MSD 或任何 HPC/CP2K/Slurm 作业。

测试后 HEAD 精确等于目标 SHA，worktree clean。

