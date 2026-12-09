// Conexão criptografada com o servidor (wss) e mensagens recebidas
#include <HTTPClient.h>
#include <WiFi.h>
#include <driver/i2s.h>

#include "state.h"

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
      sendHealth();  // o painel já mostra o motivo do último reinício
      break;
    case WStype_DISCONNECTED:
      if (wsConnected) {
        Serial.println("[ws] desconectado");
        disconnects++;
      } else {
        // a tentativa nem chegou a conectar: servidor desligado ou certificado diferente do fixado
        tlsFailures++;
        if (tlsFailures == 1 || tlsFailures % 20 == 0)
          noteError("não consegui conectar ao servidor (desligado ou certificado diferente)");
      }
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
    case WStype_ERROR:
      noteError("erro na conexão segura com o servidor");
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
    noteError("não consegui baixar o certificado do servidor");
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
