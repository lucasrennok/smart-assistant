// Testes da lógica do firmware. Rodam no PC: `pio test -e native` (nunca vão para o ESP32).
#include <unity.h>

#include "logic.h"

using namespace logic;

void setUp() {}
void tearDown() {}

// ---------------------------------------------------------------- relógio

void test_clock_valid() {
  TEST_ASSERT_FALSE(clockValid(0));
  TEST_ASSERT_FALSE(clockValid(1000));
  TEST_ASSERT_TRUE(clockValid(1796713101u));
}

void test_restore_clock_only_with_magic_and_invalid_clock() {
  TEST_ASSERT_TRUE(canRestoreClock(CLOCK_MAGIC, 1796713101u, 5));
  TEST_ASSERT_FALSE(canRestoreClock(0xDEADBEEF, 1796713101u, 5));      // lixo na memória RTC (ligou da tomada)
  TEST_ASSERT_FALSE(canRestoreClock(CLOCK_MAGIC, 12345u, 5));          // hora salva inválida
  TEST_ASSERT_FALSE(canRestoreClock(CLOCK_MAGIC, 1796713101u, 1796713200u));  // NTP já acertou
}

// ---------------------------------------------------------------- alarmes locais

void test_alarm_not_yet() {
  TEST_ASSERT_TRUE(localAlarmAction(1796713000u, 1796713100u, false, false) == AlarmAction::Skip);
}

void test_alarm_already_fired() {
  TEST_ASSERT_TRUE(localAlarmAction(1796713200u, 1796713100u, true, false) == AlarmAction::Skip);
}

void test_alarm_rings_without_server() {
  TEST_ASSERT_TRUE(localAlarmAction(1796713100u, 1796713100u, false, false) == AlarmAction::Ring);
}

void test_alarm_waits_for_server_then_rings() {
  TEST_ASSERT_TRUE(localAlarmAction(1796713105u, 1796713100u, false, true) == AlarmAction::Wait);
  TEST_ASSERT_TRUE(localAlarmAction(1796713120u, 1796713100u, false, true) == AlarmAction::Ring);
}

void test_alarm_expires_when_too_late() {
  TEST_ASSERT_TRUE(localAlarmAction(1796713100u + 601, 1796713100u, false, false) == AlarmAction::Expire);
}

void test_alarm_never_rings_with_invalid_clock() {
  TEST_ASSERT_TRUE(localAlarmAction(100u, 50u, false, false) == AlarmAction::Skip);
}

// ---------------------------------------------------------------- áudio

void test_volume_limits() {
  TEST_ASSERT_EQUAL_INT16(0, applyVolume(30000, 0));
  TEST_ASSERT_EQUAL_INT16(30000, applyVolume(30000, 100));
  TEST_ASSERT_EQUAL_INT16(30000, applyVolume(30000, 150));  // acima de 100 vira 100
  TEST_ASSERT_EQUAL_INT16(7500, applyVolume(30000, 50));    // curva quadrática: 0,5² = 0,25
}

void test_volume_never_overflows() {
  TEST_ASSERT_EQUAL_INT16(32767, applyVolume(100000, 100));
  TEST_ASSERT_EQUAL_INT16(-32768, applyVolume(-100000, 100));
}

void test_mic_removes_dc_and_clamps() {
  float dc = 0;
  int16_t last = 0;
  for (int i = 0; i < 5000; i++) last = micSample(1000 << 14, dc, 16);  // sinal constante = só DC
  TEST_ASSERT_INT16_WITHIN(5, 0, last);
  dc = 0;
  TEST_ASSERT_EQUAL_INT16(32767, micSample(0x7FFFFF00, dc, 64));
}

// ---------------------------------------------------------------- botão

void test_button_actions() {
  TEST_ASSERT_TRUE(buttonAction(10) == ButtonAction::None);
  TEST_ASSERT_TRUE(buttonAction(200) == ButtonAction::Short);
  TEST_ASSERT_TRUE(buttonAction(3000) == ButtonAction::Bluetooth);
  TEST_ASSERT_TRUE(buttonAction(9999) == ButtonAction::Bluetooth);
  TEST_ASSERT_TRUE(buttonAction(10000) == ButtonAction::FactoryReset);
}

// ---------------------------------------------------------------- Wi-Fi

void test_wifi_restart_rules() {
  TEST_ASSERT_FALSE(shouldRestartForBle(60000, false));     // pouco tempo sem rede
  TEST_ASSERT_TRUE(shouldRestartForBle(180000, false));     // 3 min e a rede sumiu
  TEST_ASSERT_FALSE(shouldRestartForBle(200000, true));     // rede está lá: espera mais
  TEST_ASSERT_TRUE(shouldRestartForBle(600000, true));      // 10 min sem conseguir: reinicia mesmo assim
}

// ---------------------------------------------------------------- segurança: validação do Bluetooth

void test_token_validation() {
  TEST_ASSERT_TRUE(validToken("LzDGf2ZBwvQhNS2V"));
  TEST_ASSERT_FALSE(validToken("curto"));
  TEST_ASSERT_FALSE(validToken("abc&id=outro123"));          // tentativa de injetar na URL
  TEST_ASSERT_FALSE(validToken("abcdefgh/../../x"));
  TEST_ASSERT_FALSE(validToken(std::string(65, 'a')));
}

void test_host_validation() {
  TEST_ASSERT_TRUE(validHost("192.168.0.10"));
  TEST_ASSERT_TRUE(validHost("meu-pc.local"));
  TEST_ASSERT_FALSE(validHost(""));
  TEST_ASSERT_FALSE(validHost("192.168.0.10/ws?x=1"));
  TEST_ASSERT_FALSE(validHost("host com espaco"));
  TEST_ASSERT_FALSE(validHost(".comeca-com-ponto"));
}

void test_port_and_wifi_validation() {
  TEST_ASSERT_TRUE(validPort(8444));
  TEST_ASSERT_FALSE(validPort(0));
  TEST_ASSERT_FALSE(validPort(70000));
  TEST_ASSERT_TRUE(validSsid("CasaDoLucas"));
  TEST_ASSERT_FALSE(validSsid(""));
  TEST_ASSERT_FALSE(validSsid(std::string(33, 'x')));
  TEST_ASSERT_TRUE(validWifiPassword(""));          // rede aberta
  TEST_ASSERT_FALSE(validWifiPassword("1234567"));  // WPA2 exige 8+
  TEST_ASSERT_TRUE(validWifiPassword("12345678"));
}

void test_pem_validation() {
  std::string ok = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n";
  TEST_ASSERT_TRUE(looksLikePemCert(ok));
  TEST_ASSERT_FALSE(looksLikePemCert("lixo"));
  TEST_ASSERT_FALSE(looksLikePemCert("-----BEGIN PRIVATE KEY-----\n-----END CERTIFICATE-----"));
  TEST_ASSERT_FALSE(looksLikePemCert(ok + "-----BEGIN PRIVATE KEY-----"));
  TEST_ASSERT_FALSE(looksLikePemCert("-----BEGIN CERTIFICATE-----" + std::string(5000, 'A') + "-----END CERTIFICATE-----"));
}

// ---------------------------------------------------------------- certificado em partes

void test_chunks_in_order_and_out_of_order() {
  ChunkAssembler a;
  TEST_ASSERT_FALSE(a.add(0, 3, "AA"));
  TEST_ASSERT_FALSE(a.add(2, 3, "CC"));
  TEST_ASSERT_TRUE(a.add(1, 3, "BB"));
  TEST_ASSERT_EQUAL_STRING("AABBCC", a.result().c_str());
}

void test_chunks_reject_bad_indexes_and_duplicates() {
  ChunkAssembler a;
  TEST_ASSERT_FALSE(a.add(5, 3, "x"));
  TEST_ASSERT_FALSE(a.add(-1, 3, "x"));
  TEST_ASSERT_FALSE(a.add(0, 99, "x"));  // partes demais
  TEST_ASSERT_FALSE(a.add(0, 2, "A"));
  TEST_ASSERT_FALSE(a.add(0, 2, "Z"));   // duplicada não substitui nem conta
  TEST_ASSERT_TRUE(a.add(1, 2, "B"));
  TEST_ASSERT_EQUAL_STRING("AB", a.result().c_str());
}

void test_chunks_restart_when_total_changes() {
  ChunkAssembler a;
  a.add(0, 3, "old");
  TEST_ASSERT_FALSE(a.add(0, 2, "N"));
  TEST_ASSERT_TRUE(a.add(1, 2, "EW"));
  TEST_ASSERT_EQUAL_STRING("NEW", a.result().c_str());
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_clock_valid);
  RUN_TEST(test_restore_clock_only_with_magic_and_invalid_clock);
  RUN_TEST(test_alarm_not_yet);
  RUN_TEST(test_alarm_already_fired);
  RUN_TEST(test_alarm_rings_without_server);
  RUN_TEST(test_alarm_waits_for_server_then_rings);
  RUN_TEST(test_alarm_expires_when_too_late);
  RUN_TEST(test_alarm_never_rings_with_invalid_clock);
  RUN_TEST(test_volume_limits);
  RUN_TEST(test_volume_never_overflows);
  RUN_TEST(test_mic_removes_dc_and_clamps);
  RUN_TEST(test_button_actions);
  RUN_TEST(test_wifi_restart_rules);
  RUN_TEST(test_token_validation);
  RUN_TEST(test_host_validation);
  RUN_TEST(test_port_and_wifi_validation);
  RUN_TEST(test_pem_validation);
  RUN_TEST(test_chunks_in_order_and_out_of_order);
  RUN_TEST(test_chunks_reject_bad_indexes_and_duplicates);
  RUN_TEST(test_chunks_restart_when_total_changes);
  return UNITY_END();
}
