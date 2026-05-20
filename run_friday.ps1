$ErrorActionPreference = "Stop"

Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONDONTWRITEBYTECODE = "1"

& py -3.10 "main.py"
