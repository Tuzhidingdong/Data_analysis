# Issue #54 收尾：PR #51 P1/P2 Pipeline Job 端到端 + 幂等重放

**结论：A、B 两条 Job 路径均 PASS，首跑与相同 idempotency key 重放证据完整。仅补缺口，未重跑整套 pytest，未重复真实数据解析/绘图。**

- 开工前重读 PR #51 HEAD = `873aa220581bcef9f0cda92fa31c96e02f5e6b6f`（与 Issue 给定一致，Draft 未合并）；API tarball 提取，**158/158 blob 与 commit tree 一致**。
- 完全隔离：独立目录、独立 venv（从既有 venv 完整复制）、两个独立 DA 项目根 `projects/p1`、`projects/p2`、独立输出根与 Job Record；不与其他 tester 共用 registry/analysis_runs/events/cache/lock/temp。
- 源目录只读：29/29 文件 SHA-256 与大小对比 Issue #26 接收记录无变化；未运行 CP2K/HPC/SSH/Slurm；未上传原始数据。
- 全部 Job Record / producer provenance 均为**tester-local 合成标识**，不是真实 Computation--pipeline Job Record，不代表调度或科学审批。

## 1. 环境

| 项目 | 实测 |
|---|---|
| OS | Windows-10-10.0.19044-SP0 |
| Python | 3.12.4 (Anaconda, MSC v.1929 64 bit) |
| pytest / numpy / ASE / Matplotlib | 9.2.0 / 2.5.5 / 3.30.0 / 3.11.2 |
| Pillow / openpyxl / jsonschema / ruff | 13.0.0 / 3.1.5 / 4.26.0 / 0.17.6 |
| Data_analysis (pipeline_api) | 0.1.0 |
| stdlib CP2K OUT reader | 1.0.1 |

导入确认 `data_analysis.*` 来自 `<QA_TREE>/src`，不是 venv 旧安装包。

## 2. 可复现命令与退出码

| 命令 | 退出码 |
|---|---|
| `curl … /pulls/51`（开跑前重读 head） | HTTP 200，head=`873aa220…` |
| `curl … /commits/873aa220…` → tree `a60dfe70…` → `/git/trees/...?recursive=1` | HTTP 200，158 blobs |
| `<PY> verify_tree.py` | 0（158/158） |
| `<PY> run_p1_job.py` | 0 |
| `<PY> run_p2_job.py` | 0（首次尝试因测试脚本遗漏 manifest `job_reference` 被产品正确阻断 `CROSS_JOB_ARTIFACT`，补齐后成功；见日志） |
| `<PY> verify_and_thumbs.py` / `extra_checks.py` / `final_checks.py` | 0 |

脚本通过 `data_analysis.pipeline_api.run_job_analysis(request, project_root=...)` 实际调用 Job 路径；请求体按仓库 `tests/test_pipeline_job_analysis_api.py` 的契约构造（含完整 Job Artifact Manifest SHA、producer provenance、output policy）。

## 3. A. P1 SCF 收敛图 Pipeline Job：**PASS**

- Job `JOBREC-LOCAL-P1-SCF`，idempotency key `idem-local-p1-scf`，backend `local-tester`（tester-local 合成）。
- 输入：`slurm-11561824.out` → `ART-MNG-4A44F491CE9543F97345`，SHA `f8103855af5fec7b9622cbb53e161ee728b05f68e0473950223b930284f3f110`，外部只读引用。
- `selected_input_artifact_ids=[ART-MNG-4A44F491CE9543F97345]`；Job 输出 scope 含 2 个派生 Artifact（JSON+PNG）+ Evidence。
- 首跑 `status=completed`，`analysis_run_id=RUN-DFT-7139FEB06F99F817`；重放 `status=completed`，**同一 Run ID**，`idempotent_reuse=true`，同名派生产物集合完全相同。
- 副作用计数：首跑前 29 Artifacts / 0 events / 0 runs → 首跑后 32 / 4 / 1 → 重放后 **仍是 32 / 4 / 1**（无重复注册）。
- 派生：
  - `ART-BE69FD356F0A46B3` / `c887f82b0a80767b4f4951dd8d71ec42487474200c5f9817c3e8c75f75fae032`（`scf_records.json`，父=`ART-MNG-4A44F491CE9543F97345`）
  - `ART-F9EACC5E24944357` / `914043079132993aa8105400e69f2f72163f9f8f9f345ff6f05957df75f48680`（PNG，父同上）
  - `ART-7869AF037F8C4D05` / `8f552c0e6588c81e7438a812ef6ec5997ed01ec3a84b4ef04834779afab83a61`（Evidence，父含源 Artifact + 两个派生）
- Analysis Run `RUN-DFT-7139FEB06F99F817`，Evidence `EV-014981d9c5d79778`，append-only 事件 4 条（时间戳 + 类型 + 主体已在 `p1_verification.json` 记录；events 文件本身无 `event_id` 字段）。
- 源事实核对：543 行；25 条 SCF 表行（157–181）；convergence marker 183；FORCE_EVAL 能量行 291 `hartree -2309.780261651846558`；segment `run-001-scf-001`，`converged`，25 reported steps；SCF 表单位 `a.u.`（`cp2k_scf_table_atomic_units`）；所有 25 条 Change 的 `energy_change_source=cp2k_change_column`，无相邻能量推算；`missing_fields=[]`、`warnings=[]`。
- Job scope 中 `request_fingerprint=546b44084ed134395ddd371bd12b9c43d6a33f3d6d761bf03969f0dc20c1cc30`，每个派生 Artifact 的 `provenance.pipeline_job_analysis.job_record_id` 与 scope 一致。

## 4. B. P2 Cube 切片 Pipeline Job：**PASS**

- 独立根 `projects/p2`。设置步骤：先用 `dft.cube.read` Job（tester-local）在同一根中由好 Cube 生成文件型 volume + metadata Artifact；**被测 Job 是随后独立的 `dft.cube.slice.plot` Job**，输入为已登记的 NPY + geometry/field metadata Artifact，不以 read Job 结果替代 slice Job。
- Job `JOBREC-LOCAL-P2-CUBE-SLICE`，idempotency key `idem-local-p2-slice`，backend `local-tester`（合成）。
- 输入：`ART-2BEB129C48C74E84`（`dft_cube_volume_npy`，role `volumetric_field`）与 `ART-C9FD71F531DD41A1`（`dft_cube_volume_metadata`，role `volumetric_metadata`）。
- 首跑 `status=completed`，`analysis_run_id=RUN-DFT-301E5AADA5713681`；重放同一 Run ID，`idempotent_reuse=true`，派生集合相同。
- 副作用计数：切片前 32 Artifacts / 4 events → 首跑后 38 / 11 → 重放后 **仍是 38 / 11**（无重复）。
- 派生输出全部具备：
  - `ART-5246211561784BD9` / `8e3a775cc90d7cd71a31b9a7435f1b0de90c4cd269bf526b8a976212be9d4d57`（PNG）
  - `ART-1D444564E26146CE` / `2224bab51aa8…`（TIFF）
  - `ART-1E393B40B9FB45F3` / `2e78627af4fb…`（SVG）
  - `ART-EDC29118098449B2` / `14af0f9fc222…`（slice metadata）
  - `ART-22FD497C0C9B4CC8` / `291e8ec9037d…`（figure preflight report）
  - `ART-96051AD0761746E7` / `eaf02c57808732e28d2343c2dbb7d540411a43ec6d16a7e4df299385dad82767`（Evidence）
  - 每个的 `parent_artifact_ids` 包含源 Cube Artifact `ART-MNG-A2A788BE0EBE9A93AB91` 与两个 Job 输入；`provenance.pipeline_job_analysis.job_record_id` 与 scope 一致。
- Analysis Run `RUN-DFT-301E5AADA5713681`，Evidence `EV-2dd22b2fa43be7c0`，append-only 事件 11 条（累计，含 read Job 的 4 条）。
- 真实数组事实：shape `[63,63,135]`，dtype `float64`，finite/voxel count **535,815**（535,185 为数字转置误记），origin `[0,0,0]`，voxel vectors `[[0.16310405819440824,0,0],[-0.08155202909720412,0.141252214461385,0],[0,0,0.16416294179274651]]`，`data_axis_order=['X','Y','Z']`，source unit `bohr` → normalized `angstrom`（`standard_cube_bohr_convention`），parsed composition `Cu:48`。
- 切片：轴 `Z`，index **67**，plane normal Z，物理坐标 **10.998917100114017 Å**，shape `[63,63]`，slice 数值 min `-2.2945e-08` / max `1.5469e-08` / mean `-4.247541439153438e-09`；与直接对 NPY `values[:,:,67]` 重算一致。
- 字段身份：volume metadata 中 `role/name/unit=unknown`、`identity_basis=unknown`，warning 明示 Cube 语法不能判定标量场类型；未从文件名推断字段含义。外部样品标签与 parsed composition 分离记录。
- Job scope `request_fingerprint=a1878a34fcb25acc6bddce7575bece74f4868e7202c3fb84e86990f9fc565283`。

## 5. 首次阻断与最小复现（tester 脚本问题，非产品）

第一次 slice Job 返回 `blocked/CROSS_JOB_ARTIFACT`：`ART-2BEB129C48C74E84 does not carry the exact Job reference`。原因：tester 构造的 `job_artifacts` 成员缺少每个成员必须携带的精确 `job_reference`（`pipeline_api.py:100-101` 校验）。补齐该字段后同一项目根再次首跑即成功，证明产品校验正确、无产品缺陷。完整阻断响应与修正后请求均在 `logs/`。

## 6. 缩略图与证据

`thumbnails/p1_scf.png`（SCF 双栏曲线）与 `thumbnails/p2_cube_slice.png`（标量场切片）为生成图的脱敏缩略图，不含原始数据。完整命令、请求体、响应、逐 Artifact SHA/父链、scope、事件、源事实与数组统计均在同目录 JSON/日志中。

## 7. 边界

- 未改源码/测试/schema/Registry/workflow 或集成分支；未重跑完整 pytest；未重复 Cube 数组解析或已完成的绘图；未放宽任何断言。
- 未访问 CP2K/HPC/SSH/Slurm；未上传原始文件；源目录只读且内容未变。
- 结论仅证明 Job 路径、scope 与幂等重放可核查；不代表科学 QC 或审批（Evidence 中 `qc.status=not_assessed`）。
- 同步到 Issue #30：本次只补 #54 的两条 Job 路径，不改变 #30 的既有 P0 BLOCKED / P1 PASS / P2 PASS_WITH_WARNINGS 结论。
