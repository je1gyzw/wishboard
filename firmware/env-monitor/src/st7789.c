#include "st7789.h"
#include "board.h"
#include "spi.h"
#include "font5x7.h"

static void cs_low(void) { gpio_write(LCD_CS_PORT, LCD_CS_PIN, 0U); }
static void cs_high(void) { gpio_write(LCD_CS_PORT, LCD_CS_PIN, 1U); }
static void dc_cmd(void) { gpio_write(LCD_DC_PORT, LCD_DC_PIN, 0U); }
static void dc_data(void) { gpio_write(LCD_DC_PORT, LCD_DC_PIN, 1U); }

static void write_cmd(uint8_t cmd)
{
    cs_low();
    dc_cmd();
    (void)spi1_transfer(cmd);
    cs_high();
}

static void set_window(int x0, int y0, int x1, int y1)
{
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 >= (int)ST7789_WIDTH) x1 = (int)ST7789_WIDTH - 1;
    if (y1 >= (int)ST7789_HEIGHT) y1 = (int)ST7789_HEIGHT - 1;
    cs_low();
    dc_cmd();
    (void)spi1_transfer(0x2A);
    dc_data();
    (void)spi1_transfer((uint8_t)(x0 >> 8));
    (void)spi1_transfer((uint8_t)x0);
    (void)spi1_transfer((uint8_t)(x1 >> 8));
    (void)spi1_transfer((uint8_t)x1);
    dc_cmd();
    (void)spi1_transfer(0x2B);
    dc_data();
    (void)spi1_transfer((uint8_t)(y0 >> 8));
    (void)spi1_transfer((uint8_t)y0);
    (void)spi1_transfer((uint8_t)(y1 >> 8));
    (void)spi1_transfer((uint8_t)y1);
    dc_cmd();
    (void)spi1_transfer(0x2C);
    dc_data();
}

static void push_color(uint16_t color)
{
    (void)spi1_transfer((uint8_t)(color >> 8));
    (void)spi1_transfer((uint8_t)color);
}

void st7789_fill_rect(int x, int y, int w, int h, uint16_t color)
{
    if (w <= 0 || h <= 0 || x >= (int)ST7789_WIDTH || y >= (int)ST7789_HEIGHT) {
        return;
    }
    if (x + w > (int)ST7789_WIDTH) w = (int)ST7789_WIDTH - x;
    if (y + h > (int)ST7789_HEIGHT) h = (int)ST7789_HEIGHT - y;
    set_window(x, y, x + w - 1, y + h - 1);
    uint32_t count = (uint32_t)w * (uint32_t)h;
    for (uint32_t i = 0; i < count; i++) {
        push_color(color);
    }
    cs_high();
}

void st7789_fill_screen(uint16_t color)
{
    st7789_fill_rect(0, 0, (int)ST7789_WIDTH, (int)ST7789_HEIGHT, color);
}

void st7789_draw_rect(int x, int y, int w, int h, uint16_t color)
{
    if (w <= 0 || h <= 0) return;
    st7789_fill_rect(x, y, w, 1, color);
    st7789_fill_rect(x, y + h - 1, w, 1, color);
    st7789_fill_rect(x, y, 1, h, color);
    st7789_fill_rect(x + w - 1, y, 1, h, color);
}

void st7789_draw_line(int x0, int y0, int x1, int y1, uint16_t color)
{
    int dx = (x1 >= x0) ? (x1 - x0) : (x0 - x1);
    int dy = (y1 >= y0) ? (y1 - y0) : (y0 - y1);
    int sx = (x0 < x1) ? 1 : -1;
    int sy = (y0 < y1) ? 1 : -1;
    int err = dx - dy;
    for (;;) {
        if (x0 >= 0 && x0 < (int)ST7789_WIDTH && y0 >= 0 && y0 < (int)ST7789_HEIGHT) {
            st7789_fill_rect(x0, y0, 1, 1, color);
        }
        if (x0 == x1 && y0 == y1) break;
        int e2 = 2 * err;
        if (e2 > -dy) { err -= dy; x0 += sx; }
        if (e2 < dx) { err += dx; y0 += sy; }
    }
}

int st7789_text_width(const char *text, uint8_t scale)
{
    int n = 0;
    if (!text) return 0;
    while (text[n] != '\0') n++;
    return n * 6 * (int)scale;
}

void st7789_draw_text(int x, int y, const char *text, uint16_t fg, uint16_t bg, uint8_t scale)
{
    if (!text || scale == 0U) return;
    int len = 0;
    while (text[len] != '\0') len++;
    if (len == 0) return;
    int gw = 5 * (int)scale;
    int gh = 7 * (int)scale;
    int step = gw + (int)scale;
    if (x < 0 || x >= (int)ST7789_WIDTH || y < 0 || y >= (int)ST7789_HEIGHT) return;
    int max_chars = ((int)ST7789_WIDTH - x) / step;
    if (len > max_chars) len = max_chars;
    if (len <= 0) return;
    int tw = len * step;
    int x_end = x + tw;
    int y_end = y + gh;
    if (y_end > (int)ST7789_HEIGHT) y_end = (int)ST7789_HEIGHT;
    set_window(x, y, x_end - 1, y_end - 1);
    for (int row = 0; row < gh; row++) {
        int gy = row / (int)scale;
        for (int i = 0; i < len; i++) {
            unsigned char c = (unsigned char)text[i];
            if (c < 0x20U || c > 0x7FU) c = '?';
            const uint8_t *glyph = font5x7[c - 0x20U];
            for (int col = 0; col < 5; col++) {
                uint8_t bits = glyph[col];
                int on = (bits >> gy) & 1;
                uint16_t color = on ? fg : bg;
                for (int sx = 0; sx < (int)scale; sx++) {
                    push_color(color);
                }
            }
            for (int sp = 0; sp < (int)scale; sp++) {
                push_color(bg);
            }
        }
    }
    cs_high();
}

static void write_cmd_data(uint8_t cmd, const uint8_t *data, uint8_t len)
{
    cs_low();
    dc_cmd();
    (void)spi1_transfer(cmd);
    dc_data();
    for (uint8_t i = 0; i < len; i++) {
        (void)spi1_transfer(data[i]);
    }
    cs_high();
}

void st7789_init(void)
{
    gpio_set_mode(LCD_CS_PORT, LCD_CS_PIN, GPIO_MODE_OUTPUT_PP_50M);
    gpio_set_mode(LCD_DC_PORT, LCD_DC_PIN, GPIO_MODE_OUTPUT_PP_50M);
    gpio_set_mode(LCD_RST_PORT, LCD_RST_PIN, GPIO_MODE_OUTPUT_PP_50M);
    spi1_init();
    cs_high();
    gpio_write(LCD_RST_PORT, LCD_RST_PIN, 1U);
    delay_ms(20);
    gpio_write(LCD_RST_PORT, LCD_RST_PIN, 0U);
    delay_ms(20);
    gpio_write(LCD_RST_PORT, LCD_RST_PIN, 1U);
    delay_ms(120);

    write_cmd(0x01); /* SWRESET */
    delay_ms(150);
    write_cmd(0x11); /* SLPOUT */
    delay_ms(120);

    {
        cs_low(); dc_cmd(); (void)spi1_transfer(0x36); dc_data(); (void)spi1_transfer(0x60); cs_high();
    }
    {
        uint8_t colmod = 0x55;
        write_cmd_data(0x3A, &colmod, 1);
    }
    {
        const uint8_t b2[] = {0x0C, 0x0C, 0x00, 0x33, 0x33};
        write_cmd_data(0xB2, b2, 5);
    }
    { uint8_t d = 0x35; write_cmd_data(0xB7, &d, 1); }
    { uint8_t d = 0x19; write_cmd_data(0xBB, &d, 1); }
    { uint8_t d = 0x2C; write_cmd_data(0xC0, &d, 1); }
    { uint8_t d = 0x01; write_cmd_data(0xC2, &d, 1); }
    { uint8_t d = 0x12; write_cmd_data(0xC3, &d, 1); }
    { uint8_t d = 0x20; write_cmd_data(0xC4, &d, 1); }
    { uint8_t d = 0x0F; write_cmd_data(0xC6, &d, 1); }
    {
        const uint8_t d0[] = {0xA4, 0xA1};
        write_cmd_data(0xD0, d0, 2);
    }
    {
        const uint8_t gamma_p[] = {0xD0,0x04,0x0D,0x11,0x13,0x2B,0x3F,0x54,0x4C,0x18,0x0D,0x0B,0x1F,0x23};
        write_cmd_data(0xE0, gamma_p, 14);
    }
    {
        const uint8_t gamma_n[] = {0xD0,0x04,0x0C,0x11,0x13,0x2C,0x3F,0x44,0x51,0x2F,0x1F,0x1F,0x20,0x23};
        write_cmd_data(0xE1, gamma_n, 14);
    }
    write_cmd(0x21); /* INVON */
    write_cmd(0x29); /* DISPON */
    delay_ms(50);
}
