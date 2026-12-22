#include "sensors.h"
#include "i2c.h"
#include "board.h"
#include "bme68x.h"
#include <math.h>

#define BME688_ADDR 0x76U

static struct bme68x_dev g_bme;
static uint8_t g_bme_addr = BME688_ADDR;
static float g_voc_baseline = 0.0f;

static int8_t bme_read(uint8_t reg_addr, uint8_t *reg_data, uint32_t length, void *intf_ptr)
{
    (void)intf_ptr;
    return (int8_t)i2c1_write_read(g_bme_addr, &reg_addr, 1U, reg_data, (uint16_t)length);
}

static int8_t bme_write(uint8_t reg_addr, const uint8_t *reg_data, uint32_t length, void *intf_ptr)
{
    (void)intf_ptr;
    uint8_t buf[66];
    if (length > 64U) {
        return -1;
    }
    buf[0] = reg_addr;
    for (uint32_t i = 0; i < length; i++) {
        buf[i + 1U] = reg_data[i];
    }
    return (int8_t)i2c1_write(g_bme_addr, buf, (uint16_t)(length + 1U));
}

static void bme_delay_us(uint32_t period, void *intf_ptr)
{
    (void)intf_ptr;
    delay_us(period);
}

int bme688_init(void)
{
    g_bme.intf_ptr = &g_bme_addr;
    g_bme.intf = BME68X_I2C_INTF;
    g_bme.read = bme_read;
    g_bme.write = bme_write;
    g_bme.delay_us = bme_delay_us;
    g_bme.amb_temp = 25;

    if (bme68x_init(&g_bme) != BME68X_OK) {
        return -1;
    }
    struct bme68x_conf conf;
    conf.os_hum = BME68X_OS_2X;
    conf.os_temp = BME68X_OS_2X;
    conf.os_pres = BME68X_OS_2X;
    conf.filter = BME68X_FILTER_SIZE_3;
    conf.odr = BME68X_ODR_NONE;
    if (bme68x_set_conf(&conf, &g_bme) != BME68X_OK) {
        return -2;
    }
    struct bme68x_heatr_conf heatr;
    heatr.enable = BME68X_ENABLE;
    heatr.heatr_temp = 300U;
    heatr.heatr_dur = 100U;
    heatr.heatr_temp_prof = 0;
    heatr.heatr_dur_prof = 0;
    heatr.profile_len = 0;
    heatr.shared_heatr_dur = 0;
    if (bme68x_set_heatr_conf(BME68X_FORCED_MODE, &heatr, &g_bme) != BME68X_OK) {
        return -3;
    }
    g_voc_baseline = 0.0f;
    return 0;
}

int bme688_start(void)
{
    return (bme68x_set_op_mode(BME68X_FORCED_MODE, &g_bme) == BME68X_OK) ? 0 : -1;
}

int bme688_read(float *temp_c, float *hum_pct, float *press_pa, float *gas_ohm)
{
    struct bme68x_data data[5];
    uint8_t n_data = 0;
    if (bme68x_get_data(BME68X_FORCED_MODE, data, &n_data, &g_bme) != BME68X_OK || n_data == 0U) {
        return -1;
    }
    *temp_c = (float)data[0].temperature / 100.0f;
    *press_pa = (float)data[0].pressure;
    *hum_pct = (float)data[0].humidity / 1000.0f;
    *gas_ohm = (float)data[0].gas_resistance;
    return 0;
}

float bme688_voc_index(float gas_ohm, uint8_t reset_baseline)
{
    if (gas_ohm <= 0.0f) {
        return 0.0f;
    }
    if (reset_baseline || g_voc_baseline <= 0.0f) {
        g_voc_baseline = gas_ohm;
    }
    float ratio = g_voc_baseline / gas_ohm;
    if (ratio < 0.05f) ratio = 0.05f;
    if (ratio > 20.0f) ratio = 20.0f;
    float idx = 100.0f + 50.0f * log10f(ratio);
    if (idx < 0.0f) idx = 0.0f;
    if (idx > 500.0f) idx = 500.0f;
    /* slow baseline drift when air is near baseline */
    if (idx > 85.0f && idx < 115.0f) {
        g_voc_baseline = g_voc_baseline * 0.998f + gas_ohm * 0.002f;
    }
    return idx;
}
