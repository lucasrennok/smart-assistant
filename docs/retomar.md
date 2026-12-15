# Retomar o projeto

Estado do Jorge quando o projeto foi pausado (dezembro de 2026) e o que precisa saber para continuar.
Se for pedir ajuda a uma IA num chat novo, mande ler este arquivo, o [README](../README.md) e o
[docs/arquitetura.md](arquitetura.md) antes de mexer.

## Onde parou

- **Software pronto e testado; hardware ainda não montado.** Nada do firmware rodou numa placa de verdade ainda.
- Firmware versão `1.4.0` (`firmware/include/config.h`).
- Tudo o que está no README está implementado: voz com a palavra "jorge", pesquisa, alarmes, timers, cronômetro,
  clima, Google Agenda, listas, notas, música, casa inteligente, rotinas, Telegram, voz offline, modo noite,
  OTA, anel de LEDs, login do painel, Wi-Fi pelo Bluetooth com confirmação no botão, reset de fábrica por voz,
  TLS entre ESP32 e servidor, painel em HTTPS, backup e saúde dos aparelhos.

## O que já foi verificado (e como)

| O quê | Como | Resultado |
|---|---|---|
| Servidor e painel | `cd server` → `python -m pytest` (inclui testes no navegador com Playwright) | 204 testes passando no Python 3.11 e 3.13 |
| Instalação limpa | ambiente novo só com `requirements-dev.txt` + `versoes-testadas.txt` | instala e passa |
| Windows | conferido que todas as dependências têm instalador pronto para Windows 64 bits | Python 3.11 a 3.15 ok |
| Lógica do firmware no PC | `cd firmware` → `pio test -e native` | 23 testes passando |
| Firmware compila | Arduino core 2.0.17 (o mesmo do `espressif32@6.9.0`), versões das bibliotecas iguais às do `platformio.ini` | sem nenhum aviso; ~1,25 MB de 1,9 MB de flash, 69 KB de RAM; com e sem anel de LEDs |

## O que ainda NÃO foi testado (testar na montagem)

Em ordem, do mais arriscado ao menos:

1. **TLS no ESP32:** a conexão `wss://IP:8444` com o certificado ECDSA (CN = IP, sem SAN) só foi testada com
   o OpenSSL no PC. Se o ESP32 recusar, olhe o Serial Monitor (115200) e o aviso "falhas na conexão segura"
   no cartão do aparelho no painel. Para isolar o problema dá para ligar `ALLOW_INSECURE_DEVICES=1` no `.env`
   temporariamente (aceita `ws://`), e depois desligar de novo.
2. **Bluetooth com o navegador:** a página `configurar.html` com o Jorge de verdade (Chrome no PC ou no Android
   pelo `https://IP-DO-PC:8443/configurar.html`), incluindo o toque no botão para confirmar.
3. **Áudio:** microfone INMP441 (se ficar mudo, trocar `MIC_CHANNEL_FMT` no `config.h`) e amplificador
   MAX98357A. Pinos em [ligacoes.md](ligacoes.md).
4. **Palavra "jorge":** precisão do reconhecimento com o microfone real; ajustar o limiar em Ajustes.
5. **Atualização pelo Wi-Fi (OTA)** e o **anel de LEDs**.

## Decisões que parecem estranhas mas são de propósito

- **Duas CAs próprias** em `server/data/tls/`: uma para os ESP32 (nunca vai para navegadores) e uma para o
  painel, com *Name Constraints* que limitam a rede local. Instalar a do painel no celular é seguro.
- **Certificado dos aparelhos sem SAN e com CN = IP:** o mbedTLS 2.x do ESP32 só compara IP pelo CN.
  Validade desde 1970 para o ESP32 aceitar antes de acertar o relógio.
- **Versões fixas** (`server/versoes-testadas.txt` e `firmware/platformio.ini`): para o projeto funcionar
  igual depois de parado. O NimBLE fica na 1.x de propósito (a 2.x muda a API).
- **Python 3.11 no mínimo:** no 3.10 o `datetime.fromisoformat` não lê datas com `Z`, que vêm da IA e do Google.
- **Testes nunca vão para o ESP32:** rodam no PC antes de cada build (`firmware/scripts/testes_antes_do_build.py`;
  `PULAR_TESTES=1` pula numa emergência).
- **O Jorge guarda o IP do servidor:** reserve o IP do PC no roteador. Descoberta automática (mDNS) está nas
  ideias para depois.

## Mapa rápido do código

- `firmware/src/`: `main.cpp` (botão, setup, loop), `server.cpp` (wss e comandos), `provisioning.cpp`
  (Wi-Fi e Bluetooth), `audio.cpp`, `alarms.cpp`, `led.cpp`, `ota.cpp`, `health.cpp`, `state.h` (estado e
  funções compartilhadas). Lógica pura e testável em `firmware/include/logic.h`.
- `server/app/`: `main.py` (app, segurança, https), `routes/` (API por assunto), `devices.py` (sessão de cada
  ESP32), `assistant.py` + `intents.py` (o "cérebro"), `scheduler.py`, `tls.py`, `backup.py`, `auth.py`, `db.py`.
- `server/web/`: painel (HTML, CSS e JS sem framework). `docs/configurar.html`: página do Bluetooth.
- `server/tests/`: um arquivo por área (intenções, segurança, canal do aparelho, funções, painel, HTTPS,
  backup, saúde).

## Checklist para voltar

1. `git pull` e leia este arquivo.
2. Servidor: `cd server` → crie o `.venv` → `pip install -r requirements-dev.txt -c versoes-testadas.txt`
   → `python -m playwright install chromium` → `python -m pytest`. Tudo tem que passar antes de mudar algo.
3. Firmware: abra `firmware` no VS Code com PlatformIO → `pio test -e native` → Build.
4. Se algo de fora parou (YouTube, voz da Microsoft), veja "Manutenção" no README.
5. Montagem: [montagem.md](montagem.md), depois a lista "O que ainda NÃO foi testado" acima.
