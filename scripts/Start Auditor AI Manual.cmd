@echo off
rem Local manual review, available even when Ollama is not running.
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo The project environment is missing. Follow docs\firm-deployment.md step 4.
  pause
  exit /b 1
)
set AUDITOR_AI_LLM_BACKEND=none
set AUDITOR_AI_CLOUD_LLM_ENABLED=false
echo Keep this window open while you work. Decisions are saved after each change.
echo Choose each account under No suggestion yet and use Change line.
".venv\Scripts\python.exe" -m auditor_ai.cli serve
if errorlevel 1 (
  echo The program stopped. Show the message above to whoever installed it.
  pause
)
