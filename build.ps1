param([string]$Python)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskPython = $Python
if (-not $taskPython) {
    $taskPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
}
if (-not (Test-Path -LiteralPath $taskPython -PathType Leaf)) {
    throw 'Python environment is missing. See docs/DEVELOPMENT.md for setup.'
}
$env:MPLBACKEND = 'TkAgg'
$printBackends = @(
    '--hidden-import', 'matplotlib.backends.backend_pdf',
    '--hidden-import', 'matplotlib.backends.backend_svg',
    '--hidden-import', 'matplotlib.backends.backend_ps',
    '--hidden-import', 'matplotlib.backends.backend_pgf'
)
& $taskPython -m tools.ci.bundle_docs
if ($LASTEXITCODE -ne 0) { throw 'Manual staging failed' }
& $taskPython -m PyInstaller --noconfirm --onedir --windowed --name RocketFlightSimulator --exclude-module torch --exclude-module tensorflow --exclude-module pandas --exclude-module IPython --exclude-module pytest --exclude-module sympy --exclude-module numba --exclude-module cv2 --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide2 --exclude-module PySide6 @printBackends --add-data 'examples;examples' --collect-data jsonschema_specifications --add-data 'build/user-manual/docs;docs' --add-data 'build/user-manual/README.md;.' --add-data 'LICENSE;.' --add-data 'CHANGELOG.md;.' --add-data 'THIRD_PARTY_NOTICES.md;.' --add-data 'rocket/assets;rocket/assets' app.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
Copy-Item -LiteralPath 'tools/PlatformCheck.cmd' -Destination 'dist/RocketFlightSimulator' -Force
Copy-Item -LiteralPath 'build/user-manual/README.md' -Destination 'dist/RocketFlightSimulator/使用说明.md' -Force
Copy-Item -LiteralPath 'build/user-manual/docs' -Destination 'dist/RocketFlightSimulator' -Recurse -Force
Copy-Item -LiteralPath 'examples' -Destination 'dist/RocketFlightSimulator' -Recurse -Force
Copy-Item -LiteralPath @('LICENSE', 'CHANGELOG.md', 'THIRD_PARTY_NOTICES.md') -Destination 'dist/RocketFlightSimulator' -Force
New-Item -ItemType Directory -Path 'dist/RocketFlightSimulator/rocket/assets' -Force | Out-Null
Copy-Item -LiteralPath 'rocket/assets/flight-card.schema.json' -Destination 'dist/RocketFlightSimulator/rocket/assets' -Force
