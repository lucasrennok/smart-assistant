#pragma once
// ===================== Pinos (ajuste se ligar diferente) =====================

// Microfone I2S INMP441
#define MIC_PIN_SCK   33   // SCK  (bit clock)
#define MIC_PIN_WS    25   // WS   (word select / LRCL)
#define MIC_PIN_SD    32   // SD   (dados)
// L/R do INMP441 no GND = canal esquerdo. Se o microfone ficar mudo, troque para I2S_CHANNEL_FMT_ONLY_RIGHT
#define MIC_CHANNEL_FMT I2S_CHANNEL_FMT_ONLY_LEFT

// Amplificador I2S MAX98357A
#define SPK_PIN_BCLK  26   // BCLK
#define SPK_PIN_LRC   27   // LRC
#define SPK_PIN_DIN   22   // DIN

// Botões: o BOOT da placa (GPIO 0) e um botão externo opcional (GPIO 4 → GND).
// Os dois fazem a mesma coisa. LED: o LED azul da placa (GPIO 2).
#define BUTTON_PIN      0
#define BUTTON_EXT_PIN  4
#define LED_PIN         2

// Anel de LEDs WS2812 / NeoPixel (opcional, estilo Alexa). -1 = desligado.
// Ligação: DIN do anel → GPIO 13, 5V → VIN, GND → GND.
#define LED_RING_PIN    -1
#define LED_RING_COUNT  12

// ===================== Outros =====================
#define FW_VERSION       "1.1.0"
#define SAMPLE_RATE      16000
#define AP_PASSWORD      "assistente"   // senha da rede de configuração "Assistente-XXXX"
#define LONG_PRESS_MS    3000           // segurar 3 s: abre o portal de configuração
#define RESET_PRESS_MS   10000          // segurar 10 s: apaga Wi-Fi e configurações
#define MAX_LOCAL_ALARMS 20             // alarmes guardados para tocar sem o servidor
#define SERVER_GRACE_S   20             // conectado: espera o servidor mandar o alarme por até 20 s
#define NTP_SERVER       "pool.ntp.org"
