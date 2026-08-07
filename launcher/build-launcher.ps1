$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$compiler = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'

if (-not (Test-Path -LiteralPath $compiler)) {
    throw 'Le compilateur .NET Framework de Windows est introuvable.'
}

& $compiler /nologo /target:winexe /optimize+ `
    /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
    "/out:$projectRoot\Karaoke Studio.exe" "$PSScriptRoot\Program.cs"

if ($LASTEXITCODE -ne 0) {
    throw "La compilation du lanceur a échoué avec le code $LASTEXITCODE."
}
