#include "usart.h"
#include "board.h"

#define RX_RING_SIZE 128U

static volatile uint8_t rx_buf[RX_RING_SIZE];
static volatile uint16_t rx_head = 0;
static volatile uint16_t rx_tail = 0;
static volatile uint32_t rx_overflow = 0;

void usart3_init(uint32_t baud)
{
    gpio_set_mode(GPIOB, PM_UART_TX_PIN, GPIO_MODE_AF_PP_50M);
    gpio_set_mode(GPIOB, PM_UART_RX_PIN, GPIO_MODE_INPUT_PULL);
    GPIOB->BSRR = (1UL << PM_UART_RX_PIN);
    RCC->APB1ENR |= RCC_APB1ENR_USART3EN;
    USART3->CR1 = 0U;
    USART3->CR2 = 0U;
    USART3->CR3 = 0U;
    USART3->BRR = (uint16_t)((BOARD_SYSCLK_HZ / 2UL + baud / 2UL) / baud); /* APB1 = 32 MHz */
    USART3->CR1 = (1UL << 13) | (1UL << 3) | (1UL << 2) | (1UL << 5); /* UE TE RE RXNEIE */
    NVIC->ISER[1] = (1UL << (USART3_IRQn - 32U));
}

int usart3_get_byte(uint8_t *out)
{
    if (rx_head == rx_tail) {
        return 0;
    }
    *out = rx_buf[rx_tail];
    rx_tail = (uint16_t)((rx_tail + 1U) % RX_RING_SIZE);
    return 1;
}

uint32_t usart3_rx_overflow_count(void)
{
    return rx_overflow;
}

void USART3_IRQHandler(void)
{
    uint32_t sr = USART3->SR;
    if (sr & ((1UL << 5) | (1UL << 3))) { /* RXNE or ORE */
        uint8_t b = (uint8_t)USART3->DR;
        if (sr & (1UL << 5)) {
            uint16_t next = (uint16_t)((rx_head + 1U) % RX_RING_SIZE);
            if (next == rx_tail) {
                rx_overflow++;
            } else {
                rx_buf[rx_head] = b;
                rx_head = next;
            }
        }
    }
}
