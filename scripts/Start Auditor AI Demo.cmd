@echo off
rem Double-click this file to demonstrate or rehearse with made-up trial balances.
rem It is the same program as "Start Auditor AI.cmd" with one difference: everything it saves
rem (reviews, signed periods, saved choices) goes to out\demo inside the project folder, never
rem to the folder that holds client files. Deleting out\demo starts the demonstration afresh.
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
set "AUDITOR_AI_PRIVATE_DATA_DIR=%CD%\out\demo"
set AUDITOR_AI_LLM_BACKEND=local
set AUDITOR_AI_CLOUD_LLM_ENABLED=false
set AUDITOR_AI_LLM_BATCH_SIZE=10
set AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=900
echo DEMONSTRATION with made-up data. Everything is saved under out\demo, apart from client files.
echo Keep this window open while you work. Close it once you have signed off.
echo AI review uses 10 accounts per request and allows 900 seconds on this computer.
".venv\Scripts\python.exe" -m auditor_ai.local_start
if errorlevel 1 (
  echo.
  echo The program has stopped. If you did not close it yourself, show the lines above
  echo to whoever installed it. Press a key to close this window.
  pause
)
