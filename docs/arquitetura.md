# Arquitetura do software

## Componentes

```mermaid
flowchart LR
    subgraph ESP["ESP32 (firmware)"]
        MIC[INMP441<br/>microfone I2S] --> FW[firmware<br/>main, audio, server,<br/>provisioning, alarms,<br/>led, ota, health]
        BTN[botão] --> FW
        FW --> AMP[MAX98357A<br/>alto-falante]
        FW --> LED[LED]
    end

    subgraph PC["Servidor no PC (Python / FastAPI)"]
        WS[WebSocket<br/>/ws/device] --> DEV[devices.py<br/>sessão do aparelho]
        DEV --> WAKE[palavra de ativação<br/>Vosk]
        DEV --> STT[voz → texto<br/>Vosk ou Whisper]
        STT --> BRAIN[assistant.py]
        BRAIN --> INT[intents.py<br/>comandos locais]
        BRAIN --> LLM[IA com ferramentas]
        INT & LLM --> AG[agenda.py<br/>alarmes, timers]
        INT & LLM --> CAL[calendario.py]
        CAL --> GCAL[gcal.py]
        INT & LLM --> LST[lists.py]
        INT & LLM --> WTH[weather.py]
        INT & LLM --> MUS[music.py]
        INT & LLM --> HOME[home.py]
        INT & LLM --> NOTES[notes.py]
        BRAIN --> ROUT[routines.py]
        TG[telegram_bot.py] --> BRAIN
        BRAIN --> TTS[texto → voz<br/>Edge TTS]
        SCH[agendador<br/>scheduler.py] --> AG & CAL
        API[API REST<br/>routes/*] --> BRAIN
        API --> BKP[backup.py]
        DB[(SQLite)]
        AG & LST & CAL --- DB
    end

    FW <-->|"wss 8444 (CA dos aparelhos)<br/>áudio PCM + JSON"| WS
    PANEL[Painel web / app no celular] <-->|HTTPS 8443<br/>CA do painel| API
    LLM -.-> CLOUD1[(Groq / Gemini /<br/>OpenAI / Ollama)]
    LLM -.-> SEARCH[(DuckDuckGo)]
    GCAL -.-> GOOGLE[(Google Agenda)]
    WTH -.-> METEO[(Open-Meteo)]
    MUS -.-> YT[(pasta local, rádios,<br/>YouTube via yt-dlp)]
    TTS -.-> EDGE[(Microsoft Edge TTS)]
    TTS -.-> PIPER[(Piper offline)]
    HOME -.-> LAMP[(Tasmota / HTTP /<br/>Home Assistant / MQTT)]
    TG -.-> TELEGRAM[(Telegram)]
```

## Primeira configuração pelo Bluetooth

```mermaid
sequenceDiagram
    participant P as Página configurar.html (Chrome/Edge)
    participant E as ESP32 (Jorge-XXXX)
    participant S as Servidor
    E->>E: boot sem Wi-Fi conhecido → liga o BLE
    P->>E: conecta (Web Bluetooth) e lê o estado
    P->>E: {"cmd":"scan"}
    E-->>P: {"st":"scan","nets":[...]}
    P->>E: {"cmd":"wifi","ssid","pass","host","port","token"} (+ CA em partes)
    E->>E: valida e congela o pedido
    E-->>P: {"st":"confirm","s":60}
    Note over E: LED pisca rápido; outros comandos recusados
    E->>E: botão apertado (60 s) → salva na NVS e conecta no Wi-Fi
    E-->>P: {"st":"ok","ip":...}
    E->>E: desliga o Bluetooth (4 s depois)
    E->>S: WebSocket com o DEVICE_TOKEN
```

Só uma conexão Bluetooth por vez (o anúncio para enquanto alguém está conectado). Sem o toque no botão em 60 s, o pedido é descartado e a página recebe `{"st":"fail"}`: alguém só no alcance do Bluetooth não consegue trocar a rede, o servidor nem a CA do Jorge.

Serviço BLE `6a6f7267-6500-4c0a-9e5f-000000000001`: característica `...0002` (escrita, comandos em JSON) e `...0003` (leitura + aviso, estado em JSON). O ESP32 só avisa que o estado mudou; a página lê o valor completo (até 512 bytes).

O Bluetooth volta a ligar só se o Wi-Fi sumir por 3 minutos e a rede não aparecer na busca (o ESP32 reinicia guardando a hora na memória RTC), ou se o botão for segurado por 3 segundos.

## Canal criptografado ESP32 ⇄ servidor

```mermaid
sequenceDiagram
    participant E as ESP32
    participant S as Servidor
    Note over E: CA recebida pelo Bluetooth (painel)<br/>ou baixada de /device-ca.pem no 1º contato
    E->>S: TLS na porta 8444 (ECDSA P-256)
    S-->>E: certificado do servidor (CN = IP do PC, assinado pela CA)
    E->>E: confere assinatura e IP; servidor diferente = conexão cancelada
    E->>S: wss /ws/device?token=... (token só dentro do TLS)
    S-->>E: config, alarmes, fala, música (tudo criptografado)
```

- O certificado do servidor não tem SAN de propósito: o mbedTLS 2.x do ESP32 só compara nomes DNS no SAN; sem SAN ele compara o CN com o IP.
- Validade desde 1970: o ESP32 consegue validar antes de acertar o relógio.
- Firmware pelo Wi-Fi também só por `https://…:8444` com a mesma CA.
- `ws://` é recusado (exceto com `ALLOW_INSECURE_DEVICES=1` no `.env`, só para depurar).

## Painel em HTTPS

| Porta | Quem usa | Certificado |
|---|---|---|
| 8443 (HTTPS) | painel na rede (celular, outros PCs) | "CA do painel": SAN com localhost, 127.0.0.1 e IP do PC; até 397 dias; renovado sozinho |
| 8444 (HTTPS/WSS) | ESP32 | "CA dos aparelhos": CN = IP, sem SAN (mbedTLS 2.x) |
| 8000 (HTTP) | painel em `localhost`; arquivos públicos | nenhum |

- A CA do painel tem **Name Constraints** críticas: só vale para `localhost`, `*.local` e redes privadas (10/8, 172.16/12, 192.168/16, 127/8, 169.254/16, fc00::/7, fe80::/10). Instalada no celular, não serve para imitar sites da internet, mesmo se a chave vazar.
- As duas CAs são separadas: a dos aparelhos nunca é instalada em navegadores.
- Pelo http da rede: páginas recebem 307 para o https, `/api/*` e `/ota/*` recebem 403. Ficam no http só `/instalar-ca.html`, `/painel-ca.crt` e `/device-ca.pem`. Em `localhost` o http continua (não sai do PC). Desligável com `FORCE_HTTPS=0`.

## Backup

`POST /api/backup/export {password?}` gera um JSON `jorge-backup` v1 com ajustes, aparelhos, alarmes (sem timers), agenda local, listas e notas. Com senha, os segredos vão em `secrets`: AES-256-GCM, chave por PBKDF2-SHA256 (600 mil rodadas, sal de 16 bytes), e o resto do arquivo entra como dado autenticado (AAD), então mudar qualquer campo invalida o arquivo.

`POST /api/backup/restore {backup, password?}` valida tudo (campos conhecidos, tipos, tamanhos, horários, datas, ids) antes de gravar e troca as tabelas numa transação. Alarmes de uma vez já vencidos voltam desligados; os que repetem recalculam o próximo toque. O reset de fábrica guarda antes um backup local em `data/backups/` (5 últimos), restaurável por `POST /api/backup/local/{nome}/restore`.

## Login do painel

Usuário e senha (padrão `admin` / `alexaclone`, troca obrigatória no primeiro acesso). Senha com PBKDF2-SHA256; sessão com token aleatório (no banco fica só o SHA-256 dele). Enquanto a senha padrão não for trocada, a API responde 403 para tudo, menos a troca de senha.

## Um pedido de voz

```mermaid
sequenceDiagram
    participant U as Você
    participant E as ESP32
    participant S as Servidor
    participant I as IA / serviços

    U->>E: diz "Jorge" (ou aperta o botão)
    E->>S: {"type":"button"}  (ou áudio contínuo → Vosk detecta a palavra)
    S->>E: state = listening
    E->>U: bipe, LED aceso
    loop enquanto você fala
        E->>S: áudio PCM 16 kHz (blocos de 128 ms)
    end
    S->>S: detecta silêncio → fim da fala
    S->>E: state = thinking
    S->>S: voz → texto
    alt comando conhecido (hora, alarme, lista, clima...)
        S->>S: intents.py resolve na hora
    else pergunta aberta
        S->>I: IA + ferramentas (pesquisa, agenda, clima...)
        I-->>S: resposta
    end
    S->>I: texto → voz (Edge TTS)
    S->>E: audio_start + PCM + audio_end
    E->>U: fala a resposta
```

## Alarme com resumo do dia

```mermaid
sequenceDiagram
    participant S as Agendador (servidor)
    participant E as ESP32
    participant U as Você
    S->>S: alarme chegou na hora
    S->>E: {"type":"alarm"}
    E->>U: bi-bi-bi (gerado no próprio ESP32)
    U->>E: aperta o botão
    E->>S: {"type":"alarm_stopped"}
    S->>S: monta o resumo: hora, clima, agenda do dia, afazeres
    S->>E: fala o resumo
```

## Despertador sem servidor

```mermaid
sequenceDiagram
    participant S as Servidor
    participant E as ESP32
    S->>E: {"type":"alarms","now":...,"items":[{"id","at" (UTC)}]}
    E->>E: guarda na NVS, acerta o relógio (NTP ou "now")
    Note over S,E: o PC desliga ou a rede cai
    E->>E: chegou "at" e o servidor não mandou o alarme em 20 s
    E->>E: toca sozinho (volume do despertador)
```

O servidor reenvia a lista sempre que um alarme muda (a cada 5 s ele compara). Alarmes que passaram há mais de 10 minutos (aparelho estava desligado) não tocam atrasados.

## Conversa contínua

Se a resposta termina com "?", o servidor volta a ouvir por 4 segundos sem precisar da palavra de ativação. Se ninguém falar, volta a esperar em silêncio.

## Música

1. `music.resolve()` procura na pasta `server/musicas`, depois nas rádios cadastradas e por fim no YouTube (yt-dlp).
2. O ffmpeg decodifica para PCM 16 bits mono 24 kHz.
3. `Device.stream_music()` envia ao ESP32 em tempo real, mantendo ~0,5 s de folga.
4. O ESP32 troca o I2S para 24 kHz no `audio_start` e volta para 16 kHz no `audio_end`.
5. Botão durante a música: para e já começa a ouvir.

## Protocolo ESP32 ⇄ servidor

`wss://SERVIDOR:8444/ws/device?token=DEVICE_TOKEN&id=ID&fw=VERSAO` (TLS; o ESP32 confere o certificado com a CA fixada nele)

| Direção | Mensagem | Significado |
|---|---|---|
| ESP32 → servidor | binário | PCM 16 bits mono 16 kHz do microfone |
| ESP32 → servidor | `{"type":"button"}` | botão apertado |
| ESP32 → servidor | `{"type":"alarm_stopped","id":N}` | desligou o alarme |
| servidor → ESP32 | `{"type":"config",...}` | modo, volume, ganho do mic, LED |
| servidor → ESP32 | `{"type":"state","state":...}` | idle, listening, thinking, speaking, music, paused |
| servidor → ESP32 | `{"type":"audio_start","rate":16000\|24000}` + binário + `{"type":"audio_end"}` | fala ou música |
| servidor → ESP32 | `{"type":"alarm","id":N,"label":...}` / `{"type":"alarm_stop"}` | tocar / parar alarme |
| servidor → ESP32 | `{"type":"beep","kind":"ok\|error"}`, `{"type":"no_speech"}` | sinais sonoros |
| servidor → ESP32 | `{"type":"alarms","now":T,"items":[...]}` | próximos alarmes para tocar sem o servidor |
| servidor → ESP32 | `{"type":"set_token","token":...}` | token trocado no painel |
| servidor → ESP32 | `{"type":"ota","url":...}` | baixar e gravar firmware novo |
| ESP32 → servidor | `{"type":"ota_result","ok":false,"error":...}` | só chega se a atualização falhar |
| ESP32 → servidor | `{"type":"health","heap","min_heap","max_block","rssi","ssid","uptime","reset","reset_bad","tls_fail","disconnects","alarms","clock_ok","last_error","fw"}` | saúde, a cada 30 s e ao conectar; o servidor guarda só esses campos, com tipo e tamanho conferidos |

## Dados (SQLite em `server/data/assistente.db`)

| Tabela | Conteúdo |
|---|---|
| `settings` | ajustes do painel (IA, voz, clima, Google Agenda, música…) |
| `alarms` | alarmes e timers |
| `events` | agenda local (quando o Google Agenda não está configurado) |
| `lists`, `list_items` | listas de compras, afazeres e outras |
| `devices` | ajustes de cada ESP32 |
| `history` | conversas |
| `notes` | notas rápidas |
| `state` | cronômetro, lembretes já avisados, último resumo diário, rotinas já executadas |
| `users`, `sessions` | login do painel |

## Decisões de projeto

Algumas escolhas parecem estranhas à primeira vista, mas são de propósito:

- **O ESP32 só capta e toca áudio.** Reconhecimento de voz, IA e agenda ficam no servidor: assim um ESP32
  comum, sem PSRAM, dá conta, e o despertador continua funcionando sozinho se o servidor cair.
- **Duas CAs próprias** em `server/data/tls/`: uma para os ESP32 (nunca vai para navegadores) e outra para o
  painel, com *Name Constraints* que a limitam à rede local. Instalar a do painel no celular não permite
  imitar sites da internet.
- **Certificado dos aparelhos sem SAN e com CN = IP:** o mbedTLS 2.x do ESP32 só compara IP pelo CN.
  A validade começa em 1970 para o ESP32 aceitar o certificado antes de acertar o relógio.
- **Confirmação no botão** para gravar Wi-Fi e servidor recebidos pelo Bluetooth: quem estiver só no alcance
  do Bluetooth não consegue sequestrar o aparelho.
- **Versões fixas** (`server/versoes-testadas.txt` e `firmware/platformio.ini`): o projeto continua
  funcionando igual mesmo depois de um tempo. O NimBLE fica na 1.x de propósito (a 2.x muda a API).
- **Python 3.11 no mínimo:** no 3.10 o `datetime.fromisoformat` não lê datas com `Z`, que vêm da IA e do
  Google Agenda.
- **Testes nunca vão para o ESP32:** rodam no PC antes de cada build (`firmware/scripts/testes_antes_do_build.py`;
  `PULAR_TESTES=1` pula numa emergência).
- **O aparelho guarda o IP do servidor:** por isso a recomendação de reservar o IP do PC no roteador.
  Descoberta automática (mDNS) está entre as próximas ideias.

## Mapa do código

- `firmware/src/`: `main.cpp` (botão, setup, loop), `server.cpp` (wss e comandos), `provisioning.cpp`
  (Wi-Fi e Bluetooth), `audio.cpp`, `alarms.cpp`, `led.cpp`, `ota.cpp`, `health.cpp`, `state.h` (estado e
  funções compartilhadas). A lógica pura e testável fica em `firmware/include/logic.h`.
- `server/app/`: `main.py` (app, segurança, https), `routes/` (API por assunto), `devices.py` (sessão de cada
  ESP32), `assistant.py` + `intents.py` (o "cérebro"), `scheduler.py`, `tls.py`, `backup.py`, `auth.py`, `db.py`.
- `server/web/`: painel (HTML, CSS e JS sem framework). `docs/configurar.html`: página do Bluetooth.
- `server/tests/`: um arquivo por área (intenções, segurança, canal do aparelho, funções, painel, HTTPS,
  backup, saúde).
