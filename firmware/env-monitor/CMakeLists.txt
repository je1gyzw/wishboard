cmake_minimum_required(VERSION 3.20)
project(env-monitor-firmware C ASM)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

set(CMAKE_C_FLAGS "-mcpu=cortex-m3 -mthumb -mfloat-abi=soft -O2 -g -Wall -Wextra -ffunction-sections -fdata-sections -fno-common")
set(CMAKE_ASM_FLAGS "-mcpu=cortex-m3 -mthumb -mfloat-abi=soft -x assembler-with-cpp")
set(CMAKE_EXE_LINKER_FLAGS "-mcpu=cortex-m3 -mthumb -mfloat-abi=soft -T${CMAKE_SOURCE_DIR}/linker/STM32F103C8Tx_FLASH.ld -nostartfiles --specs=nano.specs --specs=nosys.specs -Wl,--gc-sections -Wl,-Map=${CMAKE_BINARY_DIR}/env-monitor.map")

include_directories(include third_party/bme68x)

add_executable(env-monitor
    src/main.c
    src/startup_stm32f103c8.c
    src/board.c
    src/i2c.c
    src/spi.c
    src/usart.c
    src/st7789.c
    src/font5x7.c
    src/xpt2046.c
    src/app.c
    src/ui.c
    src/sens_common.c
    src/sht40.c
    src/scd41.c
    src/zph01.c
    src/bme688_port.c
    src/zmod4510.c
    third_party/bme68x/bme68x.c
)

set_target_properties(env-monitor PROPERTIES SUFFIX ".elf")

target_link_libraries(env-monitor PRIVATE m)

add_custom_command(TARGET env-monitor POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E chdir ${CMAKE_BINARY_DIR} ${CMAKE_OBJCOPY} -O binary env-monitor.elf env-monitor.bin
    COMMAND ${CMAKE_COMMAND} -E chdir ${CMAKE_BINARY_DIR} ${CMAKE_OBJCOPY} -O ihex env-monitor.elf env-monitor.hex
    COMMAND ${CMAKE_COMMAND} -E chdir ${CMAKE_BINARY_DIR} ${CMAKE_SIZE} env-monitor.elf
    COMMENT "Generating env-monitor.bin / env-monitor.hex"
)
