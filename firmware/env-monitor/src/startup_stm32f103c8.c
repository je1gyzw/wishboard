#include <stdint.h>

extern uint32_t _estack;
extern uint32_t _sidata;
extern uint32_t _sdata;
extern uint32_t _edata;
extern uint32_t _sbss;
extern uint32_t _ebss;

int main(void);

void Reset_Handler(void);
void Default_Handler(void);
void NMI_Handler(void) __attribute__((weak, alias("Default_Handler")));
void HardFault_Handler(void) __attribute__((weak, alias("Default_Handler")));
void MemManage_Handler(void) __attribute__((weak, alias("Default_Handler")));
void BusFault_Handler(void) __attribute__((weak, alias("Default_Handler")));
void UsageFault_Handler(void) __attribute__((weak, alias("Default_Handler")));
void SVC_Handler(void) __attribute__((weak, alias("Default_Handler")));
void DebugMon_Handler(void) __attribute__((weak, alias("Default_Handler")));
void PendSV_Handler(void) __attribute__((weak, alias("Default_Handler")));
void SysTick_Handler(void) __attribute__((weak, alias("Default_Handler")));
void USART3_IRQHandler(void) __attribute__((weak, alias("Default_Handler")));

typedef void (*isr_fn)(void);

__attribute__((section(".isr_vector"), used))
const isr_fn g_pfnVectors[] = {
    (isr_fn)&_estack,
    Reset_Handler,
    NMI_Handler,
    HardFault_Handler,
    MemManage_Handler,
    BusFault_Handler,
    UsageFault_Handler,
    0, 0, 0, 0,
    SVC_Handler,
    DebugMon_Handler,
    0,
    PendSV_Handler,
    SysTick_Handler,
    /* IRQ 0.. */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, /* WWDG PVD TAMPER RTC */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, /* FLASH RCC EXTI0..2 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, /* EXTI3,4, DMA1 ch1..3 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, /* DMA1 ch4..7, ADC1_2 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, /* USB HP/LP, CAN RX1/SCE, EXTI9_5 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, /* TIM1 BRK/UP/TRG/CC, TIM2, TIM3 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler,           /* TIM4, I2C1 EV/ER, I2C2 EV/ER */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, USART3_IRQHandler,        /* SPI1, SPI2, USART1, USART2, USART3(39) */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler,           /* EXTI15_10, RTCAlarm, USBWakeup, TIM8 BRK/UP */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler,           /* TIM8 TRG/CC, ADC3, FSMC, SDIO, TIM5 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler,           /* SPI3, UART4, UART5, TIM6, TIM7 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler,           /* DMA2 ch1..5 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler,           /* ETH, ETH_WKUP, CAN2 TX/RX0/RX1 */
    Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler, Default_Handler
};

void Default_Handler(void)
{
    for (;;) {
    }
}

void Reset_Handler(void)
{
    uint32_t *src = &_sidata;
    uint32_t *dst = &_sdata;
    while (dst < &_edata) {
        *dst++ = *src++;
    }
    dst = &_sbss;
    while (dst < &_ebss) {
        *dst++ = 0U;
    }
    (void)main();
    for (;;) {
    }
}
