"""Roda os testes no PC antes de compilar/gravar o firmware do ESP32 (hook do PlatformIO).

Ordem: (1) lógica do firmware (pio test -e native), (2) servidor e painel (pytest em server/).
Se algum falhar, o build para. Para pular numa emergência: defina PULAR_TESTES=1.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

Import("env")  # noqa: F821  (injetado pelo PlatformIO)
from SCons.Script import COMMAND_LINE_TARGETS  # noqa: E402

BUILD_TARGETS = {"upload", "buildprog", "program", "uploadota", "build"}


def banner(text):
    print("\n" + "=" * 70 + f"\n {text}\n" + "=" * 70)


def fail(text):
    banner("TESTES FALHARAM: build cancelado")
    print(text)
    print("\nCorrija o problema (ou, só numa emergência, rode com PULAR_TESTES=1).")
    env.Exit(1)  # noqa: F821


def run():
    targets = set(COMMAND_LINE_TARGETS)
    if targets and not targets & BUILD_TARGETS:
        return  # ex.: IntelliSense do VS Code (idedata), monitor, clean
    if os.environ.get("PULAR_TESTES") == "1":
        banner("ATENÇÃO: testes pulados (PULAR_TESTES=1)")
        return

    project = Path(env.subst("$PROJECT_DIR"))  # noqa: F821
    server = project.parent / "server"

    # 1) lógica do firmware, compilada e executada no PC
    banner("Testes do firmware (no PC)")
    if not (shutil.which("g++") or shutil.which("clang++")):
        fail("Não achei um compilador C++ no PC para rodar os testes do firmware.\n"
             "Windows: winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT  (depois reabra o VS Code)\n"
             "Linux: sudo apt install g++")
    result = subprocess.run([env.subst("$PYTHONEXE"), "-m", "platformio", "test", "-e", "native",  # noqa: F821
                             "-d", str(project)])
    if result.returncode != 0:
        fail("Falhou: testes da lógica do firmware (firmware/test).")

    # 2) servidor e painel
    banner("Testes do servidor e do painel")
    candidates = [server / ".venv" / "Scripts" / "python.exe", server / ".venv" / "bin" / "python"]
    python = next((str(p) for p in candidates if p.exists()), None)
    if not python:
        fail("Não achei o ambiente do servidor. Rode server/iniciar.bat uma vez e depois:\n"
             "  cd ../server\n  .venv\\Scripts\\pip install -r requirements-dev.txt")
    check = subprocess.run([python, "-c", "import pytest"], capture_output=True)
    if check.returncode != 0:
        fail("Falta o pytest no ambiente do servidor:\n"
             "  cd ../server\n  .venv\\Scripts\\pip install -r requirements-dev.txt")
    result = subprocess.run([python, "-m", "pytest", "-q"], cwd=str(server))
    if result.returncode != 0:
        fail("Falhou: testes do servidor/painel (server/tests).")

    banner("Todos os testes passaram: seguindo com o build")


run()
