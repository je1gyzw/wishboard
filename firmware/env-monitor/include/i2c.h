#ifndef I2C_H
#define I2C_H

#include <stdint.h>

void i2c1_init(void);
int i2c1_probe(uint8_t addr7);
int i2c1_write(uint8_t addr7, const uint8_t *data, uint16_t len);
int i2c1_read(uint8_t addr7, uint8_t *data, uint16_t len);
int i2c1_write_read(uint8_t addr7, const uint8_t *wdata, uint16_t wlen, uint8_t *rdata, uint16_t rlen);
uint8_t i2c1_bus_recover(void);

#endif
