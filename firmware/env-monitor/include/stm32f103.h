#ifndef STM32F103_H
#define STM32F103_H

#include <stdint.h>

#define PERIPH_BASE 0x40000000UL

typedef struct {
    volatile uint32_t CR, CFGR, CIR, APB2RSTR, APB1RSTR;
    volatile uint32_t AHBENR, APB2ENR, APB1ENR, BDCR, CSR;
} RCC_TypeDef;

typedef struct {
    volatile uint32_t CRL, CRH, IDR, ODR, BSRR, BRR, LCKR;
} GPIO_TypeDef;

typedef struct {
    volatile uint32_t EVCR, MAPR, EXTICR[4], MAPR2;
} AFIO_TypeDef;

typedef struct {
    volatile uint32_t CR1, CR2, SR, DR, CRCPR, RXCRCR, TXCRCR, I2SCFGR, I2SPR;
} SPI_TypeDef;

typedef struct {
    volatile uint32_t CR1, CR2, OAR1, OAR2, DR, SR1, SR2, CCR, TRISE;
} I2C_TypeDef;

typedef struct {
    volatile uint32_t SR, DR, BRR, CR1, CR2, CR3, GTPR;
} USART_TypeDef;

typedef struct {
    volatile uint32_t CTRL, LOAD, VAL, CALIB;
} SysTick_TypeDef;

typedef struct {
    volatile uint32_t ISER[8];
    volatile uint32_t RESERVED0[24];
    volatile uint32_t ICER[8];
    volatile uint32_t RESERVED1[24];
    volatile uint32_t ISPR[8];
    volatile uint32_t RESERVED2[24];
    volatile uint32_t ICPR[8];
} NVIC_TypeDef;

#define RCC      ((RCC_TypeDef *)0x40021000UL)
#define AFIO     ((AFIO_TypeDef *)0x40010000UL)
#define GPIOA    ((GPIO_TypeDef *)0x40010800UL)
#define GPIOB    ((GPIO_TypeDef *)0x40010C00UL)
#define GPIOC    ((GPIO_TypeDef *)0x40011000UL)
#define GPIOD    ((GPIO_TypeDef *)0x40011400UL)
#define SPI1     ((SPI_TypeDef *)0x40013000UL)
#define SPI2     ((SPI_TypeDef *)0x40003800UL)
#define I2C1     ((I2C_TypeDef *)0x40005400UL)
#define USART3   ((USART_TypeDef *)0x40004800UL)
#define SYSTICK  ((SysTick_TypeDef *)0xE000E010UL)
#define NVIC     ((NVIC_TypeDef *)0xE000E100UL)

#define FLASH_ACR (*(volatile uint32_t *)0x40022000UL)

/* RCC bits */
#define RCC_CR_HSION       (1UL << 0)
#define RCC_CR_HSIRDY      (1UL << 1)
#define RCC_CR_HSEON       (1UL << 16)
#define RCC_CR_HSERDY      (1UL << 17)
#define RCC_CR_PLLON       (1UL << 24)
#define RCC_CR_PLLRDY      (1UL << 25)
#define RCC_CFGR_SW        (3UL << 0)
#define RCC_CFGR_SW_PLL    (2UL << 0)
#define RCC_CFGR_SWS       (3UL << 2)
#define RCC_CFGR_SWS_PLL   (2UL << 2)
#define RCC_CFGR_PPRE1_DIV2 (4UL << 8)
#define RCC_CFGR_PLLMUL_16  (14UL << 18)
#define RCC_APB2ENR_AFIOEN (1UL << 0)
#define RCC_APB2ENR_IOPAEN (1UL << 2)
#define RCC_APB2ENR_IOPBEN (1UL << 3)
#define RCC_APB2ENR_IOPCEN (1UL << 4)
#define RCC_APB2ENR_SPI1EN (1UL << 12)
#define RCC_APB1ENR_SPI2EN (1UL << 14)
#define RCC_APB1ENR_USART3EN (1UL << 18)
#define RCC_APB1ENR_I2C1EN (1UL << 21)

/* SysTick bits */
#define SYSTICK_CTRL_ENABLE    (1UL << 0)
#define SYSTICK_CTRL_TICKINT   (1UL << 1)
#define SYSTICK_CTRL_CLKSOURCE (1UL << 2)

/* NVIC_SetPriority is not needed; enable USART3 IRQ (IRQ 39) in ISER[1] bit 7 */
#define USART3_IRQn 39U

static inline void __enable_irq(void) { __asm volatile ("cpsie i" ::: "memory"); }
static inline void __disable_irq(void) { __asm volatile ("cpsid i" ::: "memory"); }
static inline void __nop(void) { __asm volatile ("nop"); }
static inline void __wfi(void) { __asm volatile ("wfi"); }

#endif
