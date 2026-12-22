#include "sensors.h"
#include "usart.h"
#include "board.h"

static uint8_t g_buf[9];
static uint8_t g_len = 0;
static uint32_t g_frames = 0;
static uint32_t g_errors = 0;
static uint8_t g_pm_valid = 0;
static float g_pm25 = 0.0f;

void zph01_init(void)
{
    usart3_init(9600U);
    g_len = 0;
    g_pm_valid = 0;
}

static void handle_frame(const uint8_t *f)
{
    uint8_t sum = 0U;
    for (uint8_t i = 1U; i <= 7U; i++) {
        sum = (uint8_t)(sum + f[i]);
    }
    uint8_t check = (uint8_t)(~sum + 1U);
    if (check != f[8]) {
        g_errors++;
        return;
    }
    if (f[2] > 99U || f[3] > 99U) {
        g_errors++;
        return;
    }
    /* low pulse rate = f[2] + f[3]/100 [%], empirical k = 1000 -> ug/m3 */
    float duty_percent = (float)f[2] + (float)f[3] / 100.0f;
    float pm = duty_percent * 10.0f;
    if (pm < 0.0f) pm = 0.0f;
    if (pm > 2000.0f) pm = 2000.0f;
    g_pm25 = pm;
    g_pm_valid = 1U;
    g_frames++;
}

int zph01_poll(uint8_t *valid, float *pm25_ugm3)
{
    uint8_t b;
    int new_frame = 0;
    while (usart3_get_byte(&b)) {
        if (g_len == 0U) {
            if (b == 0xFFU) {
                g_buf[g_len++] = b;
            }
        } else if (g_len == 1U) {
            if (b == 0x18U) {
                g_buf[g_len++] = b;
            } else if (b == 0xFFU) {
                g_buf[0] = 0xFFU;
                g_len = 1U;
            } else {
                g_len = 0U;
            }
        } else {
            g_buf[g_len++] = b;
            if (g_len >= 9U) {
                handle_frame(g_buf);
                g_len = 0U;
                new_frame = 1;
            }
        }
    }
    *valid = g_pm_valid;
    *pm25_ugm3 = g_pm25;
    return new_frame;
}

uint32_t zph01_frame_count(void)
{
    return g_frames;
}

uint32_t zph01_error_count(void)
{
    return g_errors;
}
