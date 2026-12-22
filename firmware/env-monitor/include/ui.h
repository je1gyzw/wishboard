#ifndef UI_H
#define UI_H

#include <stdint.h>
#include "app.h"

typedef enum { UI_PAGE_LIVE = 0, UI_PAGE_HISTORY = 1 } ui_page_t;

void ui_init(void);
void ui_handle_touch(uint16_t x, uint16_t y);
void ui_render(void);

#endif
