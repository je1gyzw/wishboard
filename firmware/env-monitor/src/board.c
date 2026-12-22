#include "board.h"

static volatile uint32_t g_ms = 0;
static uint8_t g_buzzer_on = 0;

void SysTick_Handler(void)
{
    g_ms++;
}

void gpio_enable_clock(GPIO_TypeDef *port)
{
    if (port == GPIOA) {
        RCC->APB2ENR |= RCC_APB2ENR_IOPAEN;
    } else if (port == GPIOB) {
        RCC->APB2ENR |= RCC_APB2ENR_IOPBEN;
    } else if (port == GPIOC) {
        RCC->APB2ENR |= RCC_APB2ENR_IOPCEN;
    }
}

void gpio_set_mode(GPIO_TypeDef *port, uint32_t pin, uint32_t mode)
{
    gpio_enable_clock(port);
    if (pin < 8U) {
        uint32_t shift = pin * 4U;
        port->CRL = (port->CRL & ~(0xFUL << shift)) | ((mode & 0xFUL) << shift);
    } else {
        uint32_t shift = (pin - 8U) * 4U;
        port->CRH = (port->CRH & ~(0xFUL << shift)) | ((mode & 0xFUL) << shift);
    }
}

void gpio_write(GPIO_TypeDef *port, uint32_t pin, uint32_t value)
{
    if (value) {
        port->BSRR = (1UL << pin);
    } else {
        port->BSRR = (1UL << (pin + 16U));
    }
}

uint32_t gpio_read(GPIO_TypeDef *port, uint32_t pin)
{
    return (port->IDR >> pin) & 1UL;
}

static void clock_init(void)
{
    /* HSI 8 MHz / 2 * 16 = 64 MHz PLL, APB1 = 32 MHz (div2), APB2 = 64 MHz */
    RCC->CR |= RCC_CR_HSION;
    while ((RCC->CR & RCC_CR_HSIRDY) == 0U) {
    }
    FLASH_ACR = (2UL << 0) | (1UL << 4); /* 2 wait states, prefetch enable */
    RCC->CFGR = RCC_CFGR_PLLMUL_16 | RCC_CFGR_PPRE1_DIV2;
    RCC->CR |= RCC_CR_PLLON;
    while ((RCC->CR & RCC_CR_PLLRDY) == 0U) {
    }
    RCC->CFGR = (RCC->CFGR & ~RCC_CFGR_SW) | RCC_CFGR_SW_PLL;
    while ((RCC->CFGR & RCC_CFGR_SWS) != RCC_CFGR_SWS_PLL) {
    }
}

void board_init(void)
{
    clock_init();
    RCC->APB2ENR |= RCC_APB2ENR_AFIOEN;
    /* SysTick: 1 ms interrupt, processor clock */
    SYSTICK->LOAD = (BOARD_SYSCLK_HZ / 1000UL) - 1UL;
    SYSTICK->VAL = 0UL;
    SYSTICK->CTRL = SYSTICK_CTRL_CLKSOURCE | SYSTICK_CTRL_TICKINT | SYSTICK_CTRL_ENABLE;
    __enable_irq();
    buzzer_init();
}

uint32_t board_millis(void)
{
    return g_ms;
}

void delay_ms(uint32_t ms)
{
    uint32_t start = g_ms;
    while ((g_ms - start) < ms) {
        __wfi();
    }
}

void delay_us(uint32_t us)
{
    if (us >= 1000U) {
        delay_ms(us / 1000U);
        us %= 1000U;
    }
    /* coarse busy loop, conservative (>= requested) at 64 MHz */
    for (volatile uint32_t i = 0; i < us * 16U; i++) {
        __nop();
    }
}

void buzzer_init(void)
{
    gpio_set_mode(BUZZER_PORT, BUZZER_PIN, GPIO_MODE_OUTPUT_PP_50M);
    gpio_write(BUZZER_PORT, BUZZER_PIN, 1U); /* PNP off */
    g_buzzer_on = 0U;
}

void buzzer_set(uint8_t on)
{
    on = on ? 1U : 0U;
    if (on == g_buzzer_on) {
        return;
    }
    g_buzzer_on = on;
    gpio_write(BUZZER_PORT, BUZZER_PIN, on ? 0U : 1U);
}
