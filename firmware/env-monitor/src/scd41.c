#include "sensors.h"
#include "sens_common.h"
#include "i2c.h"
#include "board.h"

#define SCD41_ADDR 0x62U

static int scd41_cmd(uint16_t cmd)
{
    uint8_t b[2];
    b[0] = (uint8_t)(cmd >> 8);
    b[1] = (uint8_t)(cmd & 0xFFU);
    return i2c1_write(SCD41_ADDR, b, 2U);
}

int scd41_init(void)
{
    if (i2c1_probe(SCD41_ADDR) != 0) {
        return -1;
    }
    (void)scd41_cmd(0x3F86U); /* stop periodic measurement */
    delay_ms(500U);
    (void)scd41_cmd(0x36F6U); /* wake up */
    delay_ms(30U);
    if (scd41_cmd(0x21B1U) != 0) { /* start periodic measurement (5 s) */
        return -2;
    }
    return 0;
}

int scd41_read(float *co2_ppm, float *temp_c, float *hum_pct)
{
    if (scd41_cmd(0xEC05U) != 0) { /* read measurement */
        return -1;
    }
    delay_ms(2U);
    uint8_t d[9];
    if (i2c1_read(SCD41_ADDR, d, 9U) != 0) {
        return -1;
    }
    if (sens_crc8(d, 2U) != d[2] || sens_crc8(d + 3, 2U) != d[5] || sens_crc8(d + 6, 2U) != d[8]) {
        return -2;
    }
    uint16_t raw_co2 = (uint16_t)(((uint16_t)d[0] << 8) | d[1]);
    if (raw_co2 == 0U) {
        return -3; /* not ready yet */
    }
    uint16_t raw_t = (uint16_t)(((uint16_t)d[3] << 8) | d[4]);
    uint16_t raw_h = (uint16_t)(((uint16_t)d[6] << 8) | d[7]);
    *co2_ppm = (float)raw_co2;
    *temp_c = -45.0f + 175.0f * ((float)raw_t / 65535.0f);
    *hum_pct = 100.0f * ((float)raw_h / 65535.0f);
    return 0;
}
