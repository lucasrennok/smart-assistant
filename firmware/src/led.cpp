// LED de status e anel de LEDs
#include <WiFi.h>
#include <math.h>

#include "state.h"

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
  if (!confirmWifi.isEmpty()) {
    ring.fill((t / 150) % 2 ? ring.Color(255, 255, 255) : 0);  // branco piscando: aperte o botão
  } else if (bleActive && WiFi.status() != WL_CONNECTED) {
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
  if (!confirmWifi.isEmpty()) on = (t / 80) % 2;  // pisca rápido: aperte o botão para confirmar
  else if (bleActive && WiFi.status() != WL_CONNECTED) on = (t / 150) % 10 == 0 || (t / 150) % 10 == 2;  // pisca-pisca: Bluetooth
  else if (WiFi.status() != WL_CONNECTED || !wsConnected) on = (t / 120) % 8 == 0;  // piscadinha: sem conexão
  else if (ringing) on = (t / 150) % 2;
  else if (!ledEnabled) on = false;
  else if (serverState == "listening") on = true;
  else if (serverState == "thinking") on = (t / 100) % 2;
  else if (serverState == "speaking") on = (t / 400) % 2;
  else if (serverState == "music" || serverState == "paused") on = (t / 1000) % 2;
  digitalWrite(LED_PIN, on ? HIGH : LOW);
}
