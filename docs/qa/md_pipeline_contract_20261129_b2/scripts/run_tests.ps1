$ErrorActionPreference='Continue'
$root='F:\cp2k practical\outputs\da_pr14_acceptance_20261129'
$py="$root\venv\Scripts\python.exe"
$src="$root\src"
$logs="$root\logs"
$env:TEMP='C:\t'; $env:TMP='C:\t'
New-Item -ItemType Directory -Force C:\t,$logs | Out-Null
Set-Location $src
# Remove pip-generated metadata directory so the source checkout is back to baseline.
$egg="$src\src\scientific_data_analysis.egg-info"
if(Test-Path $egg){ Remove-Item -Recurse -Force $egg; "REMOVED_GENERATED_EGG_INFO=$egg" }

$tests = @(
  @{ name='test_md_pipeline_contract'; file='tests/test_md_pipeline_contract.py' },
  @{ name='test_md_real_numerics'; file='tests/test_md_real_numerics.py' },
  @{ name='test_md_postprocessing'; file='tests/test_md_postprocessing.py' },
  @{ name='test_md_energy_semantics'; file='tests/test_md_energy_semantics.py' }
)
foreach($t in $tests){
  $a=@('-m','pytest',$t.file,'-q','-rs')
  "=== COMMAND: python $($a -join ' ') ==="
  $text=(& $py @a 2>&1 | Out-String); $code=$LASTEXITCODE
  $text | Out-File -FilePath "$logs\$($t.name).txt" -Encoding utf8
  "EXIT=$code"
  ($text -split "`n" | Select-Object -Last 18) -join "`n"
}
$a=@('-m','pytest','-q','-rs')
"=== COMMAND: python $($a -join ' ') ==="
$text=(& $py @a 2>&1 | Out-String); $code=$LASTEXITCODE
$text | Out-File -FilePath "$logs\pytest_full.txt" -Encoding utf8
"EXIT=$code"
($text -split "`n" | Select-Object -Last 40) -join "`n"
$a=@('-m','compileall','-q','src')
"=== COMMAND: python $($a -join ' ') ==="
$text=(& $py @a 2>&1 | Out-String); $code=$LASTEXITCODE
$text | Out-File -FilePath "$logs\compileall.txt" -Encoding utf8
"EXIT=$code"
$text
"=== POST-TEST GIT STATUS ==="
"HEAD=$(git rev-parse HEAD)"
"STATUS=[$(git status --porcelain)]"
