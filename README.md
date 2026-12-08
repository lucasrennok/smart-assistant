# Smart Assistant: assistente de voz com ESP32

Uma assistente de voz caseira, tipo Alexa / "Ok Google". O **ESP32** é o ouvido e a boca (microfone + alto-falante) e um **servidor no seu PC** faz o trabalho pesado: entende a voz, responde com IA e pesquisa na internet, além de cuidar de alarmes, agenda, listas e música. Um **painel web**, que também instala no celular como app, serve para configurar e usar tudo.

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
| **Volume e controle** | "volume cinquenta", "aumenta o volume", "para" |

Hora, alarmes, timers, cronômetro, listas e agenda local **funcionam sem IA**. Sem IA configurada, "pesquisa sobre…" responde com o resumo do primeiro resultado da busca.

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

Na primeira execução ele cria `server/.env` e mostra no terminal:

- **ADMIN_TOKEN**: senha do painel
- **DEVICE_TOKEN**: vai no ESP32
- o **IP do PC** na rede (o ESP32 e o celular usam esse IP)

Abra `http://localhost:8000` e entre com o ADMIN_TOKEN.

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

A **palavra de ativação** sempre usa o Vosk local. Use uma palavra do vocabulário português que não apareça muito na conversa, como "computador". Nomes estrangeiros ("jarvis", "alexa") podem não existir no modelo pequeno.

### Voz

Vozes neurais do Microsoft Edge (`edge-tts`): naturais em pt-BR, mas **precisam de internet**.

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

### Música

"Toca [algo]" procura nesta ordem:

1. **Pasta `server/musicas`**: coloque seus MP3/FLAC/M4A (pode usar subpastas por artista). "Toca minhas músicas" embaralha tudo.
2. **Rádios** cadastradas em Ajustes → Música (uma por linha: `Nome=URL do stream`).
3. **YouTube**, via `yt-dlp` (uso pessoal; respeite os termos do serviço). Se parar de funcionar, atualize com `pip install -U yt-dlp`.

O `ffmpeg` já vem pelo pacote `imageio-ffmpeg`. A música vai para o ESP32 em 24 kHz mono: num alto-falante pequeno fica bom para ouvir de fundo.

Durante a música o microfone fica desligado (para não se ouvir). Aperte o botão para parar e já falar um comando. Pelo painel (Aparelhos) também dá para tocar, pausar, pular e parar.

## 2. Firmware (ESP32)

1. Instale o **VS Code** + extensão **PlatformIO**.
2. Abra a pasta `firmware` no VS Code.
3. Se ligou os pinos diferente, edite `include/config.h`.
4. Conecte o ESP32 no USB e clique em **Upload** (seta → na barra de baixo).
5. Abra o **Serial Monitor** (115200) para acompanhar.

### Primeira configuração

1. Sem configuração, ele cria a rede Wi-Fi **Assistente-XXXX** (senha `assistente`).
2. Conecte o celular nela: abre uma página (se não abrir, acesse `192.168.4.1`).
3. **Configure WiFi**: escolha sua rede, digite a senha e preencha **IP do servidor**, porta `8000` e o **DEVICE_TOKEN**.
4. Ele toca dois bipes e aparece em **Aparelhos** no painel.

### Botão (BOOT da placa ou externo no GPIO 4)

| Ação | O que faz |
|---|---|
| Toque rápido | começa a ouvir · interrompe a fala ou a música · desliga o alarme |
| Segurar 3 s | abre o portal de configuração de novo |
| Segurar 10 s | apaga tudo e reinicia |

### LED (GPIO 2)

| LED | Estado |
|---|---|
| piscadinha curta | sem Wi-Fi ou sem servidor |
| aceso | ouvindo |
| piscando rápido | pensando |
| piscando devagar | falando |
| piscando bem devagar | tocando música |

## 3. Usando

Em **Aparelhos**, escolha o modo de cada ESP32:

- **Botão**: aperta, bipa, você fala, ele responde.
- **Palavra de ativação**: o ESP32 manda o áudio continuamente para o PC, que espera a palavra ("computador"). Fale a palavra, espere o bipe e faça o pedido, ou fale tudo direto.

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

- Painel e ESP32 usam tokens diferentes (`ADMIN_TOKEN` e `DEVICE_TOKEN` em `server/.env`, fora do git).
- Feito para **rede local**. Não exponha a porta 8000 na internet sem proxy com HTTPS e autenticação.
- Chaves de API e a chave do Google ficam no banco local e não voltam para o painel.
- No modo palavra de ativação, o áudio vai continuamente do ESP32 para o seu PC (não sai da rede, exceto o trecho do pedido se você usar o Whisper por API).

## Estrutura

```
smart-assistant/
├── firmware/                  ESP32 (PlatformIO / Arduino)
│   ├── platformio.ini
│   ├── include/config.h       pinos e opções
│   └── src/main.cpp
├── server/                    Python (FastAPI)
│   ├── run.py                 HTTP 8000 (+ HTTPS 8443 com certificado)
│   ├── iniciar.bat            atalho para Windows
│   ├── app/
│   │   ├── main.py            API, WebSocket do ESP32 e agendador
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
│   │   ├── services.py        IA, pesquisa, Vosk/Whisper, Edge TTS
│   │   └── db.py              SQLite e ajustes
│   ├── web/                   painel (PWA): HTML/CSS/JS puro
│   └── scripts/               modelo Vosk e certificado HTTPS
└── docs/                      montagem, esquema, pinos e arquitetura
```

## Ideias para depois

- ESP32-S3 com palavra de ativação no próprio chip (ESP-SR).
- Controlar lâmpadas e tomadas (MQTT / Home Assistant) como novas ferramentas da IA.
- Spotify Connect ou Google Tasks.
- App Flutter nativo usando a mesma API do painel.
