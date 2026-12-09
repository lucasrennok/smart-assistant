// Saúde do aparelho: memória, sinal, tempo ligado, motivo do último reinício e erros recentes.
// Vai para o servidor a cada 30 s e aparece no painel (Aparelhos).
#include <WiFi.h>
#include <esp_system.h>
#include <time.h>

#include "state.h"

void noteError(const char* text) {
  lastError = text;
  Serial.printf("[erro] %s\n", text);
}

void sendHealth() {
  if (!wsConnected) return;
  JsonDocument doc;
  doc["type"] = "health";
  doc["fw"] = FW_VERSION;
  doc["heap"] = ESP.getFreeHeap();
  doc["min_heap"] = ESP.getMinFreeHeap();     // menor memória livre desde que ligou
  doc["max_block"] = ESP.getMaxAllocHeap();   // maior pedaço contínuo (fragmentação)
  doc["rssi"] = WiFi.RSSI();
  doc["ssid"] = WiFi.SSID();
  doc["uptime"] = millis() / 1000;
  int reason = (int)esp_reset_reason();
  doc["reset"] = logic::resetReasonText(reason);
  doc["reset_bad"] = logic::unexpectedReset(reason);
  doc["tls_fail"] = tlsFailures;
  doc["disconnects"] = disconnects;
  doc["alarms"] = localAlarmCount;
  doc["clock_ok"] = logic::clockValid((uint32_t)time(nullptr));
  doc["last_error"] = lastError;
  sendJson(doc);
}
