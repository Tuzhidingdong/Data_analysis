## 003-C-FIX — Windows 精确版本验收（tester only）

**执行者：本地 Windows Agent。只测试，不开发、不修代码。**
**与线上 FIX-A2 编码任务并行。**

### 固定目标
- Repository: `Tuzhidingdong/Data_analysis`
- Branch: `fix/md-test-contract-regressions-20261129`
- Exact code HEAD: `18cc63908da1766d2c019ab5cda7347751771f3f`
- Starting baseline: `f82c8447117b95bb8618069b3c81b4e160088d73`
- Code delivery: [commit 18cc639](https://github.com/Tuzhidingdong/Data_analysis/commit/18cc63908da1766d2c019ab5cda7347751771f3f)
- C-FIX implementation report: PR #14 comment [7255326372](https://github.com/Tuzhidingdong/Data_analysis/pull/14#issuecomment-7255326372)

开始前检查本地目标仓库当前状态；不要 reset、clean、覆盖或丢弃用户现有更改。用独立 detached worktree 检出目标 SHA，验证 `git rev-parse HEAD` 与 SHA 完全一致，且 Python import 路径来自该 worktree。若不能安全建立独立工作树，停止并报告，不要改已有工作区。

### 测试命令
在已授权 Windows Python 3.12.4 MD 环境中记录 Windows build、Python/pip/pytest、ASE、MDAnalysis、NumPy、SciPy、CST 版本与真实 import paths。逐条保存完整 stdout/stderr/exit code：

```powershell
python -m pytest -q -rs tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py
python -m compileall -q src tests
```

重点逐项核验原先 9 个 node：
- 4 个 `test_b1_source_verification_reasons_flow_into_energy_capability[...] `
- `test_legacy_dispatcher_signature_remains_compatible`
- `test_embedded_extxyz_cell_change_between_frames_is_blocked`
- `test_xyz_preflight_blocks_embedded_pbc_mismatch`
- `test_reader_unavailable_is_a_typed_blocker`
- `test_msd_delegates_curve_to_mdanalysis_and_diffusion_fit_to_toolkit`

要求：
1. 记录 9 个 node 的逐项 PASS/FAIL 和任何新增失败，不可只给总数。
2. 确认来源校验仍要求正确 PEP 610 repository / Git commit；不可弱化安全门禁。
3. 确认 variable-cell / PBC mismatch 仍按明确 blocker 拒绝；optional reader 仍为 `tool_unavailable`，不能伪装成功或改变语义。
4. 若 focused suite 有失败，保留第一个完整 traceback，分类为 C-FIX 引入/既有基线/依赖环境，不自行修复。
5. 测试结束再次记录 HEAD 和 `git status --short`，不得把日志/pycache/egg-info 留在代码 worktree；不得编辑源码、测试、依赖或配置。

### 报告交付
将报告和 raw logs 发布到已有独立 diagnostics branch：
`agent-test-report/003-AB-windows-validation-20261129`
新增目录：
`docs/qa/003_ab_windows_validation_20261129/C/`

报告至少包含 exact SHA、环境、import path、命令/退出码、9 个目标 node 逐项状态、所有失败 traceback、compileall 结果、checkout clean 状态。完成后在 PR #14 留新评论回链 diagnostics commit SHA、报告和日志。

**禁止：**修改实现分支、PR #14 head/metadata、A/B/C 代码分支；不运行真实 UCAS RDF/MSD、CP2K、HPC、SSH 或 Slurm。
