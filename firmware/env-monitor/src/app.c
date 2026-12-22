#include "app.h"
#include "board.h"
#include "i2c.h"
#include "st7789.h"
#include "xpt2046.h"
#include "sensors.h"
#include "ui.h"
#include "usart.h"

env_state_t g_env;

static uint8_t g_sht40_ok = 0;
static uint8_t g_scd41_ok = 0;
static uint8_t g_bme688_ok = 0;
static uint8_t g_zmod_present = 0;
static uint8_t g_bme_measuring = 0;
static uint32_t g_bme_start_ms = 0;

static uint32_t g_last_sht_ms = 0;
static uint32_t g_last_scd_ms = 0;
static uint32_t g_last_bme_ms = 0;
static uint32_t g_last_zmod_ms = 0;
static uint32_t g_last_sample_ms = 0;
static uint32_t g_last_ui_ms = 0;
static uint8_t g_touch_down = 0;

static void push_history(void)
{
    uint32_t idx = g_env.hist_head;
    for (uint8_t m = 0; m < (uint8_t)METRIC_COUNT; m++) {
        float v = env_metric_value(&g_env, (metric_id_t)m);
        if (!env_metric_valid(&g_env, (metric_id_t)m)) {
            v = (g_env.hist_count > 0U) ? g_env.history[m][(idx + HISTORY_LEN - 1U) % HISTORY_LEN] : 0.0f;
        }
        g_env.history[m][idx] = v;
    }
    g_env.hist_head = (idx + 1U) % HISTORY_LEN;
    if (g_env.hist_count < HISTORY_LEN) {
        g_env.hist_count++;
    }
    g_env.sample_seq++;
}

static void update_alarm(void)
{
    uint8_t active = 0;
    if (g_env.valid_co2 && g_env.co2_ppm > 1000.0f) active = 1;
    if (g_env.valid_pm25 && g_env.pm25_ugm3 > 75.0f) active = 1;
    if (g_env.valid_voc && g_env.voc_index > 150.0f) active = 1;
    if (g_env.valid_o3 && g_env.o3_ppb > 70.0f) active = 1;
    if (g_env.valid_th && (g_env.temp_c > 40.0f || g_env.temp_c < 5.0f)) active = 1;
    g_env.alarm_active = active;
}

void app_init(void)
{
    board_init();
    i2c1_init();
    st7789_init();
    xpt2046_init();
    zph01_init(); /* also initializes USART3 at 9600 baud */

    g_sht40_ok = (sht40_init() == 0) ? 1U : 0U;
    g_scd41_ok = (scd41_init() == 0) ? 1U : 0U;
    g_bme688_ok = (bme688_init() == 0) ? 1U : 0U;
    g_zmod_present = (zmod4510_init() == 0) ? 1U : 0U;

    g_env.ok_sht40 = g_sht40_ok;
    g_env.ok_scd41 = g_scd41_ok;
    g_env.ok_bme688 = g_bme688_ok;
    g_env.present_zmod = g_zmod_present;
    g_env.ok_zph01 = 0U;
    g_env.alarm_enabled = 1U;

    ui_init();
    uint32_t now = board_millis();
    g_last_sht_ms = now;
    g_last_scd_ms = now;
    g_last_bme_ms = now;
    g_last_zmod_ms = now;
    g_last_sample_ms = now;
    g_last_ui_ms = now;
}

void app_run(void)
{
    for (;;) {
        uint32_t now = board_millis();
        uint8_t need_ui = 0U;

        /* SHT40: 1 Hz temperature / humidity */
        if (g_sht40_ok && (uint32_t)(now - g_last_sht_ms) >= 1000U) {
            g_last_sht_ms = now;
            float t, h;
            if (sht40_read(&t, &h) == 0) {
                g_env.temp_c = t;
                g_env.hum_pct = h;
                g_env.valid_th = 1U;
                need_ui = 1U;
            }
        }

        /* SCD41: periodic 5 s measurement, poll every 2 s */
        if (g_scd41_ok && (uint32_t)(now - g_last_scd_ms) >= 2000U) {
            g_last_scd_ms = now;
            float co2, t, h;
            int rc = scd41_read(&co2, &t, &h);
            if (rc == 0) {
                g_env.co2_ppm = co2;
                g_env.valid_co2 = 1U;
                if (!g_env.valid_th) {
                    g_env.temp_c = t;
                    g_env.hum_pct = h;
                }
                need_ui = 1U;
            }
        }

        /* BME688: forced-mode cycle every 3 s; read after 250 ms */
        if (g_bme688_ok) {
            if (!g_bme_measuring && (uint32_t)(now - g_last_bme_ms) >= 3000U) {
                if (bme688_start() == 0) {
                    g_bme_measuring = 1U;
                    g_bme_start_ms = now;
                    g_last_bme_ms = now;
                }
            }
            if (g_bme_measuring && (uint32_t)(now - g_bme_start_ms) >= 250U) {
                g_bme_measuring = 0U;
                float t, h, p, gas;
                if (bme688_read(&t, &h, &p, &gas) == 0 && gas > 0.0f) {
                    g_env.gas_ohm = gas;
                    g_env.pressure_pa = p;
                    g_env.voc_index = bme688_voc_index(gas, 0U);
                    g_env.valid_voc = 1U;
                    need_ui = 1U;
                }
            }
        }

        /* ZMOD4510: probe/hook every 5 s (needs Renesas OAQ library) */
        if (g_zmod_present && (uint32_t)(now - g_last_zmod_ms) >= 5000U) {
            g_last_zmod_ms = now;
            float o3, no2;
            if (zmod4510_read(&o3, &no2) == 0) {
                g_env.o3_ppb = o3;
                g_env.valid_o3 = 1U;
                need_ui = 1U;
            }
        }

        /* ZPH01: UART frames (~1 Hz) */
        {
            uint8_t v;
            float pm;
            if (zph01_poll(&v, &pm)) {
                g_env.valid_pm25 = v;
                g_env.pm25_ugm3 = pm;
                g_env.ok_zph01 = 1U;
                need_ui = 1U;
            }
        }

        /* history sample every 2 s */
        if ((uint32_t)(now - g_last_sample_ms) >= 2000U) {
            g_last_sample_ms = now;
            push_history();
            need_ui = 1U;
        }

        update_alarm();
        if (g_env.alarm_enabled && g_env.alarm_active) {
            buzzer_set((uint8_t)(((now % 1000U) < 300U) ? 1U : 0U));
        } else {
            buzzer_set(0U);
        }

        /* touch: active low IRQ, simple press/release debounce */
        if (xpt2046_is_pressed()) {
            if (!g_touch_down) {
                uint16_t tx, ty;
                if (xpt2046_read(&tx, &ty)) {
                    g_touch_down = 1U;
                    ui_handle_touch(tx, ty);
                    need_ui = 1U;
                }
            }
        } else {
            g_touch_down = 0U;
        }

        /* refresh UI periodically or on data/touch change */
        if (need_ui || (uint32_t)(now - g_last_ui_ms) >= 500U) {
            g_last_ui_ms = now;
            ui_render();
        }
        delay_ms(5U);
    }
}

const char *env_metric_name(metric_id_t m)
{
    switch (m) {
        case METRIC_CO2: return "CO2";
        case METRIC_PM25: return "PM2.5";
        case METRIC_VOC: return "VOC IDX";
        case METRIC_O3: return "O3";
        case METRIC_TEMP: return "TEMP";
        case METRIC_HUM: return "HUMID";
        default: return "?";
    }
}

const char *env_metric_unit(metric_id_t m)
{
    switch (m) {
        case METRIC_CO2: return "ppm";
        case METRIC_PM25: return "ug/m3";
        case METRIC_VOC: return "idx";
        case METRIC_O3: return "ppb";
        case METRIC_TEMP: return "C";
        case METRIC_HUM: return "%RH";
        default: return "";
    }
}

float env_metric_value(const env_state_t *s, metric_id_t m)
{
    switch (m) {
        case METRIC_CO2: return s->co2_ppm;
        case METRIC_PM25: return s->pm25_ugm3;
        case METRIC_VOC: return s->voc_index;
        case METRIC_O3: return s->o3_ppb;
        case METRIC_TEMP: return s->temp_c;
        case METRIC_HUM: return s->hum_pct;
        default: return 0.0f;
    }
}

uint8_t env_metric_valid(const env_state_t *s, metric_id_t m)
{
    switch (m) {
        case METRIC_CO2: return s->valid_co2;
        case METRIC_PM25: return s->valid_pm25;
        case METRIC_VOC: return s->valid_voc;
        case METRIC_O3: return s->valid_o3;
        case METRIC_TEMP: return s->valid_th;
        case METRIC_HUM: return s->valid_th;
        default: return 0U;
    }
}

uint8_t env_metric_alarm(const env_state_t *s, metric_id_t m)
{
    switch (m) {
        case METRIC_CO2: return (uint8_t)(s->valid_co2 && s->co2_ppm > 1000.0f);
        case METRIC_PM25: return (uint8_t)(s->valid_pm25 && s->pm25_ugm3 > 75.0f);
        case METRIC_VOC: return (uint8_t)(s->valid_voc && s->voc_index > 150.0f);
        case METRIC_O3: return (uint8_t)(s->valid_o3 && s->o3_ppb > 70.0f);
        case METRIC_TEMP: return (uint8_t)(s->valid_th && (s->temp_c > 40.0f || s->temp_c < 5.0f));
        default: return 0U;
    }
}
