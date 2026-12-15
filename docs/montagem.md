# Montagem da assistente

Guia para montar o hardware do zero, testando cada parte antes de juntar tudo. Leva umas 2 horas com protoboard.

![Esquema de ligação](esquema.svg)

## Visão geral

```
                    ┌──────────────────────────────────────────┐
                    │                 CAIXA                    │
   fonte USB 5 V ──►│  ESP32 DevKit                            │
                    │    ├─ I2S0 ◄── INMP441 (mic, no topo)    │
                    │    ├─ I2S1 ──► MAX98357A ──► alto-falante│
                    │    ├─ GPIO 4 ◄── botão (topo)            │
                    │    └─ GPIO 2 ──► LED                     │
                    └──────────────────────────────────────────┘
                                   │ Wi-Fi
                                   ▼
                    PC com o servidor (voz, IA, agenda, música)
```

O ESP32 só capta e toca áudio. Quem pensa é o servidor no PC: por isso o ESP32 comum (sem PSRAM) dá conta.

## Lista de peças

| Qtd | Peça | Para quê | Faixa de preço* |
|---|---|---|---|
| 1 | ESP32 DevKit (ESP-WROOM-32, 30 ou 38 pinos) | cérebro do aparelho | você já tem |
| 1 | Microfone I2S **INMP441** | ouvir | R$ 15–30 |
| 1 | Amplificador I2S **MAX98357A** | tocar | R$ 20–40 |
| 1 | Alto-falante 4 Ω ou 8 Ω, 3 W, 40–57 mm | som | R$ 10–25 |
| 1 | Capacitor eletrolítico 470–1000 µF, 10 V ou mais | estabilizar a alimentação do amplificador | R$ 1–3 |
| 1 | Botão táctil 12 mm (opcional) | falar / parar alarme | R$ 1–3 |
| 1 | LED 5 mm + resistor 220 Ω (opcional) | status visível fora da caixa | R$ 1 |
| 1 | Anel WS2812 / NeoPixel 12 LEDs (opcional, no lugar do LED) | visual estilo Alexa | R$ 15–30 |
| 1 | Fonte USB 5 V / 2 A + cabo micro-USB ou USB-C | alimentação | R$ 15–30 |
| — | Protoboard 400 furos + jumpers macho-fêmea | protótipo | R$ 15–30 |
| — | Placa perfurada, fios, solda | versão final | R$ 10–20 |
| 1 | Caixa (pote plástico, caixa de MDF ou impressão 3D) | acabamento | variável |

\* Faixas aproximadas de lojas brasileiras; confira antes de comprar.

Ferramentas: ferro de solda, alicate de corte, multímetro (ajuda muito), cola quente.

## Pinos usados

| De | Para | Pino do ESP32 |
|---|---|---|
| INMP441 VDD | 3V3 | 3V3 |
| INMP441 GND e L/R | GND | GND |
| INMP441 SCK | I2S0 BCK | GPIO 33 |
| INMP441 WS | I2S0 WS | GPIO 25 |
| INMP441 SD | I2S0 DATA IN | GPIO 32 |
| MAX98357A VIN | 5 V | VIN |
| MAX98357A GND | GND | GND |
| MAX98357A BCLK | I2S1 BCK | GPIO 26 |
| MAX98357A LRC | I2S1 WS | GPIO 27 |
| MAX98357A DIN | I2S1 DATA OUT | GPIO 22 |
| Botão externo | ↔ GND | GPIO 4 |
| LED externo (+ resistor 220 Ω) | ↔ GND | GPIO 2 |
| Anel WS2812 DIN (opcional) | dados dos LEDs | GPIO 13 |

Todos os pinos podem ser trocados em `firmware/include/config.h`. Evite GPIO 6–11 (memória flash) e GPIO 34–39 (só entrada).

## Passo a passo

### 1. ESP32 sozinho

1. Grave o firmware (README, seção Firmware).
2. Abra o Serial Monitor (115200). Deve aparecer `[boot] Assistente ESP32 ... id esp32-xxxxxx`.
3. Sem Wi-Fi configurado ele liga o Bluetooth (três bipes subindo; aparece como **Jorge-XXXX**). Configure pelo painel em **Aparelhos → Configurar por Bluetooth** e, quando o LED piscar muito rápido, **aperte o botão** para confirmar (detalhes no README).
4. Com o servidor rodando, o aparelho aparece em **Aparelhos** no painel e o LED da placa para de piscar.

Se ele não conectar: confira o IP do PC, as portas 8000 e 8444 (e 8443 para o painel no celular), o DEVICE_TOKEN e se o firewall do Windows liberou o Python. O cartão do aparelho em **Aparelhos** mostra a saúde dele (memória, sinal do Wi-Fi, último erro).

### 2. Amplificador e alto-falante

1. Desligue o USB.
2. Ligue o MAX98357A: VIN → VIN, GND → GND, BCLK → 26, LRC → 27, DIN → 22.
3. Solde/encaixe o capacitor entre VIN (+, perna longa) e GND (−) bem perto do amplificador.
4. Ligue o alto-falante nos bornes + e −.
5. Ligue o USB: ao ligar o Bluetooth ele toca três bipes e, ao conectar no servidor, **dois bipes**. No painel, botão **Bipe** também testa.

Sem som? Confira BCLK/LRC invertidos e se o VIN está mesmo no 5 V (no pino VIN, não no 3V3).

### 3. Microfone

1. Desligue o USB.
2. Ligue o INMP441: VDD → **3V3** (nunca 5 V), GND → GND, L/R → GND, SCK → 33, WS → 25, SD → 32.
3. Ligue o USB e fale "Jorge" (ou aperte o botão): o LED acende enquanto ouve e a frase aparece no painel (Aparelhos → Último pedido).

Ele não entende nada?
- Aumente o **ganho do microfone** do aparelho no painel (24 a 32).
- Se o áudio vier mudo, troque `MIC_CHANNEL_FMT` para `I2S_CHANNEL_FMT_ONLY_RIGHT` em `config.h` (alguns módulos/núcleos invertem o canal).
- Fios do microfone curtos (menos de 15 cm) evitam chiado.

### 4. Botão e LED externos (opcional)

- Botão entre GPIO 4 e GND (o firmware já liga o resistor interno de pull-up).
- LED externo: GPIO 2 → resistor 220 Ω → LED (+) e LED (−) → GND. Ele pisca junto com o LED da placa.

### 4b. Anel de LEDs (opcional)

1. DIN do anel → GPIO 13, 5V → VIN, GND → GND. Um resistor de 330 Ω em série no DIN protege o primeiro LED.
2. Em `firmware/include/config.h`, mude `#define LED_RING_PIN -1` para `13` (e `LED_RING_COUNT` se o anel tiver outra quantidade).
3. Grave de novo. Cores: ciano ouvindo, azul girando pensando, pulsando falando, roxo música, laranja alarme, ponto vermelho sem conexão. No modo noite o brilho cai.
4. Na caixa, o anel fica no topo, em volta do furo do microfone ou do botão.

### 5. Versão final (placa perfurada)

Depois que tudo funcionar na protoboard:

1. Solde barras de pinos fêmea na placa perfurada para encaixar o ESP32 e os dois módulos (fica fácil trocar uma peça).
2. Faça as trilhas de GND e 5 V mais grossas (ou com dois fios).
3. Mantenha o microfone o mais longe possível do alto-falante, de preferência em faces diferentes da caixa.

### 6. Caixa

```
      vista lateral                         vista de cima
   ┌──────────────────┐ ◄ furo do mic     ┌──────────────────┐
   │  [INMP441]   (o) │ ◄ botão           │   o   (mic)      │
   │                  │                   │        ( ) botão │
   │   ESP32 + placa  │                   │   ●  LED         │
   │                  │                   └──────────────────┘
   │ ░░░░░░░░░░░░░░░░ │ ◄ espuma (separa mic do alto-falante)
   │ (( alto-falante ))│ ◄ furos na frente ou embaixo
   └──────────────────┘
        ▲ cabo USB atrás
```

Dicas:

- Furo de 2–3 mm alinhado com o furo do INMP441 (o furo do sensor fica do lado de baixo da plaquinha em muitos módulos; nesse caso vire o módulo com o furo para fora).
- Uma camada de espuma entre o alto-falante e o resto reduz eco e vibração no microfone.
- Furos de saída de som na frente do alto-falante e alguns de ventilação.
- Deixe o acesso ao USB para regravar o firmware.
- Cola quente para fixar módulos; parafusos para a tampa.

## Alimentação

- Use fonte de **5 V / 2 A**. A porta USB do PC às vezes não aguenta o pico do amplificador em volume alto e o ESP32 reinicia (o capacitor ajuda).
- Consumo aproximado: 100–150 mA ouvindo, até ~600 mA com som alto.

## Checklist de problemas

| Sintoma | Causa provável |
|---|---|
| LED piscando duas vezes seguidas | Bluetooth ligado esperando configuração (sem Wi-Fi conhecido) |
| LED piscando curtinho sem parar | sem Wi-Fi ou sem servidor: confira IP/porta/token e firewall. Se o IP do PC mudou, configure de novo pelo Bluetooth (botão 3 s) e reserve o IP no roteador |
| LED piscando muito rápido depois de mandar o Wi-Fi | está esperando você **apertar o botão** para confirmar (60 s) |
| Página diz "esperando confirmação no botão" | aperte o botão do Jorge, ou espere 60 s para mandar de novo |
| Aviso "reiniciou sozinho (brownout)" no painel | fonte ou cabo USB fracos: use fonte de 2 A e cabo curto |
| Aviso "sinal do Wi-Fi fraco" | aproxime do roteador (abaixo de -80 dBm o áudio falha) |
| Navegador não acha o Jorge-XXXX | use Chrome/Edge, página em https (no celular: `https://IP-DO-PC:8443/configurar.html` com o certificado do painel instalado) ou localhost, Bluetooth do PC/celular ligado; segure o botão 3 s para ligar o Bluetooth |
| Reinicia quando fala alto | fonte fraca ou falta o capacitor no amplificador |
| Chiado ou zumbido | fios do mic longos, GND ruim, mic perto do alto-falante |
| Microfone sempre mudo | canal L/R: troque `MIC_CHANNEL_FMT` ou ligue L/R no GND |
| Corta minha frase | aumente "Silêncio para encerrar" nos Ajustes |
| Ativa sozinho (modo palavra) | aumente o limiar ou use uma palavra menos comum |
| Som da música picotando | Wi-Fi fraco: aproxime do roteador; o firmware já desliga a economia de energia do Wi-Fi |

## Melhorias futuras de hardware

- **ESP32-S3 com PSRAM**: dá para rodar a palavra de ativação no próprio chip (ESP-SR) e não mandar áudio contínuo.
- **Dois microfones** para reduzir ruído (precisa de processamento extra).
- **Bateria 18650 + carregador TP4056 + step-up 5 V** para ficar portátil.
