#include "i2c.h"
#include "board.h"

#define I2C_TIMEOUT 80000U

static int wait_sr1(uint32_t mask)
{
    for (volatile uint32_t i = 0; i < I2C_TIMEOUT; i++) {
        if ((I2C1->SR1 & mask) != 0U) {
            return 0;
        }
    }
    return -1;
}

static void i2c1_abort(void)
{
    I2C1->SR1 &= ~((1UL << 10) | (1UL << 11) | (1UL << 8)); /* AF, OVR, BERR */
    I2C1->CR1 |= (1UL << 9); /* STOP */
    for (volatile uint32_t i = 0; i < 2000U; i++) {
    }
    I2C1->CR1 &= ~(1UL << 9);
}

static int start_addr(uint8_t addr7, uint8_t read)
{
    I2C1->CR1 |= (1UL << 8); /* START */
    if (wait_sr1(1UL << 0) != 0) { /* SB */
        return -1;
    }
    I2C1->DR = (uint8_t)((addr7 << 1) | (read ? 1U : 0U));
    if (wait_sr1(1UL << 1) != 0) { /* ADDR */
        return -1;
    }
    (void)I2C1->SR1;
    (void)I2C1->SR2; /* clear ADDR */
    return 0;
}

void i2c1_init(void)
{
    gpio_set_mode(I2C_PORT, I2C_SCL_PIN, GPIO_MODE_AF_OD_50M);
    gpio_set_mode(I2C_PORT, I2C_SDA_PIN, GPIO_MODE_AF_OD_50M);
    RCC->APB1ENR |= RCC_APB1ENR_I2C1EN;
    I2C1->CR1 = 0U;
    I2C1->CR2 = 32U;         /* APB1 = 32 MHz */
    I2C1->CCR = 160U;        /* 100 kHz standard mode */
    I2C1->TRISE = 33U;       /* 32 MHz * 1 us + 1 */
    I2C1->CR1 |= (1UL << 0); /* PE */
    delay_us(20U);
}

int i2c1_probe(uint8_t addr7)
{
    if (start_addr(addr7, 0U) != 0) {
        i2c1_abort();
        return -1;
    }
    I2C1->CR1 |= (1UL << 9); /* STOP */
    for (volatile uint32_t i = 0; i < 2000U; i++) {
    }
    return 0;
}

int i2c1_write(uint8_t addr7, const uint8_t *data, uint16_t len)
{
    if (len == 0U || data == 0) {
        return -1;
    }
    if (start_addr(addr7, 0U) != 0) {
        i2c1_abort();
        return -1;
    }
    for (uint16_t i = 0; i < len; i++) {
        if (wait_sr1(1UL << 7) != 0) { /* TXE */
            i2c1_abort();
            return -1;
        }
        I2C1->DR = data[i];
    }
    if (wait_sr1(1UL << 2) != 0) { /* BTF */
        i2c1_abort();
        return -1;
    }
    I2C1->CR1 |= (1UL << 9); /* STOP */
    for (volatile uint32_t i = 0; i < 2000U; i++) {
    }
    return 0;
}

int i2c1_read(uint8_t addr7, uint8_t *data, uint16_t len)
{
    if (len == 0U || data == 0) {
        return -1;
    }
    if (start_addr(addr7, 1U) != 0) {
        i2c1_abort();
        return -1;
    }
    for (uint16_t i = 0; i < len; i++) {
        if (i + 1U < len) {
            I2C1->CR1 |= (1UL << 10); /* ACK */
        } else {
            I2C1->CR1 &= ~(1UL << 10); /* NACK on last */
        }
        if (wait_sr1(1UL << 6) != 0) { /* RXNE */
            i2c1_abort();
            return -1;
        }
        data[i] = (uint8_t)I2C1->DR;
    }
    I2C1->CR1 |= (1UL << 9); /* STOP */
    for (volatile uint32_t i = 0; i < 2000U; i++) {
    }
    return 0;
}

int i2c1_write_read(uint8_t addr7, const uint8_t *wdata, uint16_t wlen, uint8_t *rdata, uint16_t rlen)
{
    if (wlen == 0U || wdata == 0 || rlen == 0U || rdata == 0) {
        return -1;
    }
    if (start_addr(addr7, 0U) != 0) {
        i2c1_abort();
        return -1;
    }
    for (uint16_t i = 0; i < wlen; i++) {
        if (wait_sr1(1UL << 7) != 0) {
            i2c1_abort();
            return -1;
        }
        I2C1->DR = wdata[i];
    }
    if (wait_sr1(1UL << 2) != 0) {
        i2c1_abort();
        return -1;
    }
    /* repeated START */
    I2C1->CR1 |= (1UL << 8);
    if (wait_sr1(1UL << 0) != 0) {
        i2c1_abort();
        return -1;
    }
    I2C1->DR = (uint8_t)((addr7 << 1) | 1U);
    if (wait_sr1(1UL << 1) != 0) {
        i2c1_abort();
        return -1;
    }
    (void)I2C1->SR1;
    (void)I2C1->SR2;
    for (uint16_t i = 0; i < rlen; i++) {
        if (i + 1U < rlen) {
            I2C1->CR1 |= (1UL << 10);
        } else {
            I2C1->CR1 &= ~(1UL << 10);
        }
        if (wait_sr1(1UL << 6) != 0) {
            i2c1_abort();
            return -1;
        }
        rdata[i] = (uint8_t)I2C1->DR;
    }
    I2C1->CR1 |= (1UL << 9);
    for (volatile uint32_t i = 0; i < 2000U; i++) {
    }
    return 0;
}

uint8_t i2c1_bus_recover(void)
{
    I2C1->CR1 |= (1UL << 15); /* SWRST */
    for (volatile uint32_t i = 0; i < 1000U; i++) {
    }
    I2C1->CR1 &= ~(1UL << 15);
    i2c1_init();
    return 0U;
}
