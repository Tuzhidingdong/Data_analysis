$ErrorActionPreference='Continue'
$root='F:\cp2k practical\outputs\da_issue20_20261130'
$py="$root\venv003\Scripts\python.exe"
$env:TEMP='C:\t'; $env:TMP='C:\t'; $env:PYTHONDONTWRITEBYTECODE='1'
New-Item -ItemType Directory -Force C:\t,"$root\logs" | Out-Null

function Run-Cmd($label,$workdir,$arguments,$envPairs=@{}){
  Set-Location $workdir
  foreach($k in $envPairs.Keys){ Set-Item -Path "env:$k" -Value $envPairs[$k] }
  $text=(& $py @arguments 2>&1 | Out-String); $code=$LASTEXITCODE
  $text | Out-File -FilePath "$root\logs\$label.txt" -Encoding utf8
  "$label EXIT=$code"
  ($text -split "`n" | Select-Object -Last 18) -join "`n"
  foreach($k in $envPairs.Keys){ Remove-Item -Path "env:$k" -ErrorAction SilentlyContinue }
}

$da="$root\checkouts\da25"
$cp="$root\checkouts\cp57"
$cst="$root\checkouts\cst"

"=== DA PR25 FOCUSED ==="
Run-Cmd 'da_focused' $da @('-m','pytest','-q',
  'tests/test_register.py','tests/test_capabilities.py','tests/test_managed_handoff.py',
  'tests/test_evidence.py','tests/test_scientific_analysis.py','tests/test_hypothesis_discovery.py',
  'tests/test_excel.py','tests/test_figure_engine.py','tests/test_neware.py',
  'tests/test_dft_artifact_api.py','tests/test_dft_evidence.py','tests/test_md_pipeline_contract.py',
  'tests/test_pipeline_job_analysis_api.py','tests/test_cp2k_trajectory_format_contract.py',
  'tests/test_chem_scitoolkit_unified_pin.py')
"=== DA PR25 FULL ==="
Run-Cmd 'da_full' $da @('-m','pytest','-q')
"=== DA COMPILEALL ==="
Run-Cmd 'da_compileall' $da @('-m','compileall','-q','src')

"=== CP PR57 CONTRACT ==="
Run-Cmd 'cp_contract' $cp @('-m','pytest','-q','tests/integration/test_data_analysis_pr11_artifact_chain.py') @{PIPELINE_DATA_ANALYSIS_SOURCE_ROOT=''}
Run-Cmd 'cp_planning_e2e' $cp @('-m','pytest','-q','tests/test_scientific_planning_e2e.py')
Run-Cmd 'cp_source_preprocessor' $cp @('-m','pytest','-q','tests/test_source_preprocessor.py','tests/test_preprocessing_pipeline.py')
Run-Cmd 'cp_pipeline_e2e' $cp @('-m','pytest','-q','tests/test_project_pipeline_e2e.py')
Run-Cmd 'cp_task4b' $cp @('-m','pytest','-q','tests/scientific_planning/test_task4b_joint_e2e.py')
Run-Cmd 'cp_modelrecipe' $cp @('-m','pytest','-q','tests/scientific_planning/test_model_recipe_planner.py','tests/scientific_planning/test_project_model_flow.py')
"=== CP FULL ==="
Run-Cmd 'cp_full' $cp @('-m','pytest','-q')
"=== CP COMPILEALL ==="
Run-Cmd 'cp_compileall' $cp @('-m','compileall','-q','pipeline_contracts','tests','examples')

"=== CST REGRESSIONS ==="
Run-Cmd 'cst_full' $cst @('-m','pytest','-q','tests')
