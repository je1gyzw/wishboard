#include "sensors.h"
#include "i2c.h"

/*
 * ZMOD4510 (7-bit I2C address 0x33) is an outdoor-air-quality MOx sensor.
 * Renesas' OAQ O3/NO2 conversion algorithms are distributed as proprietary
 * firmware libraries, so this port only probes the sensor on I2C and exposes
 * an integration hook for the official algorithm library.
 *
 * To enable real O3 readings:
 *   1. Add the Renesas ZMOD4xxx driver + OAQ algorithm library for Cortex-M3.
 *   2. Warm up / configure the sensor and feed temperature/humidity from SHT40.
 *   3. Call zmod4510_set_algorithm(conversion_callback) during app init.
 */
static uint8_t g_present = 0U;
static int (*g_algo)(float *o3_ppb, float *no2_ppb) = 0;

int zmod4510_init(void)
{
    g_present = (i2c1_probe(0x33U) == 0) ? 1U : 0U;
    return g_present ? 0 : -1;
}

int zmod4510_present(void)
{
    return g_present ? 1 : 0;
}

void zmod4510_set_algorithm(int (*fn)(float *o3_ppb, float *no2_ppb))
{
    g_algo = fn;
}

int zmod4510_read(float *o3_ppb, float *no2_ppb)
{
    if (!g_present || g_algo == 0) {
        return -1;
    }
    return g_algo(o3_ppb, no2_ppb);
}
