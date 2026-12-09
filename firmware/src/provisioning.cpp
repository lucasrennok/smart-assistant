// Wi-Fi e configuração pelo Bluetooth (BLE)
#include <WiFi.h>
#include <time.h>

#include "state.h"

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

// uma conexão por vez: enquanto alguém está configurando, o Jorge some da busca
class ServerCallbacks : public NimBLEServerCallbacks {
  void onConnect(NimBLEServer* server) override {
    NimBLEDevice::getAdvertising()->stop();
  }
  void onDisconnect(NimBLEServer* server) override {
    if (bleActive) NimBLEDevice::getAdvertising()->start();
  }
};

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
  server->setCallbacks(new ServerCallbacks());
  server->advertiseOnDisconnect(false);  // quem decide é o ServerCallbacks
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

// confere o comando "wifi" vindo do Bluetooth; devolve o erro ou nullptr (regras testadas em test/)
const char* bleValidateWifi(JsonDocument& doc) {
  String ssid = doc["ssid"] | "";
  String pass = doc["pass"] | "";
  String host = doc["host"] | "";
  String token = doc["token"] | "";
  long port = doc["port"] | 8000;
  long tport = doc["tls_port"] | DEVICE_TLS_PORT;
  if (!logic::validSsid(ssid.c_str())) return "nome da rede inválido";
  if (!logic::validWifiPassword(pass.c_str())) return "senha do Wi-Fi inválida (8 a 63 caracteres)";
  if (!logic::validHost(host.c_str())) return "IP do servidor inválido";
  if (!logic::validToken(token.c_str())) return "DEVICE_TOKEN inválido";
  if (!logic::validPort(port) || !logic::validPort(tport)) return "porta inválida";
  return nullptr;
}

// chegou um "wifi" válido: congela o pedido (com o certificado) e espera alguém apertar o botão
void bleRequestConfirmation(JsonDocument& doc) {
  const char* err = bleValidateWifi(doc);
  if (err) return bleFail(err);
  confirmWifi = blePending;
  confirmCa = pendingCa;
  pendingCa = "";
  confirmPressed = false;
  confirmDeadline = millis() + BLE_CONFIRM_MS;
  JsonDocument st;
  st["st"] = "confirm";
  st["s"] = BLE_CONFIRM_MS / 1000;
  bleSetStatus(st);
  Serial.println("[ble] configuração recebida: aperte o botão do Jorge para confirmar");
  beep(1047, 80); beep(1047, 80);
}

void bleApplyWifi(JsonDocument& doc) {
  String ssid = doc["ssid"] | "";
  String pass = doc["pass"] | "";
  String host = doc["host"] | "";
  String token = doc["token"] | "";
  long port = doc["port"] | 8000;
  long tport = doc["tls_port"] | DEVICE_TLS_PORT;

  bool serverChanged = host != serverHost;
  prefs.begin("assistente", false);
  prefs.putString("ssid", ssid);
  prefs.putString("wpass", pass);
  prefs.putString("host", host);
  prefs.putString("token", token);
  prefs.putUShort("port", (uint16_t)port);
  prefs.putUShort("tport", (uint16_t)tport);
  if (!confirmCa.isEmpty()) prefs.putString("ca", confirmCa);  // CA vinda do painel (sem confiar no 1º contato)
  else if (serverChanged) prefs.remove("ca");                    // outro servidor: a CA antiga não vale
  prefs.end();
  confirmCa = "";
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
      if (!confirmWifi.isEmpty() && cmd != "status") {
        bleFail("esperando confirmação no botão");  // nada muda o pedido congelado
      } else if (cmd == "scan") {
        bleScanNetworks();
      } else if (cmd == "wifi") {
        bleRequestConfirmation(doc);
      } else if (cmd == "ca") {
        bleReceiveCa(doc);
      } else if (cmd == "status") {
        bleReadyStatus();
      }
    }
  }
  if (!confirmWifi.isEmpty()) {
    switch (logic::confirmState(millis(), confirmDeadline, confirmPressed)) {
      case logic::ConfirmState::Confirmed: {
        JsonDocument doc;
        deserializeJson(doc, confirmWifi);
        confirmWifi = "";
        Serial.println("[ble] confirmado pelo botão");
        bleApplyWifi(doc);
        break;
      }
      case logic::ConfirmState::Expired:
        confirmWifi = "";
        confirmCa = "";
        bleFail("ninguém apertou o botão do Jorge a tempo");
        break;
      default:
        break;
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
