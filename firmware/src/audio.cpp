// Áudio: microfone e alto-falante I2S, bipes
#include <driver/i2s.h>
#include <math.h>

#include "state.h"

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
void beep(int freq, int ms, float level, int volOverride) {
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
