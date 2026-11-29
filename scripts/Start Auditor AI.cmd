@echo off
rem Double-click this file (or its desktop shortcut) to review a trial balance in the browser.
rem It checks that the two things the install needs are there, starts the review program
rem from the project folder with the model on this machine, and the browser opens on the
rem start screen, where the file is uploaded.
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo The project environment is missing.
  echo Do step 4 of docs\firm-deployment.md, then double-click this file again.
  pause
  exit /b 1
)
if not exist ".env" (
  echo The settings file ".env" is missing from the project folder.
  echo Do step 5 of docs\firm-deployment.md, then double-click this file again.
  pause
  exit /b 1
)
set AUDITOR_AI_LLM_BACKEND=local
set AUDITOR_AI_CLOUD_LLM_ENABLED=false
set AUDITOR_AI_LLM_BATCH_SIZE=10
set AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=900
echo Keep this window open while you work. Close it once you have signed off.
echo AI review uses 10 accounts per request and allows 900 seconds on this computer.
".venv\Scripts\python.exe" -m auditor_ai.local_start
if errorlevel 1 (
  echo.
  echo The program has stopped. If you did not close it yourself, show the lines above
  echo to whoever installed it. Press a key to close this window.
  pause
)
