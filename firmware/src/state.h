#pragma once
// Estado compartilhado entre os módulos do firmware (definições em state.cpp).
#include <Arduino.h>
#include <ArduinoJson.h>
#include <NimBLEDevice.h>
#include <Preferences.h>
#include <WebSocketsClient.h>

#include "config.h"
#include "logic.h"

#if LED_RING_PIN >= 0
#include <Adafruit_NeoPixel.h>
extern Adafruit_NeoPixel ring;
#endif

#define MIC_PORT I2S_NUM_0
#define SPK_PORT I2S_NUM_1

// alarmes guardados localmente (hora em epoch UTC)
struct LocalAlarm {
  int id;
  uint32_t at;
  bool fired;
};

extern Preferences prefs;
extern String serverHost, deviceToken, deviceName, deviceId, wifiSsid, wifiPass;
extern uint16_t serverPort;
extern uint16_t tlsPort;
extern String caPem;
extern String pendingCa;
extern logic::ChunkAssembler caChunks;
extern WebSocketsClient ws;
extern bool wsConnected;
extern String serverState;
extern String mode;
extern int volume;
extern int micGain;
extern bool ledEnabled;
extern bool playing;
extern bool ringing;
extern int ringingId;
extern unsigned long ringStarted;
extern float dcOffset;
extern uint32_t spkRate;
extern int alarmVolume;
extern bool nightMode;
extern LocalAlarm localAlarms[MAX_LOCAL_ALARMS];
extern int localAlarmCount;
extern bool reconnectPending;
extern bool bleActive;
extern NimBLECharacteristic* bleStatus;
extern String blePending;
extern volatile bool bleHasPending;
extern unsigned long bleOffAt;
extern unsigned long bleManualUntil;
extern bool wsStarted;
// confirmação física da configuração pelo Bluetooth
extern String confirmWifi;          // comando "wifi" esperando o botão (vazio = nada esperando)
extern String confirmCa;            // certificado congelado junto com ele
extern uint32_t confirmDeadline;
extern volatile bool confirmPressed;
// saúde do aparelho (enviada ao servidor)
extern String lastError;
extern uint32_t tlsFailures;
extern uint32_t disconnects;

// ---------------- funções de cada módulo ----------------

// audio.cpp
void setupMic();
void setupSpeaker();
void setSpeakerRate(uint32_t rate);
void playPcm(const uint8_t* data, size_t len);
void beep(int freq, int ms, float level = 0.35f, int volOverride = -1);
void streamMic();
void flushMic();

// led.cpp
#if LED_RING_PIN >= 0
void updateRing(unsigned long t);
#endif
void updateLed();

// alarms.cpp
void saveLocalAlarms();
void loadLocalAlarms();
void markAlarmFired(int id);
bool clockValid();
void restartKeepingClock();
void restoreClock();
void startRinging(int id);
void checkLocalAlarms();
void handleAlarmList(JsonDocument& doc);
void ringStep();

// ota.cpp
void runOta(const String& url);

// server.cpp
void sendJson(const JsonDocument& doc);
void sendType(const char* type);
void stopRinging(bool notifyServer);
void handleText(uint8_t* payload, size_t length);
void onWsEvent(WStype_t type, uint8_t* payload, size_t length);
bool fetchCaFirstContact();
bool connectWebSocket();

// provisioning.cpp
void loadPrefs();
bool connectWifi(uint32_t timeoutMs);
void onWifiConnected();
void bleSetStatus(JsonDocument& doc);
void bleReadyStatus();
void startBle();
void stopBle();
void bleScanNetworks();
void bleFail(const char* err);
void bleReceiveCa(JsonDocument& doc);
const char* bleValidateWifi(JsonDocument& doc);
void bleRequestConfirmation(JsonDocument& doc);
void bleApplyWifi(JsonDocument& doc);
void handleBle();
void watchWifi();
void requestBleMode();
void factoryReset();

// health
void noteError(const char* text);
void sendHealth();

// main.cpp
void onShortPress();
void handleButton();
