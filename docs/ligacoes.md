# Ligações

Pinos padrão (mude em `firmware/include/config.h` se precisar). Desenho completo: [esquema.svg](esquema.svg). Passo a passo da montagem: [montagem.md](montagem.md).

![Esquema de ligação](esquema.svg)

## Microfone INMP441

| INMP441 | ESP32 |
|---|---|
| VDD | 3V3 |
| GND | GND |
| L/R | GND (canal esquerdo) |
| SCK | GPIO 33 |
| WS | GPIO 25 |
| SD | GPIO 32 |

## Amplificador MAX98357A

| MAX98357A | ESP32 |
|---|---|
| VIN | 5V (VIN da placa) |
| GND | GND |
| BCLK | GPIO 26 |
| LRC | GPIO 27 |
| DIN | GPIO 22 |
| GAIN | desligado (9 dB) ou GND (12 dB) |
| SD | desligado (liga sozinho) |

Alto-falante nos terminais **+ / −** do MAX98357A. Capacitor eletrolítico de 470–1000 µF entre VIN (+) e GND (−) do amplificador.

## Botão e LED

| Peça | ESP32 |
|---|---|
| Botão | BOOT da placa (GPIO 0) já funciona; botão externo opcional: entre **GPIO 4** e GND |
| LED | LED azul da placa (GPIO 2) |
| Anel WS2812 (opcional) | DIN → **GPIO 13**, 5V → VIN, GND → GND; ative com `LED_RING_PIN 13` |

```
                 ESP32 DevKit
             ┌─────────────────┐
   INMP441   │                 │   MAX98357A
  VDD ───────┤ 3V3         VIN ├────────── VIN
  GND ───────┤ GND         GND ├────────── GND
  L/R ───────┤ GND             │
  SCK ───────┤ 33           26 ├────────── BCLK
  WS  ───────┤ 25           27 ├────────── LRC
  SD  ───────┤ 32           22 ├────────── DIN
             │                 │            └─ alto-falante (+ / −)
             │ 0 BOOT  4 botão │
             │ 2 LED           │
             └─────────────────┘
```

Dicas:

- Mantenha os fios do microfone curtos e longe do alto-falante: reduz chiado e eco.
- Aponte o furo do INMP441 (fica embaixo da plaquinha em muitos modelos) para fora da caixa.
- Se alimentar pelo USB do PC e o som falhar em volume alto, use uma fonte USB de 5 V/2 A.
