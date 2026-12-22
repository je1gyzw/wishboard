#ifndef XPT2046_H
#define XPT2046_H

#include <stdint.h>

/* HS280S010B resistive touch: XPT2046-compatible controller on SPI2 */
/* Raw-to-screen calibration defaults; adjust after measuring on real panel. */
#ifndef TOUCH_RAW_MIN
#define TOUCH_RAW_MIN 200
#endif
#ifndef TOUCH_RAW_MAX
#define TOUCH_RAW_MAX 3900
#endif
#ifndef TOUCH_SWAP_XY
#define TOUCH_SWAP_XY 1
#endif
#ifndef TOUCH_INVERT_X
#define TOUCH_INVERT_X 0
#endif
#ifndef TOUCH_INVERT_Y
#define TOUCH_INVERT_Y 0
#endif

void xpt2046_init(void);
int xpt2046_is_pressed(void);
int xpt2046_read(uint16_t *x, uint16_t *y);

#endif
