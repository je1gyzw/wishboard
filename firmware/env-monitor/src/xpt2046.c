#include "xpt2046.h"
#include "board.h"
#include "spi.h"
#include "st7789.h"

static void touch_cs(uint8_t value)
{
    gpio_write(TOUCH_CS_PORT, TOUCH_CS_PIN, value ? 1U : 0U);
}

static uint16_t xpt_cmd(uint8_t cmd)
{
    touch_cs(0U);
    (void)spi2_transfer(cmd);
    uint8_t hi = spi2_transfer(0x00U);
    uint8_t lo = spi2_transfer(0x00U);
    touch_cs(1U);
    return (uint16_t)((((uint16_t)hi << 8) | lo) >> 3) & 0x0FFFU;
}

void xpt2046_init(void)
{
    gpio_set_mode(TOUCH_CS_PORT, TOUCH_CS_PIN, GPIO_MODE_OUTPUT_PP_50M);
    touch_cs(1U);
    gpio_set_mode(TOUCH_IRQ_PORT, TOUCH_IRQ_PIN, GPIO_MODE_INPUT_PULL);
    GPIOB->BSRR = (1UL << TOUCH_IRQ_PIN);
    spi2_init();
}

int xpt2046_is_pressed(void)
{
    return gpio_read(TOUCH_IRQ_PORT, TOUCH_IRQ_PIN) == 0U;
}

static int map_axis(uint16_t raw, int size, int invert)
{
    int lo = TOUCH_RAW_MIN;
    int hi = TOUCH_RAW_MAX;
    int v = (int)raw;
    if (v < lo) v = lo;
    if (v > hi) v = hi;
    int out = ((v - lo) * (size - 1)) / (hi - lo);
    if (invert) out = (size - 1) - out;
    return out;
}

int xpt2046_read(uint16_t *x, uint16_t *y)
{
    if (!xpt2046_is_pressed()) {
        return 0;
    }
    /* XPT2046: 0xD0 -> X channel, 0x90 -> Y channel; take two samples and average */
    uint16_t xr = 0U, yr = 0U;
    for (int i = 0; i < 2; i++) {
        xr = (uint16_t)(xr + xpt_cmd(0xD0U));
        yr = (uint16_t)(yr + xpt_cmd(0x90U));
    }
    xr = (uint16_t)(xr / 2U);
    yr = (uint16_t)(yr / 2U);
    if (xr < 80U || xr > 4050U || yr < 80U || yr > 4050U) {
        return 0; /* noise / no real touch */
    }
#if TOUCH_SWAP_XY
    int sx = map_axis(yr, (int)ST7789_WIDTH, TOUCH_INVERT_X);
    int sy = map_axis(xr, (int)ST7789_HEIGHT, TOUCH_INVERT_Y);
#else
    int sx = map_axis(xr, (int)ST7789_WIDTH, TOUCH_INVERT_X);
    int sy = map_axis(yr, (int)ST7789_HEIGHT, TOUCH_INVERT_Y);
#endif
    *x = (uint16_t)sx;
    *y = (uint16_t)sy;
    return 1;
}
