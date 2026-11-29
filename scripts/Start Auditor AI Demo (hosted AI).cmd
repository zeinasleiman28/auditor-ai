@echo off
rem Double-click this file to demonstrate with made-up trial balances when the local AI
rem program (Ollama) is not available. It is the demonstration launcher with one difference:
rem the AI is the online service (Anthropic), not the model on this computer.
rem NEVER use it with a client's files: use "Start Auditor AI.cmd", which keeps the local model.
rem It needs the line AUDITOR_AI_LLM_API_KEY=... in the ".env" file of the project folder.
rem Everything it saves goes to out\demo inside the project folder.
cd /d "%~dp0.."
echo MADE-UP DATA ONLY. Account names ^(and, in Queries, figures^) are sent to Anthropic.
echo Never open a client's file in this window.
echo.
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
set AUDITOR_AI_LLM_BACKEND=anthropic
set AUDITOR_AI_CLOUD_LLM_ENABLED=true
set AUDITOR_AI_ASSISTANT_CLOUD_ALLOWED=true
set AUDITOR_AI_LLM_MODEL=claude-sonnet-5-5
echo DEMONSTRATION with made-up data. Everything is saved under out\demo.
echo Keep this window open while you work. Close it once you have signed off.
".venv\Scripts\python.exe" -m auditor_ai.cli serve --agent
if errorlevel 1 (
  echo.
  echo The program has stopped. If you did not close it yourself, show the lines above
  echo to whoever installed it. Press a key to close this window.
  pause
)
