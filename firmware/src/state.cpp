// Definição das variáveis globais declaradas em state.h
#include "state.h"

#if LED_RING_PIN >= 0
Adafruit_NeoPixel ring(LED_RING_COUNT, LED_RING_PIN, NEO_GRB + NEO_KHZ800);
#endif

// ---------------- configuração salva ----------------
Preferences prefs;
String serverHost, deviceToken, deviceName, deviceId, wifiSsid, wifiPass;
uint16_t serverPort = 8000;            // HTTP comum: só para baixar o certificado público da CA
uint16_t tlsPort = DEVICE_TLS_PORT;    // conexão criptografada (wss/https)
String caPem;                          // certificado da CA do servidor (fixado no aparelho)
String pendingCa;                      // CA recebida pelo Bluetooth, salva junto com o Wi-Fi
logic::ChunkAssembler caChunks;

// ---------------- estado ----------------
WebSocketsClient ws;
bool wsConnected = false;
String serverState = "idle";   // idle | listening | thinking | speaking
String mode = "button";        // button | wake
int volume = 70;               // 0..100
int micGain = 16;
bool ledEnabled = true;
bool playing = false;
bool ringing = false;
int ringingId = -1;
unsigned long ringStarted = 0;
float dcOffset = 0;
uint32_t spkRate = SAMPLE_RATE;  // muda para 24 kHz quando toca música
int alarmVolume = 80;
bool nightMode = false;

LocalAlarm localAlarms[MAX_LOCAL_ALARMS];
int localAlarmCount = 0;
bool reconnectPending = false;

// Bluetooth de configuração
bool bleActive = false;
NimBLECharacteristic* bleStatus = nullptr;
String blePending;
volatile bool bleHasPending = false;
unsigned long bleOffAt = 0;       // quando desligar o BLE depois de conectar no Wi-Fi
unsigned long bleManualUntil = 0; // pedido pelo botão: não volta sozinho para a rede antiga por 5 min
bool wsStarted = false;

// confirmação física da configuração pelo Bluetooth
String confirmWifi;
String confirmCa;
uint32_t confirmDeadline = 0;
volatile bool confirmPressed = false;

// saúde do aparelho
String lastError;
uint32_t tlsFailures = 0;
uint32_t disconnects = 0;
