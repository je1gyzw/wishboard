#ifndef SPI_H
#define SPI_H

#include <stdint.h>

void spi1_init(void);
uint8_t spi1_transfer(uint8_t value);
void spi2_init(void);
uint8_t spi2_transfer(uint8_t value);

#endif
