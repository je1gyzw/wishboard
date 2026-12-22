#include "ui.h"
#include "app.h"
#include "st7789.h"
#include "board.h"

#define HEADER_H 28
#define FOOTER_Y 204

static ui_page_t s_page = UI_PAGE_LIVE;
static metric_id_t s_metric = METRIC_CO2;
static int16_t s_chart_y[297];

static const char *const s_labels[METRIC_COUNT] = {"CO2", "PM2.5", "VOC", "O3", "TEMP", "HUMID"};

static void fmt_value(char *out, float v, uint8_t decimals, uint8_t valid)
{
    if (!valid) {
        out[0] = '-';
        out[1] = '-';
        out[2] = '\0';
        return;
    }
    int neg = 0;
    if (v < 0.0f) {
        neg = 1;
        v = -v;
    }
    uint32_t scale = (decimals == 1U) ? 10U : (decimals == 2U ? 100U : 1U);
    uint32_t n = (uint32_t)(v * (float)scale + 0.5f);
    char tmp[12];
    int k = 0;
    do {
        tmp[k++] = (char)('0' + (n % 10U));
        n /= 10U;
    } while (n > 0U && k < 10);
    int pos = 0;
    if (neg) {
        out[pos++] = '-';
    }
    while (k > 0) {
        out[pos++] = tmp[--k];
        if (decimals > 0U && k == (int)decimals) {
            out[pos++] = '.';
        }
    }
    out[pos] = '\0';
}

static uint8_t metric_decimals(metric_id_t m)
{
    return (m == METRIC_TEMP || m == METRIC_HUM) ? 1U : 0U;
}

static void draw_header(void)
{
    st7789_fill_rect(0, 0, (int)ST7789_WIDTH, HEADER_H, COL_CARD);
    st7789_draw_text(6, 7, "ENV MONITOR", COL_WHITE, COL_CARD, 2);
    const char *status = "OK";
    uint16_t col = COL_GREEN;
    if (!g_env.ok_sht40 || !g_env.ok_scd41 || !g_env.ok_bme688) {
        status = "CHECK";
        col = COL_YELLOW;
    }
    if (g_env.alarm_active && g_env.alarm_enabled) {
        status = "ALARM";
        col = COL_RED;
    }
    int sx = (int)ST7789_WIDTH - 6 - st7789_text_width(status, 1);
    st7789_draw_text(sx, 10, status, col, COL_CARD, 1);
}

static void draw_footer(void)
{
    st7789_fill_rect(0, FOOTER_Y, (int)ST7789_WIDTH, (int)ST7789_HEIGHT - FOOTER_Y, COL_CARD);
    const char *labels[3] = {"LIVE", "HIST", g_env.alarm_enabled ? "ALARM ON" : "ALARM OFF"};
    for (int i = 0; i < 3; i++) {
        int x = i * 106 + 3;
        int w = 102;
        int active = (i == 0 && s_page == UI_PAGE_LIVE) || (i == 1 && s_page == UI_PAGE_HISTORY) ||
                     (i == 2 && g_env.alarm_enabled);
        uint16_t bg = (i == 2) ? (g_env.alarm_enabled ? COL_GREEN : COL_CARD_HI)
                               : (active ? COL_BLUE : COL_CARD_HI);
        uint16_t fg = (i == 2 && g_env.alarm_enabled) ? COL_BLACK : COL_WHITE;
        st7789_fill_rect(x, FOOTER_Y + 4, w, 29, bg);
        st7789_draw_rect(x, FOOTER_Y + 4, w, 29, COL_BORDER);
        int tw = st7789_text_width(labels[i], 1);
        st7789_draw_text(x + (w - tw) / 2, FOOTER_Y + 15, labels[i], fg, bg, 1);
    }
}

static void draw_card(int x, int y, int w, int h, metric_id_t m, const char *label)
{
    uint8_t valid = env_metric_valid(&g_env, m);
    uint8_t alarm = env_metric_alarm(&g_env, m);
    uint16_t border = alarm ? COL_RED : (valid ? COL_BORDER : COL_MUTED);
    uint16_t fg = alarm ? COL_RED : (valid ? COL_WHITE : COL_MUTED);
    st7789_fill_rect(x, y, w, h, COL_CARD);
    st7789_draw_rect(x, y, w, h, border);
    st7789_draw_text(x + 8, y + 5, label, COL_MUTED, COL_CARD, 1);
    char val[16];
    fmt_value(val, env_metric_value(&g_env, m), metric_decimals(m), valid);
    st7789_draw_text(x + 8, y + 18, val, fg, COL_CARD, 2);
    const char *unit = env_metric_unit(m);
    int vw = st7789_text_width(val, 2);
    int ux = x + 8 + vw + 4;
    if (ux + st7789_text_width(unit, 1) < x + w - 2) {
        st7789_draw_text(ux, y + 26, unit, COL_MUTED, COL_CARD, 1);
    }
}

static void render_live(void)
{
    st7789_fill_rect(0, HEADER_H, (int)ST7789_WIDTH, FOOTER_Y - HEADER_H, COL_BG);
    const int xs[2] = {6, 163};
    const int ys[3] = {33, 90, 147};
    for (int i = 0; i < (int)METRIC_COUNT; i++) {
        int col = i % 2;
        int row = i / 2;
        draw_card(xs[col], ys[row], 151, 53, (metric_id_t)i, s_labels[i]);
    }
}

static void render_history(void)
{
    st7789_fill_rect(0, HEADER_H, (int)ST7789_WIDTH, FOOTER_Y - HEADER_H, COL_BG);
    char head[32];
    char val[16];
    const char *name = env_metric_name(s_metric);
    int pos = 0;
    while (name[pos] != '\0' && pos < 10) {
        head[pos] = name[pos];
        pos++;
    }
    head[pos++] = ' ';
    const char *rest = "HISTORY";
    for (int i = 0; rest[i] != '\0' && pos < 30; i++) head[pos++] = rest[i];
    head[pos] = '\0';
    fmt_value(val, env_metric_value(&g_env, s_metric), metric_decimals(s_metric),
              env_metric_valid(&g_env, s_metric));
    st7789_draw_text(6, 30, head, COL_WHITE, COL_BG, 2);
    int vw = st7789_text_width(val, 2);
    st7789_draw_text((int)ST7789_WIDTH - 6 - vw, 30, val, env_metric_valid(&g_env, s_metric) ? COL_CYAN : COL_MUTED, COL_BG, 2);

    const int cx = 52, cy = 48, cw = 216, ch = 140;
    st7789_fill_rect(cx, cy, cw, ch, COL_CARD);
    st7789_draw_rect(cx, cy, cw, ch, COL_BORDER);
    for (int g = 1; g < 4; g++) {
        int gy = cy + (ch * g) / 4;
        st7789_fill_rect(cx + 1, gy, cw - 2, 1, COL_CARD_HI);
    }
    /* arrows */
    st7789_fill_rect(8, 90, 36, 42, COL_CARD_HI);
    st7789_draw_rect(8, 90, 36, 42, COL_BORDER);
    st7789_draw_text(22, 104, "<", COL_WHITE, COL_CARD_HI, 2);
    st7789_fill_rect(276, 90, 36, 42, COL_CARD_HI);
    st7789_draw_rect(276, 90, 36, 42, COL_BORDER);
    st7789_draw_text(290, 104, ">", COL_WHITE, COL_CARD_HI, 2);

    uint32_t n = g_env.hist_count;
    if (n < 2U) {
        st7789_draw_text(cx + 60, cy + 66, "NO DATA", COL_MUTED, COL_CARD, 1);
        return;
    }
    uint32_t start = (g_env.hist_head + HISTORY_LEN - n) % HISTORY_LEN;
    float vmin = g_env.history[s_metric][start];
    float vmax = vmin;
    for (uint32_t i = 0; i < n; i++) {
        float v = g_env.history[s_metric][(start + i) % HISTORY_LEN];
        if (v < vmin) vmin = v;
        if (v > vmax) vmax = v;
    }
    if ((vmax - vmin) < 0.5f) {
        vmin -= 1.0f;
        vmax += 1.0f;
    }
    float pad = (vmax - vmin) * 0.08f;
    vmin -= pad;
    vmax += pad;
    /* resample onto 297 columns */
    for (int i = 0; i < 296; i++) {
        float t = (float)i / 295.0f * (float)(n - 1U);
        uint32_t i0 = (uint32_t)t;
        if (i0 >= n - 1U) i0 = n - 2U;
        float frac = t - (float)i0;
        float v0 = g_env.history[s_metric][(start + i0) % HISTORY_LEN];
        float v1 = g_env.history[s_metric][(start + i0 + 1U) % HISTORY_LEN];
        float v = v0 + (v1 - v0) * frac;
        float norm = (v - vmin) / (vmax - vmin);
        int y = cy + ch - 4 - (int)(norm * (float)(ch - 8));
        if (y < cy + 2) y = cy + 2;
        if (y > cy + ch - 3) y = cy + ch - 3;
        s_chart_y[i] = (int16_t)y;
    }
    s_chart_y[296] = s_chart_y[295];
    for (int i = 0; i < 296; i++) {
        int x = cx + 1 + i;
        int y0 = s_chart_y[i];
        int y1 = s_chart_y[i + 1];
        int top = (y0 < y1) ? y0 : y1;
        int hgt = (y0 > y1) ? (y0 - y1 + 1) : (y1 - y0 + 1);
        st7789_fill_rect(x, top, 1, hgt, COL_CYAN);
    }
}

void ui_init(void)
{
    s_page = UI_PAGE_LIVE;
    s_metric = METRIC_CO2;
    st7789_fill_screen(COL_BG);
    ui_render();
}

void ui_handle_touch(uint16_t x, uint16_t y)
{
    if (y >= FOOTER_Y) {
        if (x < 106U) {
            s_page = UI_PAGE_LIVE;
        } else if (x < 212U) {
            s_page = UI_PAGE_HISTORY;
        } else {
            g_env.alarm_enabled = g_env.alarm_enabled ? 0U : 1U;
            if (!g_env.alarm_enabled) {
                buzzer_set(0U);
            }
        }
        return;
    }
    if (s_page == UI_PAGE_LIVE) {
        if (y >= 33U && y < 200U) {
            int row = (y < 90U) ? 0 : ((y < 147U) ? 1 : 2);
            int col = (x < 160U) ? 0 : 1;
            int idx = row * 2 + col;
            if (idx >= 0 && idx < (int)METRIC_COUNT) {
                s_metric = (metric_id_t)idx;
                s_page = UI_PAGE_HISTORY;
            }
        }
    } else {
        if (y >= 40U && y < 190U) {
            if (x < 52U) {
                s_metric = (s_metric == 0) ? (metric_id_t)(METRIC_COUNT - 1) : (metric_id_t)(s_metric - 1);
            } else if (x > 268U) {
                s_metric = (metric_id_t)((s_metric + 1) % METRIC_COUNT);
            }
        }
    }
}

void ui_render(void)
{
    st7789_fill_rect(0, 0, (int)ST7789_WIDTH, (int)ST7789_HEIGHT, COL_BG);
    draw_header();
    if (s_page == UI_PAGE_LIVE) {
        render_live();
    } else {
        render_history();
    }
    draw_footer();
}
