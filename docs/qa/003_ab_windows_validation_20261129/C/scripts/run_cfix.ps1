$ErrorActionPreference='Continue'
$root='F:\cp2k practical\outputs\da_pr14_acceptance_20261129'
$src="$root\cfix_src"
$py="$root\venv\Scripts\python.exe"
$logs="$root\logs"
$env:TEMP='C:\t'; $env:TMP='C:\t'; $env:PYTHONDONTWRITEBYTECODE='1'; $env:PYTHONPATH="$src\src"
New-Item -ItemType Directory -Force C:\t,$logs | Out-Null
Set-Location $src
if(-not (Test-Path "$src\.git")){ git init -q; git -c user.name='Local Agent' -c user.email='local-agent@localhost' add -A; git -c user.name='Local Agent' -c user.email='local-agent@localhost' commit -q -m 'Local integrity baseline for upstream 18cc639 (API tarball, tree ae91517 verified)' }
"BASELINE_HEAD=$(git rev-parse HEAD)" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8
"STATUS_BEFORE=[$(git status --porcelain)]" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
"=== ENVIRONMENT (C-FIX) ===" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
"WINDOWS=$((Get-CimInstance Win32_OperatingSystem).Caption) build=$((Get-CimInstance Win32_OperatingSystem).BuildNumber)" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
"PYTHON=$(& $py --version 2>&1)" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
"PIP=$(& $py -m pip --version 2>&1)" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
"PYTEST=$(& $py -m pytest --version 2>&1)" | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
& $py -c "import importlib.metadata as m, importlib.util as u, numpy, scipy, ase, MDAnalysis; print('numpy',m.version('numpy'),numpy.__file__); print('scipy',m.version('scipy'),scipy.__file__); print('ase',m.version('ase'),ase.__file__); print('MDAnalysis',m.version('MDAnalysis'),MDAnalysis.__file__)" 2>&1 | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
& $py -c "from data_analysis.md_readers import md_reader_capabilities; import data_analysis, json; print('DATA_ANALYSIS_IMPORT='+data_analysis.__file__); print(json.dumps(md_reader_capabilities(),ensure_ascii=False))" 2>&1 | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
& $py -c "import importlib.metadata as m; d=m.distribution('chem-scitoolkit'); print('CST_VERSION='+d.version); print('CST_DIRECT_URL='+str(d.read_text('direct_url.json')))" 2>&1 | Out-File -FilePath "$logs\cfix_environment.txt" -Encoding utf8 -Append
Get-Content "$logs\cfix_environment.txt"

"=== COMMAND 1: python -m pytest -q -rs tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py ==="
$t=(& $py -m pytest -q -rs tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py 2>&1 | Out-String); $c=$LASTEXITCODE
$t | Out-File -FilePath "$logs\cfix_focused_pytest.txt" -Encoding utf8
"C1_EXIT=$c"
($t -split "`n" | Select-Object -Last 35) -join "`n"

"=== COMMAND 2: python -m compileall -q src tests ==="
$t2=(& $py -m compileall -q src tests 2>&1 | Out-String); $c2=$LASTEXITCODE
$t2 | Out-File -FilePath "$logs\cfix_compileall.txt" -Encoding utf8
"C2_EXIT=$c2"
$t2

"=== SUPPLEMENT: verbose per-node result ==="
$t3=(& $py -m pytest -v -rs tests/test_md_pipeline_contract.py tests/test_md_postprocessing.py 2>&1 | Out-String); $c3=$LASTEXITCODE
$t3 | Out-File -FilePath "$logs\cfix_verbose_nodes.txt" -Encoding utf8
"C3_EXIT=$c3"
($t3 -split "`n" | Where-Object { $_ -match 'PASSED|FAILED|SKIPPED|ERROR|passed|failed|error' } | Select-Object -Last 45) -join "`n"

"=== POST-TEST CLEANUP / STATUS ==="
Get-ChildItem -Path $src -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
if(Test-Path "$src\.pytest_cache"){ Remove-Item -Recurse -Force "$src\.pytest_cache" }
if(Test-Path "$src\src\scientific_data_analysis.egg-info"){ Remove-Item -Recurse -Force "$src\src\scientific_data_analysis.egg-info" }
"DATA_ANALYSIS_IMPORT=$(& $py -c 'import data_analysis; print(data_analysis.__file__)')"
"PYCACHE_LEFT=$((Get-ChildItem -Path $src -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue).Count)"
"PYTEST_CACHE_LEFT=$(Test-Path "$src\.pytest_cache")"
"HEAD_AFTER=$(git rev-parse HEAD)"
"STATUS_AFTER=[$(git status --porcelain)]"
