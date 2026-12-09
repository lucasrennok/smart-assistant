#pragma once
// Lógica pura do firmware (sem Arduino): é usada pelo main.cpp e testada no PC com
// `pio test -e native`. Os testes ficam em firmware/test e NUNCA são gravados no ESP32.
#include <stdint.h>

#include <cmath>
#include <string>

namespace logic {

// ---------------------------------------------------------------- relógio
constexpr uint32_t MIN_VALID_EPOCH = 1700000000u;  // nov/2023: antes disso o relógio não foi acertado
constexpr uint32_t CLOCK_MAGIC = 0xC10C4B1Eu;

inline bool clockValid(uint32_t epoch) { return epoch > MIN_VALID_EPOCH; }

// pode restaurar a hora salva antes de um reinício por software?
inline bool canRestoreClock(uint32_t magic, uint32_t savedEpoch, uint32_t nowEpoch) {
  return magic == CLOCK_MAGIC && clockValid(savedEpoch) && !clockValid(nowEpoch);
}

// ---------------------------------------------------------------- alarmes locais
enum class AlarmAction { Skip, Wait, Ring, Expire };

// O que fazer com um alarme guardado no ESP32 neste segundo.
//  Skip   = ainda não é hora (ou já tocou)
//  Wait   = é hora, mas o servidor está conectado: dá uns segundos para ele mandar o alarme
//  Ring   = tocar agora sem o servidor
//  Expire = passou há muito tempo (o aparelho estava desligado): não tocar atrasado
inline AlarmAction localAlarmAction(uint32_t now, uint32_t at, bool fired, bool serverConnected,
                                    uint32_t graceS = 20, uint32_t maxLateS = 600) {
  if (fired || !clockValid(now) || now < at) return AlarmAction::Skip;
  if (now > at + maxLateS) return AlarmAction::Expire;
  if (serverConnected && now < at + graceS) return AlarmAction::Wait;
  return AlarmAction::Ring;
}

// ---------------------------------------------------------------- áudio
inline int16_t clamp16(int32_t v) {
  if (v > 32767) return 32767;
  if (v < -32768) return -32768;
  return (int16_t)v;
}

// volume 0..100 com curva quadrática (soa mais natural)
inline int16_t applyVolume(int32_t sample, int volume) {
  if (volume <= 0) return 0;
  if (volume > 100) volume = 100;
  float v = volume / 100.0f;
  return clamp16((int32_t)(sample * v * v));
}

// amostra de 32 bits do INMP441 (24 bits úteis) → 16 bits, sem nível DC, com ganho (16 ≈ 8x)
inline int16_t micSample(int32_t raw, float& dcOffset, int gain) {
  float s = (float)(raw >> 14);
  dcOffset = dcOffset * 0.995f + s * 0.005f;
  return clamp16((int32_t)((s - dcOffset) * gain / 2.0f));
}

// ---------------------------------------------------------------- botão
enum class ButtonAction { None, Short, Bluetooth, FactoryReset };

inline ButtonAction buttonAction(unsigned long heldMs, unsigned long longMs = 3000, unsigned long resetMs = 10000) {
  if (heldMs >= resetMs) return ButtonAction::FactoryReset;
  if (heldMs >= longMs) return ButtonAction::Bluetooth;
  if (heldMs > 40) return ButtonAction::Short;  // menos que isso é ruído do contato
  return ButtonAction::None;
}

// ---------------------------------------------------------------- Wi-Fi
// Sem Wi-Fi há lostMs: reinicia para ligar o Bluetooth se a rede sumiu, ou se não volta há muito tempo.
inline bool shouldRestartForBle(unsigned long lostMs, bool ssidVisible, unsigned long limitMs = 180000) {
  if (lostMs < limitMs) return false;
  return !ssidVisible || lostMs > limitMs * 3;
}

// ---------------------------------------------------------------- validação do que chega pelo Bluetooth
// (dados de fora: nada é aceito sem conferir)
inline bool validToken(const std::string& t) {
  if (t.size() < 8 || t.size() > 64) return false;
  for (char c : t)
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_')) return false;
  return true;
}

inline bool validHost(const std::string& h) {
  if (h.empty() || h.size() > 63) return false;
  for (char c : h)
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '-')) return false;
  return h.front() != '.' && h.front() != '-';
}

inline bool validPort(long p) { return p >= 1 && p <= 65535; }

inline bool validSsid(const std::string& s) { return !s.empty() && s.size() <= 32; }

inline bool validWifiPassword(const std::string& p) { return p.empty() || (p.size() >= 8 && p.size() <= 63); }

inline bool looksLikePemCert(const std::string& pem) {
  const std::string begin = "-----BEGIN CERTIFICATE-----";
  const std::string end = "-----END CERTIFICATE-----";
  return pem.size() < 4000 && pem.find(begin) == 0 && pem.find(end) != std::string::npos &&
         pem.find("PRIVATE") == std::string::npos;
}

// ---------------------------------------------------------------- confirmação física (BLE)
// Uma configuração recebida pelo Bluetooth só é aplicada depois que alguém aperta o botão do
// Jorge: quem está só perto (sem acesso ao aparelho) não consegue trocar o Wi-Fi nem o servidor.
enum class ConfirmState { Pending, Confirmed, Expired };

// uint32_t como o millis() do ESP32 (32 bits), para o teste no PC valer igual ao aparelho
inline ConfirmState confirmState(uint32_t nowMs, uint32_t deadlineMs, bool pressed) {
  if (pressed) return ConfirmState::Confirmed;
  if ((int32_t)(nowMs - deadlineMs) >= 0) return ConfirmState::Expired;  // seguro quando millis() dá a volta
  return ConfirmState::Pending;
}

// ---------------------------------------------------------------- saúde do aparelho
// esp_reset_reason_t → texto (os números são os do ESP-IDF 4.4)
inline const char* resetReasonText(int reason) {
  switch (reason) {
    case 1: return "ligado na energia";
    case 2: return "pino de reset";
    case 3: return "reinício pelo software";
    case 4: return "travamento (panic)";
    case 5: case 6: case 7: return "travamento (watchdog)";
    case 8: return "saiu do sono profundo";
    case 9: return "queda de energia (brownout)";
    case 10: return "SDIO";
    default: return "desconhecido";
  }
}

inline bool unexpectedReset(int reason) { return reason == 4 || reason == 5 || reason == 6 || reason == 7 || reason == 9; }

// ---------------------------------------------------------------- certificado em partes (BLE)
// O certificado da CA não cabe numa escrita BLE: chega em partes {"i":0,"n":3,"d":"..."}.
class ChunkAssembler {
 public:
  static constexpr int MAX_PARTS = 16;

  // devolve true quando todas as partes chegaram
  bool add(int index, int total, const std::string& data) {
    if (total <= 0 || total > MAX_PARTS || index < 0 || index >= total) return false;
    if (total != total_) reset(total);
    if (!received_[index]) {
      parts_[index] = data;
      received_[index] = true;
      count_++;
    }
    return count_ == total_;
  }

  std::string result() const {
    std::string out;
    for (int i = 0; i < total_; i++) out += parts_[i];
    return out;
  }

  void reset(int total = 0) {
    total_ = total;
    count_ = 0;
    for (int i = 0; i < MAX_PARTS; i++) {
      parts_[i].clear();
      received_[i] = false;
    }
  }

 private:
  std::string parts_[MAX_PARTS];
  bool received_[MAX_PARTS] = {};
  int total_ = 0;
  int count_ = 0;
};

}  // namespace logic
