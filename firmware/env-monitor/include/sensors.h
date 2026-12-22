#ifndef SENSORS_H
#define SENSORS_H

#include <stdint.h>

/* SHT40 (I2C 0x44) */
int sht40_init(void);
int sht40_read(float *temp_c, float *hum_pct);

/* SCD41 (I2C 0x62) */
int scd41_init(void);
int scd41_read(float *co2_ppm, float *temp_c, float *hum_pct);

/* BME688 (I2C 0x76, Bosch BME68x Sensor API) */
int bme688_init(void);
int bme688_start(void);
int bme688_read(float *temp_c, float *hum_pct, float *press_pa, float *gas_ohm);
float bme688_voc_index(float gas_ohm, uint8_t reset_baseline);

/* ZMOD4510 (I2C 0x33, Renesas OAQ algorithm hook) */
int zmod4510_init(void);
int zmod4510_present(void);
void zmod4510_set_algorithm(int (*fn)(float *o3_ppb, float *no2_ppb));
int zmod4510_read(float *o3_ppb, float *no2_ppb);

/* ZPH01 (USART3 9600 8N1, 9-byte frames) */
void zph01_init(void);
int zph01_poll(uint8_t *valid, float *pm25_ugm3);
uint32_t zph01_frame_count(void);
uint32_t zph01_error_count(void);

#endif
