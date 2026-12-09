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
#include <WiFi.h>
#include <driver/i2s.h>
#include <time.h>

#include "state.h"

// ======================================================================
//                                BOTÃO
// ======================================================================

void onShortPress() {
  if (bleActive && !confirmWifi.isEmpty()) {  // confirma a configuração recebida pelo Bluetooth
    confirmPressed = true;
    beep(1319, 120);
    return;
  }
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
  static unsigned long lastHealth = 0;
  if (wsConnected && millis() - lastHealth > 30000) {
    lastHealth = millis();
    sendHealth();
  }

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
