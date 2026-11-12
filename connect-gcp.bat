@echo off
setlocal
title SurveyScout - GCP Connection

rem Resolve every path relative to this file, including when opened by double-click.
pushd "%~dp0"
if errorlevel 1 goto directory_error

set "CLOUDSDK_CONFIG=%~dp0.local\gcloud-config"
set "SURVEYSCOUT_GCLOUD=%~dp0.local\gcloud-sdk\google-cloud-sdk\bin\gcloud.cmd"
set "SURVEYSCOUT_CONNECT=%~dp0src\deployment\connect.ps1"

if not exist "%SURVEYSCOUT_CONNECT%" goto missing_script
if not exist "%SURVEYSCOUT_GCLOUD%" goto missing_sdk
if not exist "%CLOUDSDK_CONFIG%\" goto missing_config

echo Connecting to SurveyScout on GCP...
echo Wait for [CONNECTED] and the website addresses.
echo Keep this window open while using the app. Press Ctrl+C to disconnect.
echo.
rem ExecutionPolicy applies only to this PowerShell process; no system setting is changed.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%SURVEYSCOUT_CONNECT%" -Gcloud "%SURVEYSCOUT_GCLOUD%"
set "SURVEYSCOUT_EXIT=%ERRORLEVEL%"
echo.
if not "%SURVEYSCOUT_EXIT%"=="0" echo Connection exited with an error. See the message above.
echo Connection command ended. Press any key to close this window.
pause >nul
popd
exit /b %SURVEYSCOUT_EXIT%

:missing_script
echo ERROR: Cannot find src\deployment\connect.ps1 next to this launcher.
goto failed

:missing_sdk
echo ERROR: Cannot find the local Google Cloud SDK in .local\gcloud-sdk.
goto failed

:missing_config
echo ERROR: Cannot find the Google login configuration in .local\gcloud-config.
goto failed

:failed
echo Keep this file in the SurveyScout repository root.
pause
popd
exit /b 1

:directory_error
echo ERROR: Cannot open the folder containing this launcher.
pause
exit /b 1
