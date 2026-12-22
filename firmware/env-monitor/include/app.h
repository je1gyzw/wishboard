#ifndef APP_H
#define APP_H

#include <stdint.h>

typedef enum {
    METRIC_CO2 = 0,
    METRIC_PM25,
    METRIC_VOC,
    METRIC_O3,
    METRIC_TEMP,
    METRIC_HUM,
    METRIC_COUNT
} metric_id_t;

#define HISTORY_LEN 240U

typedef struct {
    float co2_ppm;
    float pm25_ugm3;
    float voc_index;
    float o3_ppb;
    float temp_c;
    float hum_pct;
    float pressure_pa;
    float gas_ohm;

    uint8_t valid_co2;
    uint8_t valid_pm25;
    uint8_t valid_voc;
    uint8_t valid_o3;
    uint8_t valid_th;

    uint8_t ok_sht40;
    uint8_t ok_scd41;
    uint8_t ok_bme688;
    uint8_t present_zmod;
    uint8_t ok_zph01;

    uint8_t alarm_enabled;
    uint8_t alarm_active;

    float history[METRIC_COUNT][HISTORY_LEN];
    uint32_t hist_head;
    uint32_t hist_count;
    uint32_t sample_seq;
} env_state_t;

extern env_state_t g_env;

void app_init(void);
void app_run(void);

const char *env_metric_name(metric_id_t m);
const char *env_metric_unit(metric_id_t m);
float env_metric_value(const env_state_t *s, metric_id_t m);
uint8_t env_metric_valid(const env_state_t *s, metric_id_t m);
uint8_t env_metric_alarm(const env_state_t *s, metric_id_t m);

#endif
