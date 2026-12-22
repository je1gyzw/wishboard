#include "sensors.h"
#include "sens_common.h"
#include "i2c.h"
#include "board.h"

#define SHT40_ADDR 0x44U

int sht40_init(void)
{
    return i2c1_probe(SHT40_ADDR);
}

int sht40_read(float *temp_c, float *hum_pct)
{
    uint8_t cmd = 0xFDU; /* measure high precision */
    if (i2c1_write(SHT40_ADDR, &cmd, 1U) != 0) {
        return -1;
    }
    delay_ms(12U);
    uint8_t d[6];
    if (i2c1_read(SHT40_ADDR, d, 6U) != 0) {
        return -1;
    }
    if (sens_crc8(d, 2U) != d[2] || sens_crc8(d + 3, 2U) != d[5]) {
        return -2;
    }
    uint16_t raw_t = (uint16_t)(((uint16_t)d[0] << 8) | d[1]);
    uint16_t raw_h = (uint16_t)(((uint16_t)d[3] << 8) | d[4]);
    float t = -45.0f + 175.0f * ((float)raw_t / 65535.0f);
    float h = -6.0f + 125.0f * ((float)raw_h / 65535.0f);
    if (h < 0.0f) h = 0.0f;
    if (h > 100.0f) h = 100.0f;
    *temp_c = t;
    *hum_pct = h;
    return 0;
}
