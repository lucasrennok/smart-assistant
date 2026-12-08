"""Baixa a voz offline em português do Piper (~60 MB), usada quando não há internet.

    pip install piper-tts
    python scripts/baixar_voz_piper.py
"""
import urllib.request
from pathlib import Path

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/"
FILES = ["pt_BR-faber-medium.onnx", "pt_BR-faber-medium.onnx.json"]
DEST = Path(__file__).resolve().parent.parent / "models" / "piper"


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        target = DEST / name
        if target.exists():
            print(f"Já existe: {target}")
            continue
        print(f"Baixando {name} ...")
        urllib.request.urlretrieve(BASE + name, target)
    print(f"Pronto: {DEST}")
    print('No painel: Ajustes → Voz → Motor = "Automático" ou "Piper".')


if __name__ == "__main__":
    main()
