# Watcher CHAIN_DONE v35 -> tu no dense-sweep v35 (detached, mien nhiem ngat session)
# Dieu-hanh 07-08 ~02:00. Log: D:\AIM\outputs\dense_cache_v35\_watcher.log
$log = 'D:\AIM\outputs\dense_cache_v35\_watcher.log'
New-Item -ItemType Directory -Force 'D:\AIM\outputs\dense_cache_v35' | Out-Null
function WLog($m) { "[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $m | Out-File $log -Append -Encoding utf8 }
WLog 'watcher start — poll chain_v35.log moi 60s'
while ($true) {
    Start-Sleep -Seconds 60
    $tail = Get-Content 'D:\AIM\candidates\chain_v35.log' -Tail 3 -ErrorAction SilentlyContinue
    if ($tail -match 'CHAIN_DONE v35=ok') {
        $onnx = 'D:\AIM\candidates\agent_v35\best_v35_candidate.onnx'
        if ((Test-Path $onnx) -and ((Get-Item $onnx).Length -gt 44MB)) {
            WLog "CHAIN_DONE ok + onnx $([math]::Round((Get-Item $onnx).Length/1MB,1))MB — no dense sweep v35"
            $env:PYTHONUTF8 = '1'
            $p = Start-Process -FilePath 'D:\AIM\.venv\Scripts\python.exe' `
                -ArgumentList '"D:\AIM\tools\dense_sweep_cache.py" --onnx "D:\AIM\candidates\agent_v35\best_v35_candidate.onnx" --out-dir "D:\AIM\outputs\dense_cache_v35"' `
                -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput 'D:\AIM\outputs\dense_cache_v35\_launch_out.txt' `
                -RedirectStandardError 'D:\AIM\outputs\dense_cache_v35\_launch_err.txt'
            $p.PriorityClass = 'BelowNormal'
            WLog "dense sweep v35 PID $($p.Id) BelowNormal"
            break
        }
        elseif ($tail -match 'CHAIN_DONE') {
            WLog "CHAIN_DONE nhung onnx thieu/<44MB — DUNG, khong sweep (export hong?). Can nguoi xem."
            break
        }
    }
    if ($tail -match 'CHAIN_DONE v35=fail') { WLog 'CHAIN_DONE v35=fail — dung watcher, can nguoi xem'; break }
}
WLog 'watcher exit'
