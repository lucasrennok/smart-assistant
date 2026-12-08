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
```

## Um pedido de voz

```mermaid
sequenceDiagram
    participant U as Você
    participant E as ESP32
    participant S as Servidor
    participant I as IA / serviços

    U->>E: aperta o botão (ou diz "computador")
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

## Música

1. `music.resolve()` procura na pasta `server/musicas`, depois nas rádios cadastradas e por fim no YouTube (yt-dlp).
2. O ffmpeg decodifica para PCM 16 bits mono 24 kHz.
3. `Device.stream_music()` envia ao ESP32 em tempo real, mantendo ~0,5 s de folga.
4. O ESP32 troca o I2S para 24 kHz no `audio_start` e volta para 16 kHz no `audio_end`.
5. Botão durante a música: para e já começa a ouvir.

## Protocolo ESP32 ⇄ servidor

`ws://SERVIDOR:8000/ws/device?token=DEVICE_TOKEN&id=ID&fw=VERSAO`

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

## Dados (SQLite em `server/data/assistente.db`)

| Tabela | Conteúdo |
|---|---|
| `settings` | ajustes do painel (IA, voz, clima, Google Agenda, música…) |
| `alarms` | alarmes e timers |
| `events` | agenda local (quando o Google Agenda não está configurado) |
| `lists`, `list_items` | listas de compras, afazeres e outras |
| `devices` | ajustes de cada ESP32 |
| `history` | conversas |
| `state` | cronômetro, lembretes já avisados, último resumo diário |
