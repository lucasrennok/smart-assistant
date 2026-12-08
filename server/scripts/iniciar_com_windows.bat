@echo off
REM Faz o servidor da assistente iniciar sozinho quando voce entra no Windows (sem janela).
REM Rode o server\iniciar.bat pelo menos uma vez antes (para criar o ambiente virtual).
REM Para desfazer: scripts\remover_inicio_windows.bat
cd /d "%~dp0"
if not exist "..\.venv\Scripts\pythonw.exe" (
    echo Rode o server\iniciar.bat primeiro para instalar as dependencias.
    pause
    exit /b 1
)
schtasks /Create /TN "SmartAssistant" /TR "wscript.exe \"%~dp0iniciar_oculto.vbs\"" /SC ONLOGON /RL LIMITED /F
if errorlevel 1 (
    echo Nao consegui criar a tarefa agendada.
) else (
    echo Pronto! O servidor vai iniciar sozinho no proximo login.
    echo Os logs ficam em server\data\servidor.log
    echo Para iniciar agora sem reiniciar: wscript "%~dp0iniciar_oculto.vbs"
)
pause
