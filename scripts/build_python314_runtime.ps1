[CmdletBinding()]
param([string]$PythonVersion = "3.14.11")

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Cpy = Join-Path $Root "cpy"
$Temp = Join-Path $env:RUNNER_TEMP "ltmao-python314"
$Site = Join-Path $Cpy "Lib\site-packages"

function Run([string]$Exe, [string[]]$CmdArgs, [string]$Cwd = $Root) {
    Push-Location $Cwd
    try {
        Write-Host "> $Exe $($CmdArgs -join ' ')"
        & $Exe @CmdArgs
        if ($LASTEXITCODE -ne 0) { throw "Command failed with exit code $LASTEXITCODE." }
    } finally { Pop-Location }
}

function Find-7Zip {
    $cmd = Get-Command "7z.exe" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $sevenZipDir = Join-Path $env:ProgramFiles "7-Zip"
    $path = Join-Path $sevenZipDir "7z.exe"
    if (Test-Path $path) { return $path }
    throw "7-Zip is required to extract the Autodesk FBX SDK installers."
}

function Expand-Installer([string]$Path, [string]$Destination) {
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    Run (Find-7Zip) @("x", $Path, "-o$Destination", "-y") $Destination
}

function Trim-PackageToBaselineManifest([string]$PackageName) {
    $PackageDirectory = Join-Path $Site $PackageName
    $BaselineDirectory = Join-Path $Root "baseline\cpy\Lib\site-packages\$PackageName"

    if (-not (Test-Path $PackageDirectory -PathType Container)) {
        throw "Installed runtime package is missing: $PackageDirectory"
    }
    if (-not (Test-Path $BaselineDirectory -PathType Container)) {
        throw "The nxt runtime manifest is missing: $BaselineDirectory"
    }

    $allowed = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $baselineFiles = @(Get-ChildItem -LiteralPath $BaselineDirectory -File -Recurse -Force)
    if ($baselineFiles.Count -eq 0) {
        throw "The nxt runtime manifest contains no files: $BaselineDirectory"
    }

    foreach ($file in $baselineFiles) {
        $relative = $file.FullName.Substring($BaselineDirectory.Length).TrimStart([char]92, [char]47)
        [void]$allowed.Add($relative)
        $candidate = Join-Path $PackageDirectory $relative
        if (-not (Test-Path $candidate -PathType Leaf)) {
            throw "Required $PackageName runtime file is missing in the new wheel: $relative"
        }
    }

    $beforeBytes = (Get-ChildItem -LiteralPath $PackageDirectory -File -Recurse -Force |
        Measure-Object -Property Length -Sum).Sum
    if ($null -eq $beforeBytes) { $beforeBytes = 0 }

    foreach ($file in Get-ChildItem -LiteralPath $PackageDirectory -File -Recurse -Force) {
        $relative = $file.FullName.Substring($PackageDirectory.Length).TrimStart([char]92, [char]47)
        if (-not $allowed.Contains($relative)) {
            Remove-Item -LiteralPath $file.FullName -Force
        }
    }

    $directories = @(Get-ChildItem -LiteralPath $PackageDirectory -Directory -Recurse -Force |
        Sort-Object { $_.FullName.Length } -Descending)
    foreach ($directory in $directories) {
        if (-not (Get-ChildItem -LiteralPath $directory.FullName -Force | Select-Object -First 1)) {
            Remove-Item -LiteralPath $directory.FullName -Force
        }
    }

    $afterFiles = @(Get-ChildItem -LiteralPath $PackageDirectory -File -Recurse -Force)
    $afterBytes = ($afterFiles | Measure-Object -Property Length -Sum).Sum
    if ($null -eq $afterBytes) { $afterBytes = 0 }

    Write-Host ("Trimmed {0}: {1} files / {2:N1} MiB -> {3} files / {4:N1} MiB using the working nxt runtime manifest." -f
        $PackageName, $baselineFiles.Count, ($beforeBytes / 1MB), $afterFiles.Count, ($afterBytes / 1MB))
}

Write-Host "Downloading CPython $PythonVersion embeddable x64 distribution..."
if (Test-Path $Temp) { Remove-Item $Temp -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Temp | Out-Null
$runtimeZip = Join-Path $Temp "python-embed.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" -OutFile $runtimeZip
if (Test-Path $Cpy) { Remove-Item $Cpy -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Cpy | Out-Null
Expand-Archive -LiteralPath $runtimeZip -DestinationPath $Cpy -Force
if (-not (Test-Path (Join-Path $Cpy "python314.dll"))) { throw "CPython 3.14 DLL missing from embed archive." }

$pth = @(
    "python314.zip",
    ".",
    "..\src",
    "Lib\site-packages",
    "Lib\site-packages\win32",
    "Lib\site-packages\win32\lib",
    "Lib\site-packages\pywin32_system32"
) -join [Environment]::NewLine
Set-Content -LiteralPath (Join-Path $Cpy "python314._pth") -Value ($pth + [Environment]::NewLine) -Encoding ASCII

$buildPython = (Get-Command "python.exe" -ErrorAction Stop).Source
$buildVersion = & $buildPython -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
if ($LASTEXITCODE -ne 0 -or -not $buildVersion.StartsWith("3.14.")) {
    throw "Build interpreter must be CPython 3.14; found $buildVersion."
}
Run $buildPython @("-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel", "sip==6.6.2")
Run $buildPython @("-m", "pip", "install", "--disable-pip-version-check", "--no-compile", "--only-binary=:all:", "--target", $Site, "-r", (Join-Path $Root "requirements-python314-runtime.txt"))
# The PySide6 meta wheel supplies the package metadata and top-level
# initializer only. Install it without dependencies: Essentials plus
# shiboken6 above provide every Qt module LtMAO imports, without Addons.
Run $buildPython @("-m", "pip", "install", "--no-deps", "--no-compile", "--target", $Site, "PySide6==6.10.3")

# Keep only the Qt/Shiboken runtime files already used by nxt. The Essentials
# wheel now ships editor tools, QML modules, stubs, headers, translations and
# other development payloads that LtMAO does not load. Reusing the known-good
# runtime manifest also avoids guessing which Qt plugins can be removed.
$baselineSite = Join-Path $Root "baseline\cpy\Lib\site-packages"
Trim-PackageToBaselineManifest "PySide6"
Trim-PackageToBaselineManifest "shiboken6"

# Keep the exact working PyWin32 runtime surface from nxt. The newer wheel
# includes additional demos, headers, alternate COM extensions, and IDE tools;
# preserving the old package manifests removes only files that LtMAO did not
# ship or rely on before the Python ABI migration.
Trim-PackageToBaselineManifest "win32"
Trim-PackageToBaselineManifest "win32com"
Trim-PackageToBaselineManifest "win32comext"

# These optional PyWin32 wheel components are absent from the working nxt
# runtime. LtMAO uses win32, win32com, and win32comext only.
foreach ($OptionalPackage in @("pythonwin", "adodbapi", "isapi", "bin")) {
    $OptionalPath = Join-Path $Site $OptionalPackage
    if (Test-Path $OptionalPath) {
        Remove-Item -LiteralPath $OptionalPath -Recurse -Force
    }
}
$PyWin32Help = Join-Path $Site "PyWin32.chm"
if (Test-Path $PyWin32Help -PathType Leaf) {
    Remove-Item -LiteralPath $PyWin32Help -Force
}

Write-Host "Building PortAudio 19.7.0 (MME, DirectSound, WASAPI, WDM-KS)..."
$paZip = Join-Path $Temp "portaudio.zip"
$paSourceRoot = Join-Path $Temp "portaudio-source"
$paBuild = Join-Path $Temp "portaudio-build"
$paInstall = Join-Path $Temp "portaudio-install"
Invoke-WebRequest "https://github.com/PortAudio/portaudio/archive/refs/tags/v19.7.0.zip" -OutFile $paZip
Expand-Archive -LiteralPath $paZip -DestinationPath $paSourceRoot -Force
$paSource = Get-ChildItem $paSourceRoot -Directory | Select-Object -First 1
if (-not $paSource) { throw "PortAudio source archive extraction failed." }
Run "cmake" @(
    "-S", $paSource.FullName, "-B", $paBuild,
    "-G", "NMake Makefiles", "-DCMAKE_BUILD_TYPE=Release",
    "-DPA_BUILD_SHARED=ON", "-DPA_BUILD_STATIC=OFF",
    "-DPA_LIBNAME_ADD_SUFFIX=OFF", "-DPA_USE_ASIO=OFF",
    "-DPA_USE_DS=ON", "-DPA_USE_WMME=ON",
    "-DPA_USE_WASAPI=ON", "-DPA_USE_WDMKS=ON",
    "-DPA_BUILD_TESTS=OFF", "-DPA_BUILD_EXAMPLES=OFF",
    "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
    "-DCMAKE_INSTALL_PREFIX=$paInstall"
)
Run "cmake" @("--build", $paBuild)
Run "cmake" @("--install", $paBuild)
$paDll = Join-Path $paInstall "bin\portaudio.dll"
$paLib = Join-Path $paInstall "lib\portaudio.lib"
$paHeader = Join-Path $paInstall "include\portaudio.h"
foreach ($item in @($paDll, $paLib, $paHeader)) {
    if (-not (Test-Path $item)) { throw "PortAudio output missing: $item" }
}
Copy-Item $paDll $Cpy -Force

Write-Host "Building PyAudio 0.2.14 for CPython 3.14..."
$oldInclude = $env:INCLUDE
$oldLib = $env:LIB
$oldVcpkgPath = $env:VCPKG_PATH
try {
    $env:INCLUDE = if ($oldInclude) { "$oldInclude;$($paInstall)\include" } else { "$($paInstall)\include" }
    $env:LIB = if ($oldLib) { "$oldLib;$($paInstall)\lib" } else { "$($paInstall)\lib" }
    # PyAudio 0.2.14's Windows setup.py only links against portaudio.lib
    # when VCPKG_PATH is supplied; point it at the matching PortAudio build.
    $env:VCPKG_PATH = $paInstall
    $paWheels = Join-Path $Temp "pyaudio-wheels"
    New-Item -ItemType Directory -Force -Path $paWheels | Out-Null
    Run $buildPython @("-m", "pip", "wheel", "--disable-pip-version-check", "--no-deps", "--no-build-isolation", "--no-binary=:all:", "--wheel-dir", $paWheels, "PyAudio==0.2.14")
    $paWheel = Get-ChildItem $paWheels -Filter "PyAudio-*.whl" | Select-Object -First 1
    if (-not $paWheel) { throw "PyAudio wheel build failed." }
    Run $buildPython @("-m", "pip", "install", "--no-deps", "--no-compile", "--target", $Site, $paWheel.FullName)
} finally {
    $env:INCLUDE = $oldInclude
    $env:LIB = $oldLib
    $env:VCPKG_PATH = $oldVcpkgPath
}

Write-Host "Extracting Autodesk FBX SDK and Python binding sources..."
$fbxTemp = Join-Path $Temp "fbx"
$sdkInstaller = Join-Path $Temp "fbxsdk-2020.3.4.exe"
$bindingInstaller = Join-Path $Temp "fbx-python-bindings-2020.3.4.exe"
$sdkExtract = Join-Path $fbxTemp "sdk"
$bindingExtract = Join-Path $fbxTemp "bindings"
New-Item -ItemType Directory -Force -Path $fbxTemp | Out-Null
Invoke-WebRequest "https://damassets.autodesk.net/content/dam/autodesk/www/adn/fbx/2020-3-4/fbx202034_fbxsdk_vs2022_win.exe" -OutFile $sdkInstaller
Invoke-WebRequest "https://damassets.autodesk.net/content/dam/autodesk/www/adn/fbx/2020-3-4/fbx202034_fbxpythonbindings_win.exe" -OutFile $bindingInstaller
Expand-Installer $sdkInstaller $sdkExtract
Expand-Installer $bindingInstaller $bindingExtract
$sdkHeader = Get-ChildItem $sdkExtract -Filter "fbxsdk.h" -File -Recurse | Select-Object -First 1
if (-not $sdkHeader) { throw "Autodesk FBX SDK header fbxsdk.h was not found." }
$sdkHome = $sdkHeader.Directory.Parent.FullName
$projectFile = Get-ChildItem $bindingExtract -Filter "pyproject.toml" -File -Recurse |
    Where-Object { (Get-Content $_.FullName -Raw) -match "sipbuild" } |
    Select-Object -First 1
if (-not $projectFile) { throw "FBX Python binding source with SIP 6 pyproject.toml was not found." }
$bindingSource = $projectFile.Directory.FullName

$pythonInclude = & $buildPython -c "import sysconfig; print(sysconfig.get_path('include'))"
$pythonLibDir = & $buildPython -c "import sysconfig, pathlib, sys; p=pathlib.Path(sysconfig.get_config_var('LIBDIR') or ''); print(p if p.is_dir() else pathlib.Path(sys.executable).parent / 'libs')"
$pythonLib = Join-Path $pythonLibDir "python314.lib"
if (-not (Test-Path (Join-Path $pythonInclude "Python.h")) -or -not (Test-Path $pythonLib)) {
    throw "Python 3.14 development headers or python314.lib were not found."
}
$oldInclude = $env:INCLUDE
$oldLib = $env:LIB
$oldSdk = $env:FBXSDK_ROOT
$oldCompiler = $env:FBXSDK_COMPILER
try {
    $env:INCLUDE = if ($oldInclude) { "$oldInclude;$pythonInclude;$($sdkHeader.Directory.FullName)" } else { "$pythonInclude;$($sdkHeader.Directory.FullName)" }
    $env:LIB = if ($oldLib) { "$oldLib;$pythonLibDir" } else { "$pythonLibDir" }
    $env:FBXSDK_ROOT = $sdkHome
    $env:FBXSDK_COMPILER = "vs2022"
    Run $buildPython @("-m", "sipbuild.tools.wheel") $bindingSource
} finally {
    $env:INCLUDE = $oldInclude
    $env:LIB = $oldLib
    $env:FBXSDK_ROOT = $oldSdk
    $env:FBXSDK_COMPILER = $oldCompiler
}
$fbxWheel = Get-ChildItem $bindingSource -Filter "fbx-*.whl" -File -Recurse |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $fbxWheel) { throw "Autodesk FBX Python binding wheel build produced no wheel." }
Run $buildPython @("-m", "pip", "install", "--no-deps", "--no-compile", "--target", $Site, $fbxWheel.FullName)

# Blender embeds its own Python interpreter. Keep its ABI-specific FBX
# extensions outside cpy so the bundled LtMAO runtime remains CPython 3.14-only.
# Blender 5.0 uses Python 3.11; Blender 5.1+ uses Python 3.13.
$baselineSite = Join-Path $Root "baseline\cpy\Lib\site-packages"
$hostFbxBindings = Join-Path $Root "res\tools\lemon3d\fbx_bindings"
$hostBindingTargets = @{
    "cp311" = "blender-5.0"
    "cp313" = "blender-5.1"
}
foreach ($abi in @("cp311", "cp313")) {
    $legacyFbx = Join-Path $baselineSite "fbx.$abi-win_amd64.pyd"
    if (-not (Test-Path $legacyFbx -PathType Leaf)) {
        throw "Blender-compatible FBX extension is missing from the nxt baseline: $legacyFbx"
    }
    $destination = Join-Path $hostFbxBindings $hostBindingTargets[$abi]
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    Copy-Item $legacyFbx (Join-Path $destination (Split-Path $legacyFbx -Leaf)) -Force
    Write-Host "Preserved $abi Autodesk FBX binding under res/tools for $($hostBindingTargets[$abi])."
}

Write-Host "Rejecting non-3.14 ABI files from the bundled CPython runtime..."
$stale = Get-ChildItem $Cpy -File -Recurse | Where-Object {
    $_.Name -match "python313|cp311|cp313|pythoncom313|pywintypes313"
}
if ($stale) { throw ("Python 3.13 files remain:" + [Environment]::NewLine + (($stale | ForEach-Object FullName) -join [Environment]::NewLine)) }
$required = @(
    "python314.dll", "python314.zip", "python314._pth", "python.exe", "pythonw.exe",
    "portaudio.dll", "Lib\site-packages\PySide6\Qt6Core.dll",
    "Lib\site-packages\PySide6\Qt6Svg.dll"
)
foreach ($relative in $required) {
    if (-not (Test-Path (Join-Path $Cpy $relative))) { throw "Required runtime file is missing: cpy\$relative" }
}

$env:PYTHONUTF8 = "1"
$env:QT_QPA_PLATFORM = "offscreen"
Run (Join-Path $Cpy "python.exe") @((Join-Path $Root "scripts\verify_python314.py"), "--root", $Root) $Root
Write-Host "CPython $PythonVersion runtime passed its bundle smoke tests."
