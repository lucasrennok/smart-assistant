@echo off
REM Remove a inicializacao automatica do servidor da assistente.
schtasks /Delete /TN "SmartAssistant" /F
pause
