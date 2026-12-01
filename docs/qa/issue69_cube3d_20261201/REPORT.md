# Issue #69 Windows 验收：PR #67 Cube 3D recovery（tester-only）

## 结论：**FAIL（未通过）**：25 项失败由真实缺陷/环境路径限制触发；不可宣布 PASS

- PR #67 分支 `fix/cube-3d-density-recovery-20261130`，精确 HEAD `7c389a3e83d060c9f43ce09509d8e239c54d63e5`（开跑前经 GitHub API 重读确认未移动；base PR #63 `2f8a24bc…`）。隔离目录/venv/project root；API tarball **160/160 blob** 与 commit tree 一致。
- 未改生产代码/测试/schema/依赖/线上分支；未访问用户 Cube 文件；未运行 CP2K/HPC/SSH/Slurm；仅合成 fixture；科学 QC 保持 `not_assessed`。

## 1. 环境与命令

| 项目 | 实测 |
|---|---|
| OS | Windows-10-10.0.19044-SP0 |
| Python | 3.12.4 (Anaconda, MSC v.1929 64 bit) |
| pytest / ruff | 9.2.0 / 0.17.6 |
| numpy / scipy / ASE / Matplotlib | 2.5.5 / 1.18.1 / 3.30.0 / 3.11.2 |
| Plotly / narwhals | **7.2.0** / 2.30.0 |
| jsonschema / pymatgen | 4.26.0 / 2026.10.24 |
| cp2k-output-tools / cp2k-input-tools | NOT_INSTALLED（本任务不需要） |

| 命令（Issue 原文，cwd=隔离树，`<PY>`=隔离 venv） | 退出码 |
|---|---|
| `<PY> -m pip install -e ".[dev,materials,plotting,dft-visualization]"` | 0 |
| `<PY> -m pytest -q tests/test_artifact_store_paths.py tests/test_cp2k_cube.py tests/test_dft_cube_3d.py tests/test_pipeline_job_analysis_api.py` | **1（25 failed / 63 passed）** |
| `<PY> -m ruff check src/data_analysis/artifact_store.py src/data_analysis/cp2k_cube.py src/data_analysis/dft_cli.py src/data_analysis/dft_cube_3d.py src/data_analysis/pipeline_api.py tests/test_artifact_store_paths.py tests/test_cp2k_cube.py tests/test_dft_cube_3d.py tests/test_pipeline_job_analysis_api.py` | **1（28 errors）** |
| `<PY> -m compileall -q src` | 0 |
| `da-dft operations` | 0 |
| `da-dft cube-3d --help` | 0 |
| `da-dft cube-diff --help` | 0 |

CLI registry 发现到 `dft.cube.isosurface.plot` 与 `dft.cube.charge_density_difference`，以及 `dft.cube.read`/`dft.cube.slice.plot`。

## 2. 失败明细（25 项）

完整 node ID、首个 traceback、断言行见 `pytest_failures.json`。按首个错误归类：

| 首个错误 | 数量 | 涉及 | 说明 |
|---|---|---|---|
| `FileNotFoundError` 写入 `.staging/*.tmp` 或 staged 输出 | **20** | 19× `test_dft_cube_3d.py` + 1× `test_job_cube_isosurface_ignores_caller_output_dir…` | 主根因见下节；Windows 长路径 |
| `NameError: name 'Bohr' is not defined` | 3 | `test_cp2k_cube.py`（ ASE skew / negative grid / XYZ↔ZYX 等价） | 测试文件未 import `Bohr`（Ruff F821 6 处全部在该文件） |
| `source_unavailable` vs `corrupt_input` | 1 | `test_nul_bytes_are_reported_before_ase_and_source_is_unchanged` | Windows 保留名 `nul.cube` fixture 问题；真实数据路径曾验证正确 |
| Pipeline Job `ARTIFACT_SHA_MISMATCH` | 1 | `test_job_cube_density_difference_ignores_caller_output_dir…` | manifest digest 不符，测试侧构造问题 |
| Pipeline Job 计数失败 | 1 | 同上 iso 用例的第二断言 | 由长路径 blocked 连带 |

Ruff：按 code 计数 `UP035=4, I001=3, SIM115=1, TRY004=4, F841=2, RUF046=4, SIM102=1, F821=6, RUF059=3`，合计 28（10 fixable）。完整诊断见 `ruff_stdout.txt`。**未执行 `--fix`**，未修改任何文件。

## 3. 主阻塞根因：Windows 长路径（可最小复现）

`src/data_analysis/dft_cube_3d.py:125-138` 的 `_write_recovery_record` 用 `tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))`。在默认 pytest 临时目录下：

- owner 路径长度 247；追加随机 8 字符 + `.tmp` 后超过 Windows `MAX_PATH(260)` → `[Errno 2] No such file or directory`。
- 最小复现（`path_probe_stdout.txt`）：同一个 `_write_recovery_record` 在短基路径（158 字符）**成功**，在长 pytest 路径（247 字符）**失败**。

改用 `--basetemp=<ABS_PATH>t`（极短）后，19 个长路径失败中的 17 个直接通过；说明这不是科学逻辑错误，而是产品对 Windows 长路径不健壮。建议在线开发修复：避免把长文件名再拼接为临时名（使用短固定前缀/目录内相对短名，或启用长路径感知）。

## 4. 短路径补充执行：恢复 failpoint 全部通过

命令（补充，非 Issue 原文）：

```
<PY> -m pytest -v -p no:cacheprovider --basetemp=<ABS_PATH>t ^
  tests/test_dft_cube_3d.py::test_cube_output_registration_failures_recover_same_fingerprint_without_duplicates ^
  tests/test_dft_cube_3d.py::test_cube_analysis_run_persistence_failure_recovers_without_duplicate_event ^
  tests/test_dft_cube_3d.py::test_cube_staged_file_write_failures_are_rebuilt_safely ^
  tests/test_dft_cube_3d.py::test_cube_retry_repairs_missing_append_only_artifact_event_after_record_write
```

退出码 0，**14/14 PASSED**。具体覆盖的 failpoint 与断言：

- Artifact 注册故障 5 例：`[isosurface-1/2]`、`[difference-1/2/3]` → 同 fingerprint 重试得到 `completed`，单一 recovery record，输出 Artifact 记录存在，源/无关 sentinel 文件字节不变，无重复 events。
- AnalysisRun 持久化故障 2 例：`[isosurface]`、`[difference]` → 恢复后 `completed`，仅 1 个 operation run，无重复 event。
- staged 写入故障 5 例：`[isosurface-html/metadata]`、`[difference-npy/cube/metadata]` → 注入失败被捕获、重试重建 staged 文件，`completed`，sentinel 字节不变，派生文件在册。
- append-only event 缺失修复 2 例：`[isosurface]`、`[difference]` → 记录写完后补事件，恢复 `completed`，event 计数唯一。

`artifact_store` 15/15 PASSED（含 `test_explicit_derived_artifact_id_never_overwrites_existing_registry_record`、Windows 路径安全、外部 Artifact 只读打开等）；见 `artifact_store_verbose_stdout.txt`。

同一短 basetemp 的全量补充运行为 **9 failed / 79 passed**，剩余 9 项即第 2 节中的非长路径类失败（Bohr 3、nul fixture 1、Plotly API 与 metadata 契约 2、pipeline job 3）。

## 5. 真实验收点逐项结论

| 要求 | 结论 |
|---|---|
| 正/负 Plotly isosurface 精确 level 与有符号负 Δρ hover | **PARTIAL**：短路径下 `test_cube_3d_isosurface_writes_offline_html_and_sampling_metadata` PASSED，生成的 metadata 实测 `actual_levels=[0.5,-0.5]`、`positive_negative_split=true`、HTML 含 `Electron accumulation`/`Electron depletion`；但 `test_plotly_traces_encode_exact_signed_levels…` 在 `isomin/isomax` 断言通过后因 Plotly 7.2 的 `Isosurface` 无 `surface_count` 属性而失败，hover 断言未执行。 |
| XYZ 归一化数组/vectors、`source_loop_order`、XYZ↔ZYX 等价 | **BLOCKED**：对应 3 个测试因测试文件缺 `Bohr` import 报 NameError，未能验证；未据此声称 PASS。 |
| `storage.volume_artifact_id`/SHA、legacy metadata fallback、ASE Bohr 转换/积分电子数 | **BLOCKED**：`test_charge_density_difference_persists_reusable_npy_and_vesta_cube` 在 `metadata["storage"]["volume_artifact_id"]` 处 `KeyError`；Bohr/积分断言未执行。 |
| hostile caller `output_dir` 不逃逸/不进入兄弟 Job | **BLOCKED**：iso job 因长路径 blocked；diff job 因 manifest SHA 不符 blocked；未取得 PATH_SCOPE PASS。 |
| 恢复 failpoints、同 fingerprint 重试、无重复/孤儿 | **PASS（短路径补充）**：14/14 用例通过；默认长路径下这些用例被 Windows 路径限制阻塞。 |
| artifact_store Windows hard-link 不覆盖、临时文件清理 | **PASS**：15/15 用例通过。 |

## 6. 发布物

- 完整命令 stdout/stderr、退出码、25 个失败首个 traceback、Ruff 全部诊断：同目录 `logs/` 与 `pytest_failures.json`。
- 合成离线 HTML（4.83 MB）、isosurface metadata、difference metadata、SHA 清单：`synthetic/` 子目录；来自短 basetemp 的合成 fixture，不含用户数据，路径已脱敏。
- 未上传原始 `.cube`/用户数据；未生成或上传任何真实 CP2K 结果。

## 7. 结论与边界

PR #67 在当前 Windows/Python 3.12 环境下**不能判定通过**：主阻塞是产品恢复记录写入对 Windows 长路径不健壮（20 项），另有测试侧 `Bohr` 缺失、Plotly 7 API 变化与 metadata 字段契约不符。所有失败均未被放宽或跳过；未改代码、未跑 `--fix`、未合并。在线开发需先处理长路径与主失败，再安排第二轮验收。
