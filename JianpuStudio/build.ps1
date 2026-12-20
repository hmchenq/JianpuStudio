# 简谱工坊 JianpuStudio · 从源码重新打包 Windows 10/11 x64 便携版（onedir 单文件夹）
# 用法：在 PowerShell 中进入本目录后执行  .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venv = Join-Path $env:TEMP "jp_build\venv"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
    Write-Host "创建构建用虚拟环境：$venv"
    New-Item -ItemType Directory -Force -Path (Split-Path $venv) | Out-Null
    python -m venv $venv
}
$py = Join-Path $venv "Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")

& $py -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot "JianpuStudio.spec")
$dist = Join-Path $PSScriptRoot "dist\简谱工坊"
if (-not (Test-Path (Join-Path $dist "简谱工坊.exe"))) {
    throw "打包失败：未生成 dist\简谱工坊\简谱工坊.exe"
}

# 读取版本号，生成带版本的便携目录与压缩包
$verLine = Select-String -Path (Join-Path $PSScriptRoot "app\__init__.py") -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
$version = if ($verLine -and $verLine.Matches.Count -gt 0) { $verLine.Matches[0].Groups[1].Value } else { "dev" }
$projectRoot = Split-Path $PSScriptRoot -Parent
$outName = "简谱工坊-v$version-win10便携版"
$outDir = Join-Path $projectRoot $outName
if (Test-Path $outDir) { Remove-Item -LiteralPath $outDir -Recurse -Force }
Copy-Item -LiteralPath $dist -Destination $outDir -Recurse -Force

# 随包附带示例与说明
$examples = Join-Path $projectRoot "示例"
if (Test-Path $examples) {
    Copy-Item -LiteralPath $examples -Destination (Join-Path $outDir "示例") -Recurse -Force
}
$readme = Join-Path $projectRoot "README.md"
if (Test-Path $readme) {
    Copy-Item -LiteralPath $readme -Destination (Join-Path $outDir "README.md") -Force
}
# 开源许可与第三方组件 / 内置识图模型署名（Apache-2.0 合规随附）
foreach ($docName in @("LICENSE", "THIRD_PARTY_NOTICES.md")) {
    $docPath = Join-Path $projectRoot $docName
    if (Test-Path $docPath) {
        Copy-Item -LiteralPath $docPath -Destination (Join-Path $outDir $docName) -Force
    }
}
$licensesDir = Join-Path $projectRoot "licenses"
if (Test-Path $licensesDir) {
    $dstLic = Join-Path $outDir "licenses"
    if (Test-Path $dstLic) { Remove-Item -LiteralPath $dstLic -Recurse -Force }
    Copy-Item -LiteralPath $licensesDir -Destination $dstLic -Recurse -Force
}

# 预置一个干净的配置文件；删除后首次启动也会在 exe 同目录自动重新生成
$ini = Join-Path $outDir "JianpuStudio.ini"
[System.IO.File]::WriteAllText($ini, "[General]`r`napp\version=$version`r`n", (New-Object System.Text.UTF8Encoding($false)))

$zip = Join-Path $projectRoot ($outName + ".zip")
if (Test-Path $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path $outDir -DestinationPath $zip -CompressionLevel Optimal

Write-Host "打包完成："
Write-Host "  便携目录：$outDir"
Write-Host "  便携压缩包：$zip"