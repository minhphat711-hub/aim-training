# sync_skills_plugin.ps1 - dong bo SKILL.md tu repo (D:\AIM\skills\<name>\SKILL.md, nguon
# chan ly) sang ban plugin materialized ma session Claude that su nap luc invoke skill.
# GOC BENH (07-09): plugin dong bang 06-28 trong khi repo nang nao 07-04..07-09 -> moi phien
# giang bang skill CU (5 skill loi drift: aim-coach-read/aim-error-transfer/aimlab-vod-fuse/
# flick-path/yolo-dx). Chay script nay SAU MOI lan sua skills/*/SKILL.md.
# ponytail: chi sync SKILL.md (scripts luon goi bang duong dan tuyet doi D:\AIM nen khong drift).
$repo = "D:\AIM\skills"
$roots = Get-ChildItem "C:\Users\Phat\AppData\Roaming\Claude\local-agent-mode-sessions\skills-plugin\*\*\skills" -Directory -ErrorAction SilentlyContinue
if (-not $roots) { Write-Output "[WARN] khong thay skills-plugin dir nao - plugin chua materialize?"; exit 0 }
$n = 0
foreach ($root in $roots) {
    foreach ($d in Get-ChildItem $root.FullName -Directory) {
        $src = Join-Path $repo "$($d.Name)\SKILL.md"
        $dst = Join-Path $d.FullName "SKILL.md"
        if ((Test-Path $src) -and (Test-Path $dst)) {
            $sh = (Get-FileHash $src -Algorithm MD5).Hash
            $dh = (Get-FileHash $dst -Algorithm MD5).Hash
            if ($sh -ne $dh) { Copy-Item $src $dst -Force; Write-Output "SYNC $($d.Name)  ($($root.FullName))"; $n++ }
        }
    }
}
Write-Output "DONE - $n file dong bo."
