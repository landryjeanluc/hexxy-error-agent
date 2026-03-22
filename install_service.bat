@echo off
REM ============================================================
REM  HexpiErrorAgent — NSSM service installer
REM  Run this script as Administrator after filling in secrets.
REM ============================================================
REM
REM  BEFORE RUNNING: replace the placeholder values below with
REM  the real secrets, then save the file.
REM
REM  AGENT_SECRET  — generate with: python -c "import secrets; print(secrets.token_hex(32))"
REM  GITHUB_TOKEN  — GitHub PAT with repo scope
REM ============================================================

set AGENT_SECRET=YOUR_AGENT_SECRET_HERE
set GITHUB_TOKEN=YOUR_GITHUB_PAT_HERE
set HEXXY_CALLBACK_URL=http://192.168.1.105:5001/agent-callback

nssm install HexpiErrorAgent "C:\Python311\python.exe" "C:\hexpi\error-agent\main.py"
nssm set HexpiErrorAgent AppDirectory C:\hexpi\error-agent
nssm set HexpiErrorAgent AppEnvironmentExtra AGENT_SECRET=%AGENT_SECRET% GITHUB_TOKEN=%GITHUB_TOKEN% HEXXY_CALLBACK_URL=%HEXXY_CALLBACK_URL%
nssm set HexpiErrorAgent AppStdout C:\hexpi\error-agent\logs\service.log
nssm set HexpiErrorAgent AppStderr C:\hexpi\error-agent\logs\service-error.log
nssm set HexpiErrorAgent AppRotateFiles 1
nssm set HexpiErrorAgent AppRotateBytes 10485760
nssm set HexpiErrorAgent Start SERVICE_AUTO_START
nssm start HexpiErrorAgent

echo.
echo HexpiErrorAgent service installed and started.
echo Check status with: nssm status HexpiErrorAgent
