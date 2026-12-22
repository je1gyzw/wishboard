#ifndef USART_H
#define USART_H

#include <stdint.h>

void usart3_init(uint32_t baud);
int usart3_get_byte(uint8_t *out);
uint32_t usart3_rx_overflow_count(void);

#endif
