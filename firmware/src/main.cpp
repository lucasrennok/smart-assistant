/*
 * Assistente de voz com ESP32 — firmware
 *
 * O ESP32 é o "ouvido e a boca": capta o áudio do microfone I2S, envia ao servidor
 * por WebSocket e toca no alto-falante a resposta que o servidor manda.
 * O reconhecimento de voz, a IA, os alarmes e a agenda ficam no servidor (PC).
 *
 * Botão (BOOT da placa ou botão externo no GPIO 4):
 *   toque rápido ...... fala com a assistente / interrompe a fala ou a música / para o alarme
 *   segurar 3 s ....... liga o Bluetooth para trocar o Wi-Fi / servidor
 *   segurar 10 s ...... apaga tudo (Wi-Fi incluso) e reinicia
 *
 * Configuração por Bluetooth: sem Wi-Fi conhecido por perto, o ESP32 liga o BLE e aparece como
 * "Jorge-XXXX". A página docs/configurar.html (Chrome/Edge) manda a rede, a senha e o servidor.
 * Depois de conectar no Wi-Fi o Bluetooth desliga e só volta se a rede sumir.
 *
 * Despertador sem servidor: o servidor manda os próximos alarmes (hora em UTC). O ESP32 guarda
 * na memória (NVS), acerta o relógio pela internet (NTP) e toca sozinho se o servidor sumir.
 */
#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <HTTPUpdate.h>
#include <Preferences.h>
#include <WebSocketsClient.h>
#include <NimBLEDevice.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <driver/i2s.h>
#include <math.h>
#include <sys/time.h>
#include <time.h>

#include "config.h"
#include "logic.h"

#if LED_RING_PIN >= 0
#include <Adafruit_NeoPixel.h>
Adafruit_NeoPixel ring(LED_RING_COUNT, LED_RING_PIN, NEO_GRB + NEO_KHZ800);
#endif

#define MIC_PORT I2S_NUM_0
#define SPK_PORT I2S_NUM_1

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

// alarmes guardados localmente (hora em epoch UTC)
struct LocalAlarm {
  int id;
  uint32_t at;
  bool fired;
};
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

// ======================================================================
//                                ÁUDIO
// ======================================================================

void setupMic() {
  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  cfg.sample_rate = SAMPLE_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  cfg.channel_format = MIC_CHANNEL_FMT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 6;
  cfg.dma_buf_len = 512;
  cfg.use_apll = false;

  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = MIC_PIN_SCK;
  pins.ws_io_num = MIC_PIN_WS;
  pins.data_out_num = I2S_PIN_NO_CHANGE;
  pins.data_in_num = MIC_PIN_SD;

  i2s_driver_install(MIC_PORT, &cfg, 0, NULL);
  i2s_set_pin(MIC_PORT, &pins);
  i2s_zero_dma_buffer(MIC_PORT);
}

void setupSpeaker() {
  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
  cfg.sample_rate = SAMPLE_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
  cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;  // estéreo: mandamos o mesmo som nos dois lados
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 8;
  cfg.dma_buf_len = 512;
  cfg.use_apll = false;
  cfg.tx_desc_auto_clear = true;  // silêncio quando acabar o áudio

  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = SPK_PIN_BCLK;
  pins.ws_io_num = SPK_PIN_LRC;
  pins.data_out_num = SPK_PIN_DIN;
  pins.data_in_num = I2S_PIN_NO_CHANGE;

  i2s_driver_install(SPK_PORT, &cfg, 0, NULL);
  i2s_set_pin(SPK_PORT, &pins);
  i2s_zero_dma_buffer(SPK_PORT);
}

void setSpeakerRate(uint32_t rate) {
  if (rate == spkRate) return;
  i2s_set_sample_rates(SPK_PORT, rate);
  spkRate = rate;
}

// toca PCM 16 bits mono no alto-falante
void playPcm(const uint8_t* data, size_t len) {
  static int16_t stereo[1024];
  const int16_t* mono = (const int16_t*)data;
  size_t samples = len / 2;
  size_t i = 0;
  while (i < samples) {
    size_t n = min((size_t)512, samples - i);
    for (size_t k = 0; k < n; k++) {
      int16_t s = logic::applyVolume(mono[i + k], volume);  // curva de volume (testada em test/)
      stereo[2 * k] = s;
      stereo[2 * k + 1] = s;
    }
    size_t written;
    i2s_write(SPK_PORT, stereo, n * 4, &written, portMAX_DELAY);
    i += n;
  }
}

// bipe senoidal (bloqueia pelo tempo do bipe)
void beep(int freq, int ms, float level = 0.35f, int volOverride = -1) {
  static int16_t buf[256];
  setSpeakerRate(SAMPLE_RATE);
  int total = SAMPLE_RATE * ms / 1000;
  float phase = 0, step = 2 * PI * freq / SAMPLE_RATE;
  int vol = volOverride >= 0 ? volOverride : max(volume, 25);
  while (total > 0) {
    int n = min(128, total);
    for (int k = 0; k < n; k++) {
      float env = 1.0f;
      int16_t s = (int16_t)(sinf(phase) * 32767 * level * (vol / 100.0f) * env);
      buf[2 * k] = s;
      buf[2 * k + 1] = s;
      phase += step;
    }
    size_t written;
    i2s_write(SPK_PORT, buf, n * 4, &written, portMAX_DELAY);
    total -= n;
  }
}

// lê o microfone e envia ao servidor em blocos de 128 ms
void streamMic() {
  static int32_t raw[512];
  static int16_t out[2048];
  static size_t outCount = 0;

  size_t bytesRead = 0;
  i2s_read(MIC_PORT, raw, sizeof(raw), &bytesRead, pdMS_TO_TICKS(20));
  size_t n = bytesRead / 4;
  for (size_t i = 0; i < n; i++) {
    out[outCount++] = logic::micSample(raw[i], dcOffset, micGain);  // 24 → 16 bits, sem DC, com ganho
    if (outCount == 2048) {
      ws.sendBIN((uint8_t*)out, outCount * 2);
      outCount = 0;
    }
  }
}

void flushMic() {
  static int32_t trash[512];
  size_t r;
  i2s_read(MIC_PORT, trash, sizeof(trash), &r, 0);
}

// ======================================================================
//                                 LED
// ======================================================================

#if LED_RING_PIN >= 0
// anel: cor por estado (ouvindo = ciano, pensando = gira, falando = pulsa, música = roxo, alarme = laranja)
void updateRing(unsigned long t) {
  static unsigned long last = 0;
  if (t - last < 40) return;
  last = t;
  uint8_t bright = nightMode ? 15 : 60;
  ring.setBrightness(bright);
  ring.clear();
  bool online = WiFi.status() == WL_CONNECTED && wsConnected;
  if (bleActive && WiFi.status() != WL_CONNECTED) {
    uint8_t v = 40 + (uint8_t)(150 * (0.5f + 0.5f * sinf(t / 400.0f)));
    ring.fill(ring.Color(0, 0, v));  // azul pulsando: esperando configuração por Bluetooth
  } else if (!online) {
    if ((t / 500) % 2) ring.setPixelColor(0, ring.Color(255, 0, 0));
  } else if (ringing) {
    uint32_t c = (t / 250) % 2 ? ring.Color(255, 120, 0) : 0;
    ring.fill(c);
  } else if (!ledEnabled) {
    // apagado
  } else if (serverState == "listening") {
    ring.fill(ring.Color(0, 200, 255));
  } else if (serverState == "thinking") {
    int pos = (t / 60) % LED_RING_COUNT;
    for (int i = 0; i < 3; i++) ring.setPixelColor((pos + i) % LED_RING_COUNT, ring.Color(0, 120, 255));
  } else if (serverState == "speaking") {
    uint8_t v = 60 + (uint8_t)(120 * (0.5f + 0.5f * sinf(t / 150.0f)));
    ring.fill(ring.Color(0, v, v));
  } else if (serverState == "music" || serverState == "paused") {
    ring.fill(ring.Color(90, 0, 160));
  }
  ring.show();
}
#endif

void updateLed() {
  unsigned long t = millis();
#if LED_RING_PIN >= 0
  updateRing(t);
#endif
  bool on = false;
  if (bleActive && WiFi.status() != WL_CONNECTED) on = (t / 150) % 10 == 0 || (t / 150) % 10 == 2;  // pisca-pisca: Bluetooth
  else if (WiFi.status() != WL_CONNECTED || !wsConnected) on = (t / 120) % 8 == 0;  // piscadinha: sem conexão
  else if (ringing) on = (t / 150) % 2;
  else if (!ledEnabled) on = false;
  else if (serverState == "listening") on = true;
  else if (serverState == "thinking") on = (t / 100) % 2;
  else if (serverState == "speaking") on = (t / 400) % 2;
  else if (serverState == "music" || serverState == "paused") on = (t / 1000) % 2;
  digitalWrite(LED_PIN, on ? HIGH : LOW);
}

// ======================================================================
//                   ALARMES LOCAIS (tocam sem o servidor)
// ======================================================================

void saveLocalAlarms() {
  JsonDocument doc;
  JsonArray arr = doc.to<JsonArray>();
  for (int i = 0; i < localAlarmCount; i++) {
    JsonObject o = arr.add<JsonObject>();
    o["id"] = localAlarms[i].id;
    o["at"] = localAlarms[i].at;
    o["f"] = localAlarms[i].fired;
  }
  String s;
  serializeJson(doc, s);
  prefs.begin("assistente", false);
  prefs.putString("alarms", s);
  prefs.end();
}

void loadLocalAlarms() {
  prefs.begin("assistente", true);
  String s = prefs.getString("alarms", "[]");
  prefs.end();
  JsonDocument doc;
  if (deserializeJson(doc, s)) return;
  localAlarmCount = 0;
  for (JsonObject o : doc.as<JsonArray>()) {
    if (localAlarmCount >= MAX_LOCAL_ALARMS) break;
    localAlarms[localAlarmCount++] = {o["id"] | -1, o["at"] | 0u, o["f"] | false};
  }
  Serial.printf("[alarmes] %d guardados na memória\n", localAlarmCount);
}

void markAlarmFired(int id) {
  bool changed = false;
  for (int i = 0; i < localAlarmCount; i++) {
    if (localAlarms[i].id == id && !localAlarms[i].fired && (uint32_t)time(nullptr) + 60 >= localAlarms[i].at) {
      localAlarms[i].fired = true;
      changed = true;
    }
  }
  if (changed) saveLocalAlarms();
}

bool clockValid() { return logic::clockValid((uint32_t)time(nullptr)); }

// o relógio sobrevive a reinícios por software (memória RTC), para o despertador funcionar
// mesmo quando o ESP32 reinicia sem internet para ligar o Bluetooth
RTC_NOINIT_ATTR uint32_t savedEpoch;
RTC_NOINIT_ATTR uint32_t savedMagic;

void restartKeepingClock() {
  if (clockValid()) {
    savedEpoch = (uint32_t)time(nullptr) + 2;
    savedMagic = logic::CLOCK_MAGIC;
  }
  ESP.restart();
}

void restoreClock() {
  if (logic::canRestoreClock(savedMagic, savedEpoch, (uint32_t)time(nullptr))) {
    struct timeval tv = {(time_t)savedEpoch, 0};
    settimeofday(&tv, nullptr);
    Serial.println("[relógio] recuperado depois do reinício");
  }
  savedMagic = 0;
}

void startRinging(int id) {
  ringing = true;
  playing = false;
  setSpeakerRate(SAMPLE_RATE);
  ringingId = id;
  ringStarted = millis();
}

// chamado a cada segundo: toca alarmes vencidos se o servidor não tocou
void checkLocalAlarms() {
  static unsigned long last = 0;
  if (millis() - last < 1000) return;
  last = millis();
  if (!clockValid() || ringing) return;
  uint32_t now = time(nullptr);
  for (int i = 0; i < localAlarmCount; i++) {
    LocalAlarm& a = localAlarms[i];
    logic::AlarmAction action = logic::localAlarmAction(now, a.at, a.fired, wsConnected, SERVER_GRACE_S);
    if (action == logic::AlarmAction::Skip || action == logic::AlarmAction::Wait) continue;
    if (action == logic::AlarmAction::Expire) {  // passou há muito tempo (estava desligado): não toca atrasado
      a.fired = true;
      saveLocalAlarms();
      continue;
    }
    Serial.printf("[alarmes] tocando o alarme %d sem o servidor\n", a.id);
    a.fired = true;
    saveLocalAlarms();
    startRinging(a.id);
    break;
  }
}

void handleAlarmList(JsonDocument& doc) {
  // acerta o relógio pelo servidor se o NTP ainda não respondeu
  uint32_t serverNow = doc["now"] | 0u;
  if (!clockValid() && logic::clockValid(serverNow)) {
    struct timeval tv = {(time_t)serverNow, 0};
    settimeofday(&tv, nullptr);
    Serial.println("[relógio] acertado pelo servidor");
  }
  LocalAlarm fresh[MAX_LOCAL_ALARMS];
  int n = 0;
  for (JsonObject o : doc["items"].as<JsonArray>()) {
    if (n >= MAX_LOCAL_ALARMS) break;
    int id = o["id"] | -1;
    uint32_t at = o["at"] | 0u;
    bool fired = false;
    for (int i = 0; i < localAlarmCount; i++)
      if (localAlarms[i].id == id && localAlarms[i].at == at) fired = localAlarms[i].fired;
    fresh[n++] = {id, at, fired};
  }
  memcpy(localAlarms, fresh, sizeof(LocalAlarm) * n);
  localAlarmCount = n;
  saveLocalAlarms();
  Serial.printf("[alarmes] %d recebidos do servidor\n", n);
}

// ======================================================================
//                          ATUALIZAÇÃO (OTA)
// ======================================================================

void runOta(const String& url) {
  Serial.printf("[ota] baixando %s\n", url.c_str());
  playing = false;
  i2s_zero_dma_buffer(SPK_PORT);
  WiFiClientSecure client;
  client.setCACert(caPem.c_str());  // só aceita firmware vindo do servidor certificado pela CA fixada
  httpUpdate.setLedPin(LED_PIN, HIGH);
  httpUpdate.rebootOnUpdate(true);
  t_httpUpdate_return ret = httpUpdate.update(client, url);
  // só chega aqui se falhou (em caso de sucesso o ESP32 reinicia)
  JsonDocument doc;
  doc["type"] = "ota_result";
  doc["ok"] = ret == HTTP_UPDATE_NO_UPDATES;
  doc["error"] = httpUpdate.getLastErrorString();
  String s;
  serializeJson(doc, s);
  ws.sendTXT(s);
  Serial.printf("[ota] falhou: %s\n", httpUpdate.getLastErrorString().c_str());
}

// ======================================================================
//                              WEBSOCKET
// ======================================================================

bool connectWebSocket();

void sendJson(const JsonDocument& doc) {
  String s;
  serializeJson(doc, s);
  ws.sendTXT(s);
}

void sendType(const char* type) {
  JsonDocument doc;
  doc["type"] = type;
  sendJson(doc);
}

void stopRinging(bool notifyServer) {
  if (!ringing) return;
  ringing = false;
  i2s_zero_dma_buffer(SPK_PORT);
  if (notifyServer) {
    JsonDocument doc;
    doc["type"] = "alarm_stopped";
    doc["id"] = ringingId;
    sendJson(doc);
  }
}

void handleText(uint8_t* payload, size_t length) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, length)) return;
  String type = doc["type"] | "";

  if (type == "config") {
    mode = doc["mode"] | "button";
    volume = doc["volume"] | 70;
    micGain = doc["mic_gain"] | 16;
    ledEnabled = doc["led"] | true;
    alarmVolume = doc["alarm_volume"] | 80;
    nightMode = doc["night"] | false;
    Serial.printf("[cfg] modo=%s volume=%d ganho=%d\n", mode.c_str(), volume, micGain);
  } else if (type == "state") {
    String prev = serverState;
    serverState = doc["state"] | "idle";
    if (serverState == "listening" && prev != "listening") {
      beep(880, 70);
      flushMic();  // descarta o áudio do próprio bipe
    }
  } else if (type == "audio_start") {
    setSpeakerRate(doc["rate"] | SAMPLE_RATE);
    playing = true;
  } else if (type == "audio_end") {
    playing = false;
    i2s_zero_dma_buffer(SPK_PORT);
    setSpeakerRate(SAMPLE_RATE);
  } else if (type == "alarm") {
    int id = doc["id"] | -1;
    markAlarmFired(id);
    startRinging(id);
    Serial.printf("[alarme] %s\n", (const char*)(doc["label"] | ""));
  } else if (type == "alarms") {
    handleAlarmList(doc);
  } else if (type == "set_token") {
    String token = doc["token"] | "";
    if (logic::validToken(token.c_str())) {
      prefs.begin("assistente", false);
      prefs.putString("token", token);
      prefs.end();
      deviceToken = token;
      Serial.println("[token] novo DEVICE_TOKEN salvo, reconectando");
      reconnectPending = true;  // reconecta fora do callback do WebSocket
    }
  } else if (type == "ota") {
    String url = doc["url"] | "";
    if (url.startsWith("https://")) runOta(url);
  } else if (type == "alarm_stop") {
    stopRinging(false);
  } else if (type == "beep") {
    String kind = doc["kind"] | "ok";
    if (kind == "error") { beep(330, 150); beep(220, 220); }
    else beep(1047, 90);
  } else if (type == "no_speech") {
    beep(440, 80);
  }
}

void onWsEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      wsConnected = true;
      serverState = "idle";
      Serial.println("[ws] conectado ao servidor");
      beep(660, 60); beep(990, 80);
      break;
    case WStype_DISCONNECTED:
      if (wsConnected) Serial.println("[ws] desconectado");
      wsConnected = false;
      playing = false;
      serverState = "idle";
      break;
    case WStype_TEXT:
      handleText(payload, length);
      break;
    case WStype_BIN:
      if (playing && !ringing) playPcm(payload, length);
      break;
    default:
      break;
  }
}

// Primeiro contato sem CA (configurado sem o painel): baixa o certificado PÚBLICO da CA pela porta
// comum e passa a confiar só nele (o token não é enviado aqui). Quem configura pelo painel
// recebe a CA pelo Bluetooth e nem passa por isso.
bool fetchCaFirstContact() {
  HTTPClient http;
  String url = String("http://") + serverHost + ":" + serverPort + "/device-ca.pem";
  if (!http.begin(url)) return false;
  int code = http.GET();
  String body = code == 200 ? http.getString() : "";
  http.end();
  if (!logic::looksLikePemCert(body.c_str())) {
    Serial.printf("[tls] não consegui baixar a CA (%d)\n", code);
    return false;
  }
  caPem = body;
  prefs.begin("assistente", false);
  prefs.putString("ca", caPem);
  prefs.end();
  Serial.println("[tls] CA do servidor salva (primeiro contato)");
  return true;
}

bool connectWebSocket() {
  if (caPem.isEmpty() && !fetchCaFirstContact()) {
    reconnectPending = true;  // tenta de novo no loop
    return false;
  }
  String path = String("/ws/device?token=") + deviceToken + "&id=" + deviceId + "&fw=" + FW_VERSION;
  // wss:// com a CA fixada: o ESP32 confere o certificado e o IP do servidor antes de mandar qualquer coisa
  ws.beginSslWithCA(serverHost.c_str(), tlsPort, path.c_str(), caPem.c_str());
  ws.onEvent(onWsEvent);
  ws.setReconnectInterval(3000);
  ws.enableHeartbeat(15000, 4000, 2);
  return true;
}

// ======================================================================
//                     WI-FI + PORTAL DE CONFIGURAÇÃO
// ======================================================================

void loadPrefs() {
  prefs.begin("assistente", true);
  serverHost = prefs.getString("host", "");
  serverPort = prefs.getUShort("port", 8000);
  deviceToken = prefs.getString("token", "");
  deviceName = prefs.getString("name", "");
  wifiSsid = prefs.getString("ssid", "");
  wifiPass = prefs.getString("wpass", "");
  tlsPort = prefs.getUShort("tport", DEVICE_TLS_PORT);
  caPem = prefs.getString("ca", "");
  prefs.end();
}

bool connectWifi(uint32_t timeoutMs) {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  if (wifiSsid.isEmpty()) WiFi.begin();  // tenta a rede salva pelo firmware antigo, se houver
  else WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < timeoutMs) {
    delay(200);
    updateLed();
  }
  return WiFi.status() == WL_CONNECTED;
}

// Wi-Fi conectado: acerta o relógio e conecta no servidor
void onWifiConnected() {
  configTime(0, 0, NTP_SERVER, "time.google.com");  // relógio em UTC (os alarmes vêm em UTC)
  Serial.printf("[wifi] conectado em %s: %s  servidor: %s:%u\n", WiFi.SSID().c_str(),
                WiFi.localIP().toString().c_str(), serverHost.c_str(), serverPort);
  if (!serverHost.isEmpty() && !deviceToken.isEmpty() && !wsStarted) wsStarted = connectWebSocket();
}

// ---------------- Bluetooth (BLE) ----------------

class ConfigCallbacks : public NimBLECharacteristicCallbacks {
  void onWrite(NimBLECharacteristic* c) override {
    std::string value = c->getValue();
    blePending = String(value.c_str());
    bleHasPending = true;  // processado no loop (fora da tarefa do Bluetooth)
  }
};

void bleSetStatus(JsonDocument& doc) {
  if (!bleStatus) return;
  String s;
  serializeJson(doc, s);
  bleStatus->setValue((const uint8_t*)s.c_str(), s.length());
  bleStatus->notify();
}

void bleReadyStatus() {
  JsonDocument doc;
  doc["st"] = "ready";
  doc["id"] = deviceId;
  doc["fw"] = FW_VERSION;
  doc["ssid"] = wifiSsid;
  doc["host"] = serverHost;
  doc["tls"] = !caPem.isEmpty();
  bleSetStatus(doc);
}

void startBle() {
  if (bleActive) return;
  WiFi.setSleep(true);  // obrigatório com Wi-Fi e Bluetooth ligados juntos
  String name = String(BLE_NAME_PREFIX) + deviceId.substring(deviceId.length() - 4);
  NimBLEDevice::init(name.c_str());
  NimBLEDevice::setMTU(517);
  NimBLEServer* server = NimBLEDevice::createServer();
  NimBLEService* service = server->createService(BLE_SERVICE_UUID);
  NimBLECharacteristic* config = service->createCharacteristic(BLE_CONFIG_UUID, NIMBLE_PROPERTY::WRITE);
  config->setCallbacks(new ConfigCallbacks());
  bleStatus = service->createCharacteristic(BLE_STATUS_UUID, NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::NOTIFY);
  service->start();
  NimBLEAdvertising* adv = NimBLEDevice::getAdvertising();
  adv->addServiceUUID(BLE_SERVICE_UUID);
  adv->setScanResponse(true);
  adv->start();
  bleActive = true;
  bleReadyStatus();
  Serial.printf("[ble] Bluetooth ligado: procure por %s\n", name.c_str());
  beep(784, 80); beep(988, 80); beep(1175, 120);
}

void stopBle() {
  if (!bleActive) return;
  NimBLEDevice::deinit(true);
  bleStatus = nullptr;
  bleActive = false;
  WiFi.setSleep(false);  // sem Bluetooth: Wi-Fi sem economia de energia (menos atraso no áudio)
  Serial.println("[ble] Bluetooth desligado");
}

void bleScanNetworks() {
  int n = WiFi.scanNetworks();
  JsonDocument out;
  out["st"] = "scan";
  JsonArray nets = out["nets"].to<JsonArray>();
  for (int i = 0; i < n && nets.size() < 12; i++) {
    String ssid = WiFi.SSID(i);
    if (ssid.isEmpty()) continue;
    bool dup = false;
    for (JsonObject o : nets)
      if (o["s"] == ssid) dup = true;
    if (dup) continue;
    JsonObject o = nets.add<JsonObject>();
    o["s"] = ssid;
    o["r"] = WiFi.RSSI(i);
    o["l"] = WiFi.encryptionType(i) != WIFI_AUTH_OPEN;
  }
  WiFi.scanDelete();
  while (measureJson(out) > 500 && nets.size() > 0) nets.remove(nets.size() - 1);  // cabe numa leitura BLE
  bleSetStatus(out);
}

void bleFail(const char* err) {
  JsonDocument result;
  result["st"] = "fail";
  result["err"] = err;
  bleSetStatus(result);
}

// certificado da CA em partes: {"cmd":"ca","i":0,"n":3,"d":"..."}
void bleReceiveCa(JsonDocument& doc) {
  JsonDocument ack;
  bool complete = caChunks.add(doc["i"] | -1, doc["n"] | 0, std::string((const char*)(doc["d"] | "")));
  if (!complete) {
    ack["st"] = "ca_part";
    ack["i"] = doc["i"] | -1;
  } else {
    std::string pem = caChunks.result();
    caChunks.reset();
    if (logic::looksLikePemCert(pem)) {
      pendingCa = String(pem.c_str());
      ack["st"] = "ca_ok";
    } else {
      ack["st"] = "ca_fail";
    }
  }
  bleSetStatus(ack);
}

void bleApplyWifi(JsonDocument& doc) {
  String ssid = doc["ssid"] | "";
  String pass = doc["pass"] | "";
  String host = doc["host"] | "";
  String token = doc["token"] | "";
  long port = doc["port"] | 8000;
  long tport = doc["tls_port"] | DEVICE_TLS_PORT;
  // tudo que chega pelo Bluetooth é conferido antes de ser salvo (regras testadas em test/)
  if (!logic::validSsid(ssid.c_str())) return bleFail("nome da rede inválido");
  if (!logic::validWifiPassword(pass.c_str())) return bleFail("senha do Wi-Fi inválida (8 a 63 caracteres)");
  if (!logic::validHost(host.c_str())) return bleFail("IP do servidor inválido");
  if (!logic::validToken(token.c_str())) return bleFail("DEVICE_TOKEN inválido");
  if (!logic::validPort(port) || !logic::validPort(tport)) return bleFail("porta inválida");

  bool serverChanged = host != serverHost;
  prefs.begin("assistente", false);
  prefs.putString("ssid", ssid);
  prefs.putString("wpass", pass);
  prefs.putString("host", host);
  prefs.putString("token", token);
  prefs.putUShort("port", (uint16_t)port);
  prefs.putUShort("tport", (uint16_t)tport);
  if (!pendingCa.isEmpty()) prefs.putString("ca", pendingCa);  // CA vinda do painel (sem confiar no 1º contato)
  else if (serverChanged) prefs.remove("ca");                    // outro servidor: a CA antiga não vale
  prefs.end();
  pendingCa = "";
  loadPrefs();

  JsonDocument st;
  st["st"] = "connecting";
  bleSetStatus(st);
  WiFi.disconnect();
  delay(200);
  JsonDocument result;
  if (connectWifi(WIFI_TIMEOUT_MS)) {
    result["st"] = "ok";
    result["ip"] = WiFi.localIP().toString();
    bleSetStatus(result);
    if (wsStarted) {
      ws.disconnect();
      wsStarted = false;
    }
    onWifiConnected();
    bleOffAt = millis() + 4000;  // dá tempo da página receber o "ok"
  } else {
    result["st"] = "fail";
    result["err"] = WiFi.status() == WL_NO_SSID_AVAIL ? "rede não encontrada" : "senha errada ou sinal fraco";
    bleSetStatus(result);
  }
}

void handleBle() {
  if (!bleActive) return;
  if (bleHasPending) {
    bleHasPending = false;
    JsonDocument doc;
    if (!deserializeJson(doc, blePending)) {
      String cmd = doc["cmd"] | "";
      if (cmd == "scan") bleScanNetworks();
      else if (cmd == "wifi") bleApplyWifi(doc);
      else if (cmd == "ca") bleReceiveCa(doc);
      else if (cmd == "status") bleReadyStatus();
    }
  }
  if (bleOffAt && millis() > bleOffAt) {
    bleOffAt = 0;
    stopBle();
    return;
  }
  // a rede conhecida voltou enquanto esperava configuração: conecta e desliga o Bluetooth
  static unsigned long lastTry = 0;
  if (bleManualUntil && millis() < bleManualUntil) return;
  if (WiFi.status() == WL_CONNECTED && !bleOffAt && !serverHost.isEmpty()) {
    onWifiConnected();
    bleOffAt = millis() + 1000;
  } else if (WiFi.status() != WL_CONNECTED && !wifiSsid.isEmpty() && millis() - lastTry > 30000) {
    lastTry = millis();
    WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
  }
}

// Wi-Fi caiu: se a rede sumiu por um tempo, reinicia (no boot, sem rede, o Bluetooth liga)
void watchWifi() {
  static unsigned long lostSince = 0, nextCheck = 0;
  if (bleActive) return;
  if (WiFi.status() == WL_CONNECTED) {
    lostSince = 0;
    return;
  }
  if (!lostSince) lostSince = nextCheck = millis();
  unsigned long lost = millis() - lostSince;
  if (lost < WIFI_LOST_MS || millis() < nextCheck) return;
  nextCheck = millis() + 60000;  // procura a rede no máximo uma vez por minuto
  int n = WiFi.scanNetworks();
  bool visible = false;
  for (int i = 0; i < n; i++)
    if (WiFi.SSID(i) == wifiSsid) visible = true;
  WiFi.scanDelete();
  if (logic::shouldRestartForBle(lost, visible, WIFI_LOST_MS)) {
    Serial.println("[wifi] rede sumiu: reiniciando para ligar o Bluetooth");
    delay(500);
    restartKeepingClock();
  }
}

void requestBleMode() {
  Serial.println("[ble] pedido de configuração: reiniciando com Bluetooth");
  prefs.begin("assistente", false);
  prefs.putBool("force_ble", true);
  prefs.end();
  beep(660, 80); beep(880, 120);
  delay(300);
  restartKeepingClock();
}

void factoryReset() {
  Serial.println("[reset] apagando configurações");
  beep(440, 120); beep(330, 120); beep(220, 300);
  prefs.begin("assistente", false);
  prefs.clear();
  prefs.end();
  WiFi.disconnect(true, true);  // apaga também a rede salva pelo sistema
  delay(500);
  ESP.restart();
}

// ======================================================================
//                                BOTÃO
// ======================================================================

void onShortPress() {
  if (ringing) {
    stopRinging(true);
    return;
  }
  if (!wsConnected) {
    beep(330, 150);
    return;
  }
  if (playing) {
    playing = false;
    i2s_zero_dma_buffer(SPK_PORT);
  }
  sendType("button");
}

void handleButton() {
  static bool wasDown = false;
  static unsigned long downAt = 0;
  bool down = digitalRead(BUTTON_PIN) == LOW || digitalRead(BUTTON_EXT_PIN) == LOW;
  unsigned long now = millis();

  if (down && !wasDown) downAt = now;
  if (!down && wasDown) {
    switch (logic::buttonAction(now - downAt, LONG_PRESS_MS, RESET_PRESS_MS)) {
      case logic::ButtonAction::FactoryReset: factoryReset(); break;
      case logic::ButtonAction::Bluetooth: requestBleMode(); break;
      case logic::ButtonAction::Short: onShortPress(); break;
      default: break;
    }
  }
  if (down && now - downAt >= LONG_PRESS_MS) digitalWrite(LED_PIN, (now / (now - downAt >= RESET_PRESS_MS ? 60 : 400)) % 2);
  wasDown = down;
}

// ======================================================================
//                               ALARME
// ======================================================================

void ringStep() {
  // padrão "bi-bi-bi ... pausa", não bloqueia por muito tempo
  unsigned long t = (millis() - ringStarted) % 1200;
  if (t < 600 && (t / 150) % 2 == 0) beep(988, 40, 0.5f, alarmVolume);
  else delay(10);
  if (millis() - ringStarted > 120000) stopRinging(true);  // 2 minutos no máximo
}

// ======================================================================
//                            SETUP / LOOP
// ======================================================================

void setup() {
  Serial.begin(115200);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(BUTTON_EXT_PIN, INPUT_PULLUP);
  pinMode(LED_PIN, OUTPUT);

  WiFi.mode(WIFI_STA);
  uint8_t mac[6];
  WiFi.macAddress(mac);
  char id[20];
  snprintf(id, sizeof(id), "esp32-%02x%02x%02x", mac[3], mac[4], mac[5]);
  deviceId = id;
  Serial.printf("\n[boot] Jorge %s — id %s\n", FW_VERSION, id);

#if LED_RING_PIN >= 0
  ring.begin();
  ring.clear();
  ring.show();
#endif
  setupSpeaker();
  setupMic();
  restoreClock();
  loadPrefs();
  loadLocalAlarms();

  prefs.begin("assistente", false);
  bool forceBle = prefs.getBool("force_ble", false);
  if (forceBle) prefs.remove("force_ble");
  prefs.end();

  bool configured = !serverHost.isEmpty() && !deviceToken.isEmpty();
  if (!forceBle && configured && connectWifi(WIFI_TIMEOUT_MS)) {
    WiFi.setSleep(false);  // menos atraso no áudio
    onWifiConnected();
  } else {
    // primeira vez, sem rede conhecida por perto ou pedido pelo botão: configuração por Bluetooth
    if (forceBle) bleManualUntil = millis() + 300000;
    startBle();
  }
}

void loop() {
  handleBle();
  watchWifi();
  if (wsStarted) ws.loop();
  static unsigned long lastReconnect = 0;
  if (reconnectPending && WiFi.status() == WL_CONNECTED && millis() - lastReconnect > 5000) {
    lastReconnect = millis();
    reconnectPending = false;
    if (wsStarted) ws.disconnect();
    wsStarted = connectWebSocket();
  }
  handleButton();
  updateLed();
  checkLocalAlarms();

  if (ringing) {
    ringStep();
    return;
  }

  bool shouldStream = wsConnected && !playing &&
                      (serverState == "listening" || (mode == "wake" && serverState == "idle"));
  if (shouldStream) streamMic();
  else {
    flushMic();
    delay(2);
  }
}
