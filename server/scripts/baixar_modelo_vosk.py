"""Baixa o modelo de reconhecimento de voz offline em português (Vosk, ~31 MB).

    python scripts/baixar_modelo_vosk.py
"""
import io
import urllib.request
import zipfile
from pathlib import Path

URL = "https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip"
DEST = Path(__file__).resolve().parent.parent / "models"


def main():
    target = DEST / "vosk-model-small-pt-0.3"
    if target.exists():
        print(f"Modelo já existe em {target}")
        return
    DEST.mkdir(exist_ok=True)
    print(f"Baixando {URL} ...")
    with urllib.request.urlopen(URL) as resp:
        data = resp.read()
    print(f"{len(data) / 1e6:.1f} MB baixados, extraindo...")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        zf.extractall(DEST)
    print(f"Pronto: {target}")


if __name__ == "__main__":
    main()
