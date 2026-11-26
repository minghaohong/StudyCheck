$ErrorActionPreference = 'Continue'
$out = 'D:/Dev/StudyCheck/Muse改动/m9_search_r2.txt'
function W($s) { $s | Out-File -FilePath $out -Append -Encoding utf8 }
if (Test-Path $out) { Remove-Item $out -Force }
W "=== M9 round2 patch re-search 2026-11-26 evening ==="
W ("time: " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
W ""
W "--- 1. repo *.patch tracked ---"
Set-Location D:/Dev/StudyCheck
git ls-files | Select-String -Pattern '\.patch$' | ForEach-Object { W $_.Line }
W "(end tracked patch)"
W "--- 2. repo working tree *.patch (git ls-files --others + tracked, recursive via git) ---"
Get-ChildItem -Recurse -File -Filter *.patch -ErrorAction SilentlyContinue | ForEach-Object { W $_.FullName }
W "(end repo patch)"
W "--- 3. collect_patch.py anywhere under D:/Dev/StudyCheck ---"
Get-ChildItem -Recurse -File -Filter collect_patch.py -ErrorAction SilentlyContinue | ForEach-Object { W $_.FullName }
W "(end collect_patch)"
W "--- 4. K*_MDS_*.zip under D:/Dev/StudyCheck ---"
Get-ChildItem -Recurse -File -Filter 'K*_MDS_*.zip' -ErrorAction SilentlyContinue | ForEach-Object { W $_.FullName }
W "(end K zip)"
W "--- 5. *.patch under D:/Dev (whole D Dev tree) ---"
Get-ChildItem -Path D:/Dev -Recurse -File -Filter *.patch -ErrorAction SilentlyContinue | ForEach-Object { W $_.FullName }
W "(end D Dev patch)"
W "--- 6. K*_MDS_*.zip under D:/Dev ---"
Get-ChildItem -Path D:/Dev -Recurse -File -Filter 'K*_MDS_*.zip' -ErrorAction SilentlyContinue | ForEach-Object { W $_.FullName }
W "(end D Dev K zip)"
W "--- 7. 20261125 taskbook dir listing ---"
Get-ChildItem -Recurse -File 'D:/Dev/StudyCheck/文件库/板块交付/20261125_任务书' -ErrorAction SilentlyContinue | ForEach-Object { W ($_.LastWriteTime.ToString('yyyy-MM-dd HH:mm') + ' ' + $_.FullName) }
W "(end taskbook dir)"
W "--- 8. files modified 2026-11-26 under 文件库 (top-level recursive, last 200) ---"
Get-ChildItem -Path 'D:/Dev/StudyCheck/文件库' -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -ge (Get-Date '2026-11-26 15:15') } | Sort-Object LastWriteTime | ForEach-Object { W ($_.LastWriteTime.ToString('HH:mm') + ' ' + $_.FullName) }
W "(end recent files)"
W "--- 9. Desktop/Downloads/Documents *.patch / K*_MDS_*.zip ---"
foreach ($d in @('C:/Users/hong2/Desktop','C:/Users/hong2/Downloads','C:/Users/hong2/Documents')) {
  Get-ChildItem -Path $d -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*.patch' -or $_.Name -like 'K*_MDS_*.zip' } | ForEach-Object { W $_.FullName }
}
W "(end user dirs)"
W "--- 10. any *.zip modified today under D:/Dev/StudyCheck ---"
Get-ChildItem -Path 'D:/Dev/StudyCheck' -Recurse -File -Filter *.zip -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -ge (Get-Date '2026-11-26 15:15') } | ForEach-Object { W ($_.LastWriteTime.ToString('HH:mm') + ' ' + $_.FullName) }
W "(end recent zips)"
W "=== DONE ==="
