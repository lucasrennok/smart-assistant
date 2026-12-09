// Alarmes locais (tocam sem o servidor) e relógio que sobrevive a reinícios
#include <sys/time.h>
#include <time.h>

#include "state.h"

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
//                               ALARME
// ======================================================================

void ringStep() {
  // padrão "bi-bi-bi ... pausa", não bloqueia por muito tempo
  unsigned long t = (millis() - ringStarted) % 1200;
  if (t < 600 && (t / 150) % 2 == 0) beep(988, 40, 0.5f, alarmVolume);
  else delay(10);
  if (millis() - ringStarted > 120000) stopRinging(true);  // 2 minutos no máximo
}
