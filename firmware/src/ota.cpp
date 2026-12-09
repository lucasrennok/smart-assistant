// Atualização de firmware pelo Wi-Fi (https com a CA fixada)
#include <HTTPUpdate.h>
#include <WiFiClientSecure.h>
#include <driver/i2s.h>

#include "state.h"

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
  noteError(("atualização falhou: " + httpUpdate.getLastErrorString()).c_str());
}
