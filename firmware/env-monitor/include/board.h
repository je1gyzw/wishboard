#ifndef BOARD_H
#define BOARD_H

#include "stm32f103.h"
#include <stdint.h>

/* ---- Pin map (matches env-monitor rev V1.0 schematic) ---- */
/* LCD ST7789V: SPI1 + control */
#define LCD_CS_PORT    GPIOA
#define LCD_CS_PIN     4U
#define LCD_SCK_PIN    5U
#define LCD_MISO_PIN   6U
#define LCD_MOSI_PIN   7U
#define LCD_DC_PORT    GPIOB
#define LCD_DC_PIN     0U
#define LCD_RST_PORT   GPIOB
#define LCD_RST_PIN    1U

/* Touch XPT2046: SPI2 + IRQ */
#define TOUCH_CS_PORT  GPIOB
#define TOUCH_CS_PIN   12U
#define TOUCH_SCK_PIN  13U
#define TOUCH_MISO_PIN 14U
#define TOUCH_MOSI_PIN 15U
#define TOUCH_IRQ_PORT GPIOB
#define TOUCH_IRQ_PIN  9U

/* Buzzer (S8550 PNP: PA8 low = ON) */
#define BUZZER_PORT    GPIOA
#define BUZZER_PIN     8U

/* I2C1 sensors: PB6 SCL, PB7 SDA */
#define I2C_PORT       GPIOB
#define I2C_SCL_PIN    6U
#define I2C_SDA_PIN    7U

/* ZPH01 PM2.5 UART: USART3 PB10 TX, PB11 RX */
#define PM_UART_TX_PIN 10U
#define PM_UART_RX_PIN 11U

/* ZMOD4510 interrupt / optional wake (PB8) */
#define ZMOD_INT_PORT  GPIOB
#define ZMOD_INT_PIN   8U

#define BOARD_HSE_HZ   8000000UL
#define BOARD_SYSCLK_HZ 64000000UL

/* GPIO mode/CNF nibble values for CRL/CRH */
#define GPIO_MODE_INPUT_ANALOG      0x0U
#define GPIO_MODE_INPUT_FLOATING    0x4U
#define GPIO_MODE_INPUT_PULL        0x8U
#define GPIO_MODE_OUTPUT_PP_50M     0x3U
#define GPIO_MODE_OUTPUT_OD_50M     0x7U
#define GPIO_MODE_AF_PP_50M         0xBU
#define GPIO_MODE_AF_OD_50M         0xFU

void board_init(void);
uint32_t board_millis(void);
void delay_ms(uint32_t ms);
void delay_us(uint32_t us);

void gpio_enable_clock(GPIO_TypeDef *port);
void gpio_set_mode(GPIO_TypeDef *port, uint32_t pin, uint32_t mode);
void gpio_write(GPIO_TypeDef *port, uint32_t pin, uint32_t value);
uint32_t gpio_read(GPIO_TypeDef *port, uint32_t pin);

void buzzer_init(void);
void buzzer_set(uint8_t on);

#endif
