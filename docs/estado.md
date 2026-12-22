# Estado do projeto

O **software está completo e testado**; a **validação no hardware ainda está em andamento**.
Esta página diz o que já foi verificado, como, e o que falta conferir numa placa de verdade.

- Firmware: versão `1.4.0` (`firmware/include/config.h`).
- Servidor: Python 3.11 ou mais novo (testado no 3.11, 3.12 e 3.13).

## O que já foi verificado

| O quê | Como | Resultado |
|---|---|---|
| Servidor e painel | `cd server` → `python -m pytest` (inclui testes no navegador com Playwright) | 205 testes passando |
| Instalação limpa | ambiente novo só com `requirements-dev.txt` + `versoes-testadas.txt` | instala e passa |
| Dependências | `pip-audit` nas versões de `versoes-testadas.txt` | nenhuma vulnerabilidade conhecida |
| Windows | todas as dependências têm instalador pronto para Windows 64 bits | Python 3.11 a 3.15 |
| Lógica do firmware no PC | `cd firmware` → `pio test -e native` (também com AddressSanitizer e UBSan) | 23 testes passando |
| Firmware compila | Arduino core 2.0.17 (o do `espressif32@6.9.0`), bibliotecas nas versões do `platformio.ini` | sem avisos; ~1,25 MB de 1,9 MB de flash e 69 KB de RAM, com e sem anel de LEDs |

O GitHub Actions (`.github/workflows/testes.yml`) roda tudo isso a cada push.

## O que ainda falta testar no hardware

Em ordem, do mais arriscado ao menos:

1. **TLS no ESP32:** a conexão `wss://IP:8444` com o certificado ECDSA (CN = IP, sem SAN) foi testada com
   o OpenSSL no PC. Se o ESP32 recusar, veja o Serial Monitor (115200) e o aviso "falhas na conexão segura"
   no cartão do aparelho no painel. Para isolar o problema, `ALLOW_INSECURE_DEVICES=1` no `.env` aceita
   `ws://` temporariamente (desligue depois).
2. **Bluetooth com o navegador:** a página `configurar.html` com uma placa de verdade (Chrome no PC ou no
   Android em `https://IP-DO-PC:8443/configurar.html`), incluindo o toque no botão para confirmar.
3. **Áudio:** microfone INMP441 (se ficar mudo, troque `MIC_CHANNEL_FMT` no `config.h`) e amplificador
   MAX98357A. Pinos em [ligacoes.md](ligacoes.md).
4. **Palavra de ativação:** precisão do "jorge" com o microfone real; o limiar se ajusta no painel.
5. **Atualização pelo Wi-Fi (OTA)** e **anel de LEDs**.

Encontrou algum problema montando? Abra uma issue com o modelo da placa, o log do Serial Monitor e o que
aparece no cartão do aparelho no painel.
