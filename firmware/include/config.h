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
#define FW_VERSION       "1.4.0"
#define SAMPLE_RATE      16000
#define BLE_NAME_PREFIX  "Jorge-"       // nome no Bluetooth durante a configuração: Jorge-XXXX
#define LONG_PRESS_MS    3000           // segurar 3 s: liga o Bluetooth para trocar o Wi-Fi
#define WIFI_TIMEOUT_MS  20000
#define BLE_CONFIRM_MS   60000          // tempo para apertar o botão e confirmar a configuração          // tempo para conectar no Wi-Fi
#define WIFI_LOST_MS     180000         // sem Wi-Fi por 3 min e a rede sumiu: volta ao Bluetooth

// Bluetooth (BLE) de configuração — os mesmos UUIDs estão em docs/configurar.html
#define BLE_SERVICE_UUID "6a6f7267-6500-4c0a-9e5f-000000000001"
#define BLE_CONFIG_UUID  "6a6f7267-6500-4c0a-9e5f-000000000002"   // escrita: comandos em JSON
#define BLE_STATUS_UUID  "6a6f7267-6500-4c0a-9e5f-000000000003"   // leitura/aviso: estado em JSON
#define RESET_PRESS_MS   10000          // segurar 10 s: apaga Wi-Fi e configurações
#define MAX_LOCAL_ALARMS 20             // alarmes guardados para tocar sem o servidor
#define SERVER_GRACE_S   20             // conectado: espera o servidor mandar o alarme por até 20 s
#define NTP_SERVER       "pool.ntp.org"
#define DEVICE_TLS_PORT  8444           // porta criptografada do servidor (wss/https)
