# Jorge: assistente de voz com ESP32

Um assistente de voz caseiro, tipo Alexa / "Ok Google", que acorda quando você chama **"Jorge"**. O **ESP32** é o ouvido e a boca (microfone + alto-falante) e um **servidor no seu PC** faz o trabalho pesado: entende a voz, responde com IA e pesquisa na internet, além de cuidar de alarmes, agenda, listas e música. Um **painel web**, que também instala no celular como app, serve para configurar e usar tudo.

```
 ┌──────────── ESP32 ────────────┐      Wi-Fi / WebSocket      ┌──────────────── Servidor (PC) ────────────────┐
 │ INMP441 (mic) ─► áudio 16 kHz ├────────────────────────────►│ palavra de ativação (Vosk)                    │
 │ MAX98357A ◄─ fala / música    │◄────────────────────────────┤ voz → texto (Vosk offline ou Whisper)         │
 │ botão, LED                    │  config, estado, alarmes    │ comandos locais + IA com ferramentas          │
 └───────────────────────────────┘                             │ pesquisa · clima · Google Agenda · listas     │
                                                               │ alarmes · timers · cronômetro · música        │
     Celular / navegador  ◄──────── painel web (PWA) ─────────►│ texto → voz (Edge TTS) · SQLite               │
                                                               └───────────────────────────────────────────────┘
```

Documentação:

- [docs/montagem.md](docs/montagem.md): peças, esquema, montagem passo a passo e caixa
- [docs/configurar.html](docs/configurar.html): página que configura o Wi-Fi do Jorge pelo Bluetooth
- [docs/esquema.svg](docs/esquema.svg): desenho das ligações
- [docs/ligacoes.md](docs/ligacoes.md): tabela de pinos
- [docs/arquitetura.md](docs/arquitetura.md): diagramas do software e protocolo

## O que ela faz

| Recurso | Exemplos de fala |
|---|---|
| **Pesquisar e responder** | "quem ganhou o jogo ontem?", "pesquisa sobre buracos negros", "quanto está o dólar?" |
| **Previsão do tempo** | "previsão do tempo", "vai chover amanhã?", "como está o tempo em São Paulo no fim de semana?" |
| **Despertador e alarmes** | "me acorda às sete e meia", "alarme às seis nos dias de semana", "cancela o alarme das sete" |
| **Timer** | "timer de dez minutos", "me lembra de tirar o bolo em vinte minutos" |
| **Cronômetro** | "inicia o cronômetro", "quanto tempo tem no cronômetro?", "para o cronômetro", "zera o cronômetro" |
| **Google Agenda** | "marca dentista sexta às duas da tarde", "o que tenho amanhã?", aviso falado antes de cada compromisso |
| **Tarefas do dia** | "bom dia", "como está meu dia?" e, ao desligar o despertador, fala o resumo: clima, compromissos e afazeres |
| **Afazeres e compras** | "anota estudar pra prova", "adiciona leite, ovos e pão na lista de compras", "acabou o café", "já comprei leite" |
| **Listas** | "cria uma lista chamada viagem", "adiciona protetor solar na lista de viagem", "o que tem na lista de viagem?" |
| **Música** | "toca Racionais", "toca minhas músicas", "toca a rádio X", "pausa", "continua", "próxima", "para a música" |
| **Timer de sono** | "desliga a música em 30 minutos", "toca música calma por 20 minutos" |
| **Casa inteligente** | "liga a luz do quarto", "apaga as luzes", "abre o portão" (Tasmota, HTTP, Home Assistant, MQTT) |
| **Rotinas** | "boa noite" → apaga as luzes, confere o alarme e toca música por 30 min (ou num horário fixo) |
| **Notas** | "lembra que a vaga do carro é a 32" → "onde está a vaga do carro?" |
| **Anúncios** | "avisa todo mundo que o jantar está pronto" (fala em todos os alto-falantes) |
| **Conversa contínua** | quando ela pergunta algo ("quer que eu marque?"), já volta a ouvir sem a palavra de ativação |
| **Telegram** | mande texto ou áudio para o bot de qualquer lugar; receba alarmes e lembretes no celular |
| **Volume e controle** | "volume cinquenta", "aumenta o volume", "para" |

Hora, alarmes, timers, cronômetro, listas, notas, casa e agenda local **funcionam sem IA**. Sem IA configurada, "pesquisa sobre…" responde com o resumo do primeiro resultado da busca.

**Confiabilidade:** o despertador toca **mesmo com o PC desligado**. O servidor manda os próximos alarmes ao ESP32, que os guarda na memória, acerta o relógio pela internet e toca sozinho se perder o servidor. Sem internet, a voz troca para o **Piper** (offline).

## Peças

ESP32 DevKit, microfone **INMP441**, amplificador **MAX98357A**, alto-falante 3 W, capacitor 470 µF e fonte 5 V/2 A. Lista completa, preços e passo a passo: [docs/montagem.md](docs/montagem.md).

## 1. Servidor (no PC)

Precisa de **Python 3.10+**.

**Windows, jeito fácil:** dois cliques em `server/iniciar.bat`. Na primeira vez ele cria o ambiente virtual, instala tudo e baixa o modelo de voz offline (~31 MB).

**Manual:**

```bash
cd server
python -m venv .venv
.venv\Scripts\activate          # Linux/WSL: source .venv/bin/activate
pip install -r requirements.txt
python scripts/baixar_modelo_vosk.py
python run.py
```

Na primeira execução ele cria `server/.env` e mostra no terminal o **IP do PC** na rede e o **DEVICE_TOKEN** (a senha que o ESP32 usa para falar com o servidor).

Abra `http://localhost:8000` e entre com o login padrão:

| Usuário | Senha |
|---|---|
| `admin` | `alexaclone` |

No primeiro acesso o painel obriga a **criar uma senha nova** (mínimo 8 caracteres). Dá para trocar o nome de usuário também. Depois, a senha pode ser trocada em **Ajustes → Conta**.

Tudo se configura no painel, inclusive as chaves de API (IA, Whisper, Google Agenda, Telegram, Home Assistant, MQTT). Ao clicar em **Salvar**, os ajustes valem na hora: o servidor manda a configuração nova para todos os Jorges conectados (volume, modo, modo noite, alarmes, palavra de ativação), sem reiniciar nada.

> Se o Windows perguntar sobre o firewall, permita o Python em **redes privadas**: senão o ESP32 e o celular não chegam no PC.

### IA (Ajustes → Inteligência artificial)

Qualquer API compatível com OpenAI funciona:

| Provedor | Custo | Observação |
|---|---|---|
| **Groq** | tem plano grátis | rápido; a mesma chave serve para o Whisper (voz → texto) |
| **Google Gemini** | tem plano grátis | chave no Google AI Studio |
| **Ollama** | grátis, roda no seu PC | use um modelo com suporte a ferramentas (ex.: `llama3.1`) |
| OpenAI / Anthropic | pago | |

Escolha o provedor, cole a chave e clique em **Testar IA**. Os nomes de modelo vêm como sugestão; se o provedor tiver trocado, é só editar.

A IA usa ferramentas: pesquisa na web (DuckDuckGo), clima, alarmes, timers, Google Agenda, listas, música e volume. Ela pesquisa sozinha quando a pergunta depende de informação atual e responde em fala curta.

### Reconhecimento de voz

- **Vosk** (padrão): offline, gratuito. Bom para comandos.
- **Whisper por API**: bem mais preciso (no Groq é grátis no plano gratuito). Ajustes → Reconhecimento de voz.

A **palavra de ativação** é **"jorge"** e sempre usa o Vosk local. Dá para trocar em Ajustes → Assistente; use uma palavra do vocabulário português que não apareça muito na conversa. Nomes estrangeiros ("jarvis", "alexa") podem não existir no modelo pequeno.

### Voz

Vozes neurais do Microsoft Edge (`edge-tts`): naturais em pt-BR, mas **precisam de internet**.

**Voz offline (opcional):** instale o Piper e baixe a voz em português. Com o motor em "Automático" (padrão), ele só é usado quando o Edge falha:

```bash
pip install piper-tts
python scripts/baixar_voz_piper.py
```

### Previsão do tempo

Usa o [Open-Meteo](https://open-meteo.com) (grátis, sem chave). Defina a **cidade padrão** em Ajustes → Clima.

### Google Agenda

Sem configurar, a agenda fica salva no próprio servidor. Para usar sua agenda do Google (o servidor usa uma **conta de serviço**, sem tela de login):

1. Acesse o [Google Cloud Console](https://console.cloud.google.com) e crie um projeto (ex.: `smart-assistant`).
2. **APIs e serviços → Biblioteca** → procure **Google Calendar API** → **Ativar**.
3. **IAM e administrador → Contas de serviço → Criar conta de serviço**. Dê um nome e conclua (não precisa de papel).
4. Abra a conta criada → **Chaves → Adicionar chave → Criar nova chave → JSON**. Um arquivo `.json` será baixado. **Guarde-o como uma senha.**
5. No [Google Agenda](https://calendar.google.com), abra **Configurações** da sua agenda → **Compartilhar com pessoas específicas** → adicione o e-mail da conta de serviço (termina com `iam.gserviceaccount.com`) com a permissão **Fazer alterações nos eventos**.
6. No painel, **Ajustes → Google Agenda**: em *ID da agenda* coloque seu Gmail (ou o "ID da agenda" que aparece em *Integrar agenda*). Cole o conteúdo do `.json` e clique em **Testar Google Agenda**.

A chave fica só no banco local (`server/data/`) e o painel nunca a mostra de volta. Não coloque o `.json` no git.

### Rotina e tarefas do dia

Em **Ajustes → Rotina**:

- **Resumo ao desligar o despertador**: hora, clima, compromissos do dia e afazeres pendentes.
- **Resumo diário** num horário fixo (opcional).
- **Aviso antes de compromissos**: padrão de 10 minutos (ou o lembrete do próprio evento no Google Agenda).

### Casa inteligente (Ajustes → Casa inteligente)

Cadastre cada aparelho com nome, tipo e os campos de ligar/desligar:

| Tipo | Ligar / abrir | Desligar / fechar |
|---|---|---|
| **tasmota** (tomadas/lâmpadas Wi-Fi com firmware Tasmota) | IP, ex.: `192.168.0.50` | (vazio) |
| **http** (qualquer coisa com URL, ex.: o portão inteligente) | `http://IP/abrir` ou `POST http://IP/abrir` | `http://IP/fechar` |
| **homeassistant** | entity_id, ex.: `light.sala` | (vazio) |
| **mqtt** | `topico=payload`, ex.: `casa/luz/set=ON` | `casa/luz/set=OFF` |

Para Home Assistant, preencha URL e um *token de acesso de longa duração* (Perfil → Segurança no Home Assistant). Para MQTT, o endereço do broker.

O nome é o que você fala: "liga a **luz do quarto**", "apaga as **luzes**" (todas com "luz" no nome), "abre o **portão**". Os aparelhos também aparecem como botões em **Aparelhos → Casa**.

### Rotinas (Ajustes → Rotinas)

Uma rotina tem um nome (que é a frase que a dispara) e uma lista de comandos, um por linha, executados como se você falasse cada um. Opcionalmente, um horário e dias da semana para rodar sozinha. Exemplo:

```
Nome: boa noite
Comandos:
  apaga as luzes
  quais alarmes eu tenho
  toca música calma por 30 minutos
```

Se houver música, ela começa depois de falar as outras respostas.

### Modo noite (Ajustes → Modo noite)

Entre os horários escolhidos, o volume fica limitado e o LED apagado. O despertador tem volume próprio, para tocar alto mesmo no modo noite.

### Telegram (Ajustes → Telegram)

1. No Telegram, fale com o **@BotFather**, mande `/newbot` e copie o token.
2. Cole o token no painel e salve.
3. Mande qualquer mensagem para o seu bot: ele responde com o seu **chat ID**.
4. Coloque o ID em *Chats autorizados* e salve.

Agora você pode mandar texto ou áudio para o bot de qualquer lugar ("adiciona pão na lista de compras", "liga a luz da sala", "anuncia que estou chegando"). Alarmes, timers, lembretes da agenda e rotinas também chegam no Telegram. Só os chats autorizados são atendidos.

### Música

"Toca [algo]" procura nesta ordem:

1. **Pasta `server/musicas`**: coloque seus MP3/FLAC/M4A (pode usar subpastas por artista). "Toca minhas músicas" embaralha tudo.
2. **Rádios** cadastradas em Ajustes → Música (uma por linha: `Nome=URL do stream`).
3. **YouTube**, via `yt-dlp` (uso pessoal; respeite os termos do serviço). Se parar de funcionar, atualize com `pip install -U yt-dlp`.

O `ffmpeg` já vem pelo pacote `imageio-ffmpeg`. A música vai para o ESP32 em 24 kHz mono: num alto-falante pequeno fica bom para ouvir de fundo.

Durante a música o microfone fica desligado (para não se ouvir). Aperte o botão para parar e já falar um comando. Pelo painel (Aparelhos) também dá para tocar, pausar, pular e parar.

### Deixar o servidor sempre ligado

- **Windows:** depois de rodar o `iniciar.bat` uma vez, rode `server/scripts/iniciar_com_windows.bat`. O servidor passa a iniciar sozinho no login, sem janela, com logs em `server/data/servidor.log`. Para desfazer: `remover_inicio_windows.bat`.
- **Raspberry Pi / notebook com Linux (24h):** use `server/scripts/smart-assistant.service` (instruções dentro do arquivo).

Mesmo assim, se o PC desligar, o ESP32 toca os alarmes já agendados sozinho.

## 2. Firmware (ESP32)

1. Instale o **VS Code** + extensão **PlatformIO**.
2. Abra a pasta `firmware` no VS Code.
3. Se ligou os pinos diferente, edite `include/config.h`.
4. Conecte o ESP32 no USB e clique em **Upload** (seta → na barra de baixo).
5. Abra o **Serial Monitor** (115200) para acompanhar.

### Primeira configuração: Wi-Fi pelo Bluetooth

Na primeira vez o Jorge não está em rede nenhuma, então ele **liga o Bluetooth** e aparece como **Jorge-XXXX** (toca três bipes subindo e o LED pisca duas vezes seguidas).

1. No painel, vá em **Aparelhos → Configurar por Bluetooth**. Abre a página de configuração com o endereço do servidor e o DEVICE_TOKEN já preenchidos.
2. Clique em **Procurar o Jorge** e escolha o Jorge-XXXX na lista do navegador.
3. Ele mostra as redes Wi-Fi que enxerga: escolha a sua, digite a senha e clique em **Conectar o Jorge**.
4. Quando conectar, a página avisa o IP, o **Bluetooth desliga** e o Jorge toca dois bipes e aparece em **Aparelhos**.

Depois disso o Bluetooth **não liga mais**, a menos que:

- a rede conhecida **suma** (sem Wi-Fi por 3 minutos e a rede não aparece na busca): ele reinicia, não acha a rede e liga o Bluetooth de novo. Se a rede voltar enquanto espera, ele conecta e desliga o Bluetooth sozinho;
- você **segure o botão por 3 segundos** (para trocar de rede ou de servidor).

**Onde abrir a página:** o Bluetooth para sites (Web Bluetooth) só funciona no **Chrome ou Edge** (Android, Windows, macOS, ChromeOS) e em página **https://** ou **localhost**:

- no **PC com Bluetooth**: `http://localhost:8000/configurar.html` (ou pelo botão no painel);
- no **celular Android**: publique a pasta `docs` no **GitHub Pages** (repositório → Settings → Pages → Branch `main`, pasta `/docs`) e abra `https://SEU-USUARIO.github.io/smart-assistant/configurar.html`. A página funciona sozinha, sem o servidor: preencha o IP do PC e o DEVICE_TOKEN em "Servidor";
- no **iPhone**: o Safari não tem Web Bluetooth; use o app gratuito **Bluefy** para abrir a mesma página.

### Atualizar pelo Wi-Fi (OTA)

Depois da primeira gravação pelo USB, as próximas podem ser pelo painel: no PlatformIO clique em **Build**, envie `firmware/.pio/build/esp32dev/firmware.bin` em **Aparelhos → Atualizar firmware pelo Wi-Fi** e clique em **Atualizar firmware** no aparelho. Ele baixa, confere o MD5 e reinicia.

### Anel de LEDs (opcional)

Um anel WS2812/NeoPixel de 12 LEDs dá o visual de Alexa: ciano ouvindo, azul girando pensando, pulsando falando, roxo na música, laranja no alarme, vermelho sem conexão. Ligue o DIN no **GPIO 13** e mude `LED_RING_PIN` para `13` em `include/config.h`.

### Botão (BOOT da placa ou externo no GPIO 4)

| Ação | O que faz |
|---|---|
| Toque rápido | começa a ouvir · interrompe a fala ou a música · desliga o alarme |
| Segurar 3 s | liga o Bluetooth para trocar o Wi-Fi ou o servidor |
| Segurar 10 s | apaga tudo do ESP32 (Wi-Fi incluso) e reinicia no modo Bluetooth |

### LED (GPIO 2)

| LED | Estado |
|---|---|
| duas piscadas seguidas | Bluetooth ligado, esperando configuração |
| piscadinha curta | sem Wi-Fi ou sem servidor |
| aceso | ouvindo |
| piscando rápido | pensando |
| piscando devagar | falando |
| piscando bem devagar | tocando música |
| apagado | esperando (ou modo noite) |

## 3. Usando

Fale **"Jorge"**, espere o bipe e faça o pedido, ou fale tudo direto: "Jorge, que horas são?". O botão também funciona para chamar.

Em **Aparelhos** dá para mudar o modo de cada um:

- **Palavra de ativação** (padrão): o ESP32 manda o áudio para o PC, que fica esperando o "Jorge".
- **Botão**: só ouve quando você aperta (economiza rede e CPU).

### Voltar aos padrões de fábrica por voz

Fale **"Jorge, resetar resetar resetar"**. Ele pergunta **"Realmente deseja resetar os padrões?"** e já fica ouvindo: responda **"sim"** para confirmar (qualquer outra resposta cancela).

O reset volta ao padrão **todos os ajustes** do painel (IA, chaves, voz, casa, rotinas, Telegram…), os ajustes de cada aparelho e o **login** (de novo `admin` / `alexaclone`, com troca obrigatória da senha). Seus dados ficam: alarmes, listas, notas, agenda e histórico. O Jorge continua no Wi-Fi; para apagar também o Wi-Fi, segure o botão por 10 segundos.

> Se o reconhecimento offline (Vosk) não entender "resetar", use o Whisper por API ou o botão de 10 s. Também dá para digitar "resetar resetar resetar" no painel ou no Telegram.

### No celular

Abra `http://IP-DO-PC:8000` no celular (mesma rede) → menu do navegador → **Adicionar à tela inicial**.

O microfone do navegador só funciona em HTTPS. Para falar pelo celular:

```bash
python scripts/gerar_certificado.py
python run.py
```

e abra `https://IP-DO-PC:8443` (o aviso de certificado é esperado: **Avançado → Continuar**). O ESP32 continua na porta 8000.

## Ajustes finos

- **Não me ouve / corta minha fala:** aumente o *ganho do microfone* do aparelho (24–32) ou diminua a *sensibilidade (limiar)*.
- **Ativa sozinho:** aumente o limiar (900–1500).
- **Corta antes de eu terminar:** aumente "Silêncio para encerrar" (1500 ms).
- Mais problemas de hardware: [docs/montagem.md](docs/montagem.md#checklist-de-problemas).

## Segurança

- O painel usa **usuário e senha**. A senha padrão precisa ser trocada no primeiro acesso, senão nada funciona. As senhas ficam com hash PBKDF2-SHA256 (600 mil iterações) e as sessões duram 30 dias. Trocar a senha desconecta as outras sessões.
- O ESP32 usa o `DEVICE_TOKEN` e scripts podem usar o `ADMIN_TOKEN` (os dois em `server/.env`, fora do git).
- Depois de **5 senhas ou tokens errados**, o IP fica bloqueado por 10 minutos (painel, ESP32 e download de firmware).
- O reset por voz volta o login para o padrão: quem estiver perto do Jorge consegue fazer isso, e quem entrar primeiro no painel depois define a senha. É o mesmo modelo do botão de reset de um roteador.
- O Bluetooth de configuração só fica ligado sem Wi-Fi. Enquanto ligado, qualquer pessoa por perto consegue mandar uma rede para o Jorge, e a senha do Wi-Fi passa pelo Bluetooth sem criptografia de pareamento. Configure num lugar tranquilo.
- Dá para **trocar os tokens** em Ajustes → Segurança. O novo DEVICE_TOKEN é entregue automaticamente aos ESP32 conectados e aos que conectarem com o antigo até o servidor reiniciar.
- O firmware pelo Wi-Fi só é entregue com o DEVICE_TOKEN e o ESP32 confere o MD5 antes de gravar.
- O Telegram só atende os chats autorizados.
- Feito para **rede local**. Não exponha a porta 8000 na internet sem proxy com HTTPS e autenticação.
- Chaves de API e a chave do Google ficam no banco local e não voltam para o painel.
- No modo palavra de ativação, o áudio vai continuamente do ESP32 para o seu PC (não sai da rede, exceto o trecho do pedido se você usar o Whisper por API).
- **ESP32 ⇄ servidor é criptografado (TLS):** o servidor cria uma autoridade certificadora (CA) própria em `server/data/tls/` e um certificado para o IP do PC. O ESP32 guarda o certificado da CA e só conversa com um servidor assinado por ela, pela porta **8444** (wss:// e https://). Áudio, comandos, DEVICE_TOKEN e atualizações de firmware passam só por esse canal; conexões sem criptografia (ws://) são recusadas.
- A CA chega ao ESP32 pelo Bluetooth quando você configura pelo painel. Se configurar pela página avulsa sem colar o certificado, o ESP32 baixa o certificado público no primeiro contato e passa a confiar só nele (sem mandar o token nesse momento).
- Se o IP do PC mudar, o servidor refaz o certificado com a mesma CA e os aparelhos continuam conectando. Se apagar `server/data/tls/`, a CA muda: reconfigure os aparelhos pelo Bluetooth (botão por 3 s).
- O painel no navegador continua em http na rede local; para criptografar também o painel, use o HTTPS (porta 8443, `scripts/gerar_certificado.py`).
- Sem internet depois de um reinício, o relógio do ESP32 é recuperado da memória RTC; só se faltar energia ele precisa da internet (ou do servidor) para acertar a hora antes de tocar alarmes sozinho.

## Testes

Os testes rodam **só no PC** e nunca vão para o ESP32:

| O quê | Onde | Como rodar |
|---|---|---|
| Lógica do firmware (alarme sem servidor, volume, microfone, botão, validação do que chega pelo Bluetooth, certificado em partes) | `firmware/test/` | `cd firmware` → `pio test -e native` |
| Servidor: comandos de voz, agenda, listas, rotinas, casa, IA (simulada), reset, aparelho, Telegram | `server/tests/` | `cd server` → `python -m pytest` |
| Segurança: toda rota exige login, senha padrão bloqueia tudo, força bruta, senhas e sessões, segredos mascarados, arquivos protegidos, cabeçalhos, TLS com CA fixada, ws:// recusado, firmware só por https | `server/tests/test_security.py`, `test_device_channel.py` | (junto com o pytest) |
| Painel no navegador: login, troca de senha, XSS, logout, abas, página de Bluetooth | `server/tests/test_frontend.py` | (junto com o pytest) |

Preparar uma vez:

```bash
cd server
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m playwright install chromium
```

Para os testes do firmware o PC precisa de um compilador C++ (no Windows: `winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT` e reabra o VS Code).

**Antes de todo Build/Upload no PlatformIO, os três conjuntos de testes rodam sozinhos.** Se algum falhar, o build para e nada é gravado no ESP32. Só numa emergência dá para pular com a variável `PULAR_TESTES=1`.

No GitHub, `.github/workflows/testes.yml` roda tudo a cada push e ainda confere se o firmware compila.

## Estrutura

```
smart-assistant/
├── firmware/                  ESP32 (PlatformIO / Arduino)
│   ├── platformio.ini
│   ├── include/config.h       pinos e opções
│   ├── include/logic.h        lógica pura (testada no PC)
│   ├── src/main.cpp
│   ├── test/                  testes no PC (pio test -e native)
│   └── scripts/               roda os testes antes de cada build
├── server/                    Python (FastAPI)
│   ├── run.py                 HTTP 8000 (+ HTTPS 8443 com certificado)
│   ├── iniciar.bat            atalho para Windows
│   ├── app/
│   │   ├── main.py            API, WebSocket do ESP32 e agendador
│   │   ├── auth.py            login do painel (usuário, senha, sessões)
│   │   ├── tls.py             CA própria e certificado do canal criptografado dos ESP32
│   │   ├── factory.py         reset de fábrica
│   │   ├── devices.py         sessão de cada ESP32: escuta, fala, música, alarmes
│   │   ├── assistant.py       comandos locais → IA com ferramentas, resumo do dia
│   │   ├── intents.py         entende comandos em português sem IA
│   │   ├── agenda.py          alarmes, timers e agenda local
│   │   ├── calendario.py      agenda unificada (Google ou local) e lembretes
│   │   ├── gcal.py            Google Agenda (conta de serviço)
│   │   ├── lists.py           listas de compras, afazeres…
│   │   ├── cronometro.py      cronômetro
│   │   ├── weather.py         previsão do tempo (Open-Meteo)
│   │   ├── music.py           pasta, rádios, YouTube e ffmpeg
│   │   ├── home.py            casa inteligente (Tasmota, HTTP, Home Assistant, MQTT)
│   │   ├── routines.py        rotinas por frase e por horário
│   │   ├── notes.py           notas rápidas
│   │   ├── telegram_bot.py    bot do Telegram e notificações
│   │   ├── services.py        IA, pesquisa, Vosk/Whisper, Edge TTS
│   │   └── db.py              SQLite e ajustes
│   ├── web/                   painel (PWA): HTML/CSS/JS puro
│   ├── scripts/               modelo Vosk, voz Piper, certificado HTTPS, início automático
│   └── tests/                 testes de regressão, segurança e do painel (pytest + Playwright)
└── docs/                      montagem, esquema, pinos, arquitetura e configurar.html (Bluetooth)
```

## Ideias para depois

- ESP32-S3 com palavra de ativação no próprio chip (ESP-SR) e cancelamento de eco (falar "Jorge" com música tocando).
- Spotify ou Google Tasks.
- App Flutter nativo usando a mesma API do painel.
