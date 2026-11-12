@echo off
rem Double-click this file (or its desktop shortcut) to review a trial balance in the browser.
rem It starts the review program from the project folder with the model on this machine,
rem then the browser opens on the start screen, where the file is uploaded.
cd /d "%~dp0.."
set AUDITOR_AI_LLM_BACKEND=local
echo Keep this window open while you work. Close it once you have signed off.
uv run auditor-ai serve --agent
