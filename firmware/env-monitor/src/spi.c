#include "spi.h"
#include "board.h"

static uint8_t transfer(SPI_TypeDef *spi, uint8_t value)
{
    while ((spi->SR & (1UL << 1)) == 0U) { /* TXE */
    }
    spi->DR = value;
    while ((spi->SR & (1UL << 0)) == 0U) { /* RXNE */
    }
    return (uint8_t)spi->DR;
}

void spi1_init(void)
{
    gpio_set_mode(GPIOA, LCD_SCK_PIN, GPIO_MODE_AF_PP_50M);
    gpio_set_mode(GPIOA, LCD_MISO_PIN, GPIO_MODE_INPUT_PULL);
    GPIOA->BSRR = (1UL << LCD_MISO_PIN);
    gpio_set_mode(GPIOA, LCD_MOSI_PIN, GPIO_MODE_AF_PP_50M);
    RCC->APB2ENR |= RCC_APB2ENR_SPI1EN;
    SPI1->CR1 = 0U;
    SPI1->CR1 = (1UL << 2) | (1UL << 9) | (1UL << 8) | (1UL << 6) | (1UL << 3); /* MSTR SSM SSI SPE BR=/4 (16 MHz) */
    SPI1->CR2 = 0U;
}

uint8_t spi1_transfer(uint8_t value)
{
    return transfer(SPI1, value);
}

void spi2_init(void)
{
    gpio_set_mode(GPIOB, TOUCH_SCK_PIN, GPIO_MODE_AF_PP_50M);
    gpio_set_mode(GPIOB, TOUCH_MISO_PIN, GPIO_MODE_INPUT_PULL);
    GPIOB->BSRR = (1UL << TOUCH_MISO_PIN);
    gpio_set_mode(GPIOB, TOUCH_MOSI_PIN, GPIO_MODE_AF_PP_50M);
    RCC->APB1ENR |= RCC_APB1ENR_SPI2EN;
    SPI2->CR1 = 0U;
    SPI2->CR1 = (1UL << 2) | (1UL << 9) | (1UL << 8) | (1UL << 6) | (3UL << 3); /* MSTR SSM SSI SPE BR=/16 (2 MHz) */
    SPI2->CR2 = 0U;
}

uint8_t spi2_transfer(uint8_t value)
{
    return transfer(SPI2, value);
}
