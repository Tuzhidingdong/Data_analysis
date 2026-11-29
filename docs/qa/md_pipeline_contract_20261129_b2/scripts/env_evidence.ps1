$ErrorActionPreference='Continue'
$root='F:\cp2k practical\outputs\da_pr14_acceptance_20261129'
$py="$root\venv\Scripts\python.exe"
$src="$root\src"
$logs="$root\logs"
New-Item -ItemType Directory -Force $logs | Out-Null
Set-Location $src
"=== ENVIRONMENT ===" | Tee-Object -FilePath "$logs\environment.txt" -Append
"DATE=$(Get-Date -Format o)" | Tee-Object -FilePath "$logs\environment.txt" -Append
"WINDOWS=$((Get-CimInstance Win32_OperatingSystem).Caption) build=$((Get-CimInstance Win32_OperatingSystem).BuildNumber)" | Tee-Object -FilePath "$logs\environment.txt" -Append
"PYTHON=$(& $py --version 2>&1)" | Tee-Object -FilePath "$logs\environment.txt" -Append
"PIP=$(& $py -m pip --version 2>&1)" | Tee-Object -FilePath "$logs\environment.txt" -Append
"GIT=$(git --version)" | Tee-Object -FilePath "$logs\environment.txt" -Append
"HEAD_BEFORE=$(git rev-parse HEAD)" | Tee-Object -FilePath "$logs\environment.txt" -Append
"STATUS_BEFORE=[$(git status --porcelain)]" | Tee-Object -FilePath "$logs\environment.txt" -Append
"PYPROJECT_EXTRAS_MD_CST_PIN=9fdc9d8010b854fd0a79daf912738150d4044f05" | Tee-Object -FilePath "$logs\environment.txt" -Append
"=== VERSIONS ===" | Tee-Object -FilePath "$logs\environment.txt" -Append
& $py -c "import importlib.metadata as m; print('ASE=',m.version('ase')); print('MDAnalysis=',m.version('MDAnalysis')); print('chem-scitoolkit=',m.version('chem-scitoolkit'))" 2>&1 | Tee-Object -FilePath "$logs\environment.txt" -Append
"=== CAPABILITIES ===" | Tee-Object -FilePath "$logs\environment.txt" -Append
& $py -c "from data_analysis.md_readers import md_reader_capabilities; print(md_reader_capabilities())" 2>&1 | Tee-Object -FilePath "$logs\environment.txt" -Append
"=== INSTALLED CST PEP 610 ===" | Tee-Object -FilePath "$logs\environment.txt" -Append
& $py -c "import importlib.metadata as m; d=m.distribution('chem-scitoolkit'); print('dist_location=',d.locate_file('')); print('direct_url=',d.read_text('direct_url.json'))" 2>&1 | Tee-Object -FilePath "$logs\environment.txt" -Append
