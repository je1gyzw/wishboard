#ifndef ST7789_H
#define ST7789_H

#include <stdint.h>

#define ST7789_WIDTH  320U
#define ST7789_HEIGHT 240U

/* RGB565 colors */
#define RGB565(r, g, b) (uint16_t)((((r) & 0xF8U) << 8) | (((g) & 0xFCU) << 3) | ((b) >> 3))
#define COL_BLACK   0x0000U
#define COL_WHITE   0xFFFFU
#define COL_BG      0x1082U
#define COL_CARD    0x18E3U
#define COL_CARD_HI 0x2945U
#define COL_BORDER  0x39E7U
#define COL_MUTED   0x8C71U
#define COL_GREEN   0x07E0U
#define COL_CYAN    0x07FFU
#define COL_YELLOW  0xFFE0U
#define COL_ORANGE  0xFD20U
#define COL_RED     0xF800U
#define COL_BLUE    0x3D7FU

void st7789_init(void);
void st7789_fill_screen(uint16_t color);
void st7789_fill_rect(int x, int y, int w, int h, uint16_t color);
void st7789_draw_rect(int x, int y, int w, int h, uint16_t color);
void st7789_draw_line(int x0, int y0, int x1, int y1, uint16_t color);
void st7789_draw_text(int x, int y, const char *text, uint16_t fg, uint16_t bg, uint8_t scale);
int  st7789_text_width(const char *text, uint8_t scale);

#endif
