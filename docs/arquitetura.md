# Arquitetura do software

## Componentes

```mermaid
flowchart LR
    subgraph ESP["ESP32 (firmware)"]
        MIC[INMP441<br/>microfone I2S] --> FW[main.cpp]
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
        SCH[agendador<br/>main.py] --> AG & CAL
        API[API REST<br/>/api/*] --> BRAIN
        DB[(SQLite)]
        AG & LST & CAL --- DB
    end

    FW <-->|"áudio PCM + JSON"| WS
    PANEL[Painel web / app no celular] <-->|HTTP| API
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
    P->>E: {"cmd":"wifi","ssid","pass","host","port","token"}
    E->>E: salva na NVS e conecta no Wi-Fi
    E-->>P: {"st":"ok","ip":...}
    E->>E: desliga o Bluetooth (4 s depois)
    E->>S: WebSocket com o DEVICE_TOKEN
```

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
