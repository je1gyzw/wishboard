#include "i2c.h"
#include "board.h"

#define I2C_TIMEOUT 80000U

#define I2C_CR1_PE    (1UL << 0)
#define I2C_CR1_START (1UL << 8)
#define I2C_CR1_STOP  (1UL << 9)
#define I2C_CR1_ACK   (1UL << 10)
#define I2C_CR1_SWRST (1UL << 15)

#define I2C_SR1_SB    (1UL << 0)
#define I2C_SR1_ADDR  (1UL << 1)
#define I2C_SR1_BTF   (1UL << 2)
#define I2C_SR1_RXNE  (1UL << 6)
#define I2C_SR1_TXE   (1UL << 7)
#define I2C_SR1_BERR  (1UL << 8)
#define I2C_SR1_AF    (1UL << 10)
#define I2C_SR1_OVR   (1UL << 11)

static int wait_sr1(uint32_t mask)
{
    for (volatile uint32_t i = 0; i < I2C_TIMEOUT; i++) {
        if ((I2C1->SR1 & mask) != 0U) {
            return 0;
        }
    }
    return -1;
}

static void i2c_delay(void)
{
    for (volatile uint32_t i = 0; i < 2000U; i++) {
    }
}

static void set_ack(uint8_t enable)
{
    if (enable) {
        I2C1->CR1 |= I2C_CR1_ACK;
    } else {
        I2C1->CR1 &= ~I2C_CR1_ACK;
    }
}

static void clear_addr(void)
{
    (void)I2C1->SR1;
    (void)I2C1->SR2; /* reading SR1 then SR2 clears ADDR */
}

static void i2c_stop(void)
{
    I2C1->CR1 |= I2C_CR1_STOP;
    i2c_delay();
}

static void i2c1_abort(void)
{
    I2C1->SR1 &= ~(I2C_SR1_AF | I2C_SR1_OVR | I2C_SR1_BERR); /* clear error flags */
    I2C1->CR1 |= I2C_CR1_STOP;
    i2c_delay();
    I2C1->CR1 &= ~I2C_CR1_STOP;
}

/* Generate (repeated) START + address byte and wait for ADDR. Leaves ADDR set. */
static int start_addr(uint8_t addr7, uint8_t read)
{
    I2C1->CR1 |= I2C_CR1_START;
    if (wait_sr1(I2C_SR1_SB) != 0) {
        return -1;
    }
    I2C1->DR = (uint8_t)((addr7 << 1) | (read ? 1U : 0U));
    if (wait_sr1(I2C_SR1_ADDR) != 0) {
        return -1;
    }
    return 0;
}

/*
 * Master receive sequence (STM32F1 RM0008):
 * - ACK must be configured before ADDR is cleared, because the first byte
 *   starts shifting in as soon as ADDR is cleared.
 * - ACK=1 for all bytes except the last one; ACK is cleared right after the
 *   second-to-last byte has been read, so the final byte is NACKed.
 */
static int receive_data(uint8_t *data, uint16_t len)
{
    if (len == 1U) {
        set_ack(0U); /* NACK the only byte */
        clear_addr();
        if (wait_sr1(I2C_SR1_RXNE) != 0) {
            return -1;
        }
        i2c_stop();
        data[0] = (uint8_t)I2C1->DR;
        return 0;
    }
    set_ack(1U);
    clear_addr();
    for (uint16_t i = 0; i < len; i++) {
        if (i + 1U == len) {
            set_ack(0U); /* NACK the last byte */
        }
        if (wait_sr1(I2C_SR1_RXNE) != 0) {
            return -1;
        }
        data[i] = (uint8_t)I2C1->DR;
    }
    i2c_stop();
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
    I2C1->CR1 |= I2C_CR1_PE;
    delay_us(20U);
}

int i2c1_probe(uint8_t addr7)
{
    if (start_addr(addr7, 0U) != 0) {
        i2c1_abort();
        return -1;
    }
    set_ack(0U);
    clear_addr();
    i2c_stop();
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
    set_ack(0U);
    clear_addr();
    for (uint16_t i = 0; i < len; i++) {
        if (wait_sr1(I2C_SR1_TXE) != 0) {
            i2c1_abort();
            return -1;
        }
        I2C1->DR = data[i];
    }
    if (wait_sr1(I2C_SR1_BTF) != 0) {
        i2c1_abort();
        return -1;
    }
    i2c_stop();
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
    if (receive_data(data, len) != 0) {
        i2c1_abort();
        return -1;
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
    set_ack(0U);
    clear_addr();
    for (uint16_t i = 0; i < wlen; i++) {
        if (wait_sr1(I2C_SR1_TXE) != 0) {
            i2c1_abort();
            return -1;
        }
        I2C1->DR = wdata[i];
    }
    if (wait_sr1(I2C_SR1_BTF) != 0) {
        i2c1_abort();
        return -1;
    }
    /* repeated START for the read phase; receive_data sets ACK before clearing ADDR */
    if (start_addr(addr7, 1U) != 0) {
        i2c1_abort();
        return -1;
    }
    if (receive_data(rdata, rlen) != 0) {
        i2c1_abort();
        return -1;
    }
    return 0;
}

uint8_t i2c1_bus_recover(void)
{
    I2C1->CR1 |= I2C_CR1_SWRST;
    for (volatile uint32_t i = 0; i < 1000U; i++) {
    }
    I2C1->CR1 &= ~I2C_CR1_SWRST;
    i2c1_init();
    return 0U;
}
