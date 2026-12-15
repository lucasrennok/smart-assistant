@echo off
REM Inicia o servidor da assistente no Windows.
REM Na primeira vez cria o ambiente virtual, instala as dependencias e baixa o modelo de voz.
cd /d "%~dp0"

if not exist .venv (
    echo Criando ambiente virtual...
    python -m venv .venv || goto :erro
    call .venv\Scripts\activate.bat
    python -m pip install --upgrade pip
    pip install -r requirements.txt -c versoes-testadas.txt || goto :erro
) else (
    call .venv\Scripts\activate.bat
)

if not exist models\vosk-model-small-pt-0.3 (
    python scripts\baixar_modelo_vosk.py
)

python run.py
pause
exit /b 0

:erro
echo.
echo Deu erro. Confira se o Python 3.11 ou mais novo esta instalado e no PATH.
pause
exit /b 1
