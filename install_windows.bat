@echo off
setlocal EnableExtensions
title AmpExpress installer
cd /d "%~dp0"

echo.
echo ==========================================================
echo   AmpExpress installer for Windows
echo   Installs what AmpExpress needs, builds AmpExpress.exe
echo   and puts a shortcut on your desktop.
echo   If Python is missing, it can install that for you too.
echo ==========================================================
echo.

if not exist "install.py" (
    echo ERROR: install.py was not found next to this file.
    echo If you opened a ZIP file, right-click it and choose "Extract All"
    echo first, then run install_windows.bat from the extracted folder.
    goto :fail
)
if not exist "AmpExpress.py" (
    echo ERROR: AmpExpress.py was not found next to this file.
    echo Extract the whole ZIP file first, then run this again.
    goto :fail
)

rem Tip only: running this whole file as Administrator is NOT needed. Only the
rem Python installer asks for administrator rights, by itself, when required.
net session >nul 2>&1
if not errorlevel 1 (
    echo NOTE: this window is running as Administrator. That is not needed.
    echo Programs started as Administrator cannot receive drag-and-drop files
    echo from Explorer. Next time, just double-click this file normally.
    echo.
)

rem ---- find a suitable Python (3.9 or newer) -------------------------
rem 3.12 / 3.11 have the best package support, 3.13 is fine, "py -3"
rem (whatever is newest) is the last resort before plain "python".
:find_python
set "PY="
for %%V in (3.12 3.11 3.13 3.10 3.9) do (
    if not defined PY (
        py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
    )
)
if not defined PY (
    py -3 -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 9) else 1)" >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 9) else 1)" >nul 2>&1 && set "PY=python"
)
if defined PY goto :have_python
if defined INSTALLED_ONCE goto :python_still_missing

rem ---- no Python: offer to install it --------------------------------
echo Python 3.9 or newer was not found on this computer.
echo.
echo This installer can download the official Python 3.12 from python.org
echo and install it for all users, with "Add Python to PATH" turned on.
echo Windows will ask you to approve it (an Administrator prompt: click Yes).
echo.
choice /c YN /m "Install Python 3.12 now"
if errorlevel 2 goto :manual_python

set "PYVER=3.12.10"
set "PYARCH=amd64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PYARCH=arm64"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-%PYARCH%.exe"
set "PYEXE=%TEMP%\python-%PYVER%-%PYARCH%.exe"

echo.
echo Downloading %PYURL%
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; try { Invoke-WebRequest -UseBasicParsing -Uri '%PYURL%' -OutFile '%PYEXE%' } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 goto :download_failed
if not exist "%PYEXE%" goto :download_failed

echo Checking that the download is signed by the Python Software Foundation ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = Get-AuthenticodeSignature '%PYEXE%'; if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -like '*Python Software Foundation*') { exit 0 } else { Write-Host ('Signature check failed: ' + $s.Status); exit 1 }"
if errorlevel 1 (
    del "%PYEXE%" >nul 2>&1
    goto :signature_failed
)

echo.
echo Installing Python %PYVER% for all users. Approve the Administrator
echo prompt when Windows shows it. This takes a minute or two ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $p = Start-Process -FilePath '%PYEXE%' -ArgumentList '/quiet','InstallAllUsers=1','PrependPath=1','Include_launcher=1','InstallLauncherAllUsers=1','Include_pip=1','Include_tcltk=1','Include_test=0','Include_doc=0' -Verb RunAs -Wait -PassThru; exit $p.ExitCode } catch { Write-Host $_.Exception.Message; exit 1 }"
set "RC=%errorlevel%"
del "%PYEXE%" >nul 2>&1
rem 3010 means "installed, a restart is recommended" - that is fine here.
if "%RC%"=="3010" set "RC=0"
if not "%RC%"=="0" goto :install_failed

echo Python installed.
echo.

rem The PATH of THIS window was set before Python existed, so look the new
rem Python up in the registry and use its full path.
set "INSTALLED_ONCE=1"
set "NEWPY="
for %%K in (3.12 3.12-arm64 3.12-32) do (
    if not defined NEWPY (
        for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\Python\PythonCore\%%K\InstallPath" /v ExecutablePath /reg:64 2^>nul') do set "NEWPY=%%B"
    )
)
if not defined NEWPY if exist "%ProgramFiles%\Python312\python.exe" set "NEWPY=%ProgramFiles%\Python312\python.exe"
if not defined NEWPY goto :find_python
set PY="%NEWPY%"
goto :have_python

:python_still_missing
echo ERROR: Python was installed but could not be found afterwards.
echo Close this window, open install_windows.bat again, and it should
echo find the new Python. If not, restart Windows and try once more.
goto :fail

:download_failed
echo.
echo ERROR: Could not download Python. Check your internet connection
echo (or a firewall / proxy), or install Python yourself:
goto :manual_python_steps

:signature_failed
echo.
echo ERROR: The downloaded file was not signed by the Python Software
echo Foundation, so it was deleted and NOT run. Install Python yourself:
goto :manual_python_steps

:install_failed
echo.
echo Python was NOT installed (code %RC%). If you clicked No on the
echo Administrator prompt, run this again and click Yes. Or install it yourself:
goto :manual_python_steps

:manual_python
echo.
echo Python is needed. Install it yourself:
:manual_python_steps
echo.
echo   1. Download Python 3.12 from https://www.python.org/downloads/
echo   2. Run the installer and TICK "Add python.exe to PATH".
echo   3. Run install_windows.bat again.
goto :fail

:have_python
echo Using Python: %PY%
%PY% --version
echo.

rem ---- do the work ----------------------------------------------------
%PY% install.py --build-exe --shortcut
if errorlevel 1 (
    echo.
    echo ==========================================================
    echo   The installer reported a problem. Read the [FAIL] lines
    echo   above, fix what they describe, and run this file again.
echo   A copy of this report is saved in install_log.txt
    echo ==========================================================
    goto :fail
)

echo.
echo ==========================================================
echo   Finished. Look for the AmpExpress icon on your desktop.
echo   New to AmpExpress? Open AmpExpress_Guide.pdf in this folder.
echo   PGP signing works as installed. Only if you use Python 3.13 or
echo   newer, also install Gpg4win from https://www.gpg4win.org
echo ==========================================================
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
