# env-monitor 固件（STM32F103C8T6）

本目录为 env-monitor 环境监测仪的裸机 C11 固件，对应硬件工程 `design/env-monitor/env-monitor.eprj3`（主控 LCKFB-DKX-STM32F103C8T6，ST7789V 彩色触摸屏，SCD41 / BME688 / SHT40 / ZMOD4510 / ZPH01 传感器）。

## 当前状态

- 已通过 ARM GNU Toolchain 14.2 编译与链接（`-Wall -Wextra` 零警告）。
- 生成产物：`build/env-monitor.elf`、`build/env-monitor.bin`（约 26.4 KB）、`build/env-monitor.hex`、`build/env-monitor.map`。
- 资源占用：Flash `text 26356 + data 84`，RAM `data 84 + bss 8260`，适配 STM32F103C8T6（64 KB Flash / 20 KB RAM）。
- **尚未在真实硬件上运行验证**，外设时序、屏幕方向、触摸校准等需上机确认（见"已知限制"）。

## 构建

依赖：ARM GNU Toolchain（`arm-none-eabi-gcc`）、CMake ≥ 3.20、Ninja（可选）。

在仓库根目录执行（自动查找本机工具链）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File 'firmware/env-monitor/tools/build.ps1'
```

也可手动使用 CMake：

```powershell
$env:PATH = '<arm-none-eabi>/bin;<cmake>/bin;<ninja>;' + $env:PATH
cmake -S firmware/env-monitor -B firmware/env-monitor/build -G Ninja -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake
cmake --build firmware/env-monitor/build
```

构建后处理在构建目录内用相对文件名执行 `objcopy` / `size`，避免中文工程路径传给工具时乱码。

## 烧录

未在实机验证，通用流程：

1. 使用 ST-Link 等 SWD 调试器连接主控板的 SWD 接口（SWDIO / SWCLK / GND / 3.3V）。
2. 使用 STM32CubeProgrammer 或 OpenOCD 烧录：
   - `build/env-monitor.hex`：直接烧录；
   - `build/env-monitor.bin`：起始地址 `0x08000000`。
3. 复位后屏幕应显示标题栏与 6 张数据卡片。

## 引脚映射

与原理图 `env-monitor.eprj3` U1（主控卡板）网络一一对应，定义见 `include/board.h`。

| 功能 | MCU 引脚 | 方向/外设 | 说明 |
| --- | --- | --- | --- |
| LCD_CS | PA4 | SPI1 片选 | ST7789V 低有效 |
| LCD_SCK | PA5 | SPI1_SCK | 16 MHz，Mode 0 |
| LCD_MISO | PA6 | SPI1_MISO | 输入上拉（本驱动只写不读） |
| LCD_MOSI | PA7 | SPI1_MOSI | ST7789V 数据 |
| LCD_DC | PB0 | GPIO 输出 | 0=命令 1=数据 |
| LCD_RST | PB1 | GPIO 输出 | 低有效复位 |
| TOUCH_CS | PB12 | SPI2 片选 | XPT2046 兼容控制器 |
| TOUCH_SCK | PB13 | SPI2_SCK | 2 MHz，Mode 0 |
| TOUCH_MISO | PB14 | SPI2_MISO | 触摸数据入 |
| TOUCH_MOSI | PB15 | SPI2_MOSI | 触摸命令/数据出 |
| TOUCH_IRQ | PB9 | GPIO 输入上拉 | 低有效触摸中断 |
| I2C1_SCL | PB6 | 硬件 I2C1 | 100 kHz，开漏（需外部上拉） |
| I2C1_SDA | PB7 | 硬件 I2C1 | 100 kHz，开漏（需外部上拉） |
| ZMOD_INT | PB8 | GPIO 输入 | 预留，当前未中断驱动 |
| MCU_BUZZER | PA8 | GPIO 输出 | 经 S8550 PNP 驱动，低电平响 |
| MCU_USART3_TX | PB10 | USART3_TX | 9600 8N1（当前只接收） |
| MCU_USART3_RX | PB11 | USART3_RX | 接 ZPH01 TX |

系统时钟使用内部 HSI：`HSI 8 MHz / 2 × 16 = 64 MHz`，APB1 32 MHz、APB2 64 MHz；SysTick 1 ms 节拍。

## 传感器与接口

| 器件 | 接口/地址 | 驱动文件 | 采集周期 | 说明 |
| --- | --- | --- | --- | --- |
| SHT40 | I2C 0x44 | `src/sht40.c` | 1 s | 命令 `0xFD` 高精度测量；温度 `-45 + 175×raw/65535`，湿度 `-6 + 125×raw/65535`；CRC8（多项式 0x31，初值 0xFF） |
| SCD41 | I2C 0x62 | `src/scd41.c` | 2 s 轮询（传感器 5 s 周期测量） | 初始化：`0x3F86` 停止周期测量 → `0x36F6` 唤醒 → `0x21B1` 启动；`0xEC05` 读测量值，3 段 CRC8 校验 |
| BME688 | I2C 0x76 | `src/bme688_port.c` + `third_party/bme68x/` | 3 s | Bosch 官方 BME68x Sensor API（BSD-3-Clause）；强制模式，加热 300 ℃ / 100 ms；读取温度、湿度、气压、气体电阻 |
| ZMOD4510 | I2C 0x33 | `src/zmod4510.c` | 5 s | 仅做 I2C 探测与算法回调钩子 `zmod4510_set_algorithm()`；Renesas OAQ 算法库为专有库，未集成时 O₃ 显示 `--` |
| ZPH01 | USART3 9600 8N1 | `src/zph01.c` | 中断收帧，主循环轮询 | 9 字节帧头 `0xFF 0x18`；校验 = `~(buf[1..7] 之和) + 1`；PM2.5 = `(整数部分 + 小数部分/100) × 10` μg/m³（Winsen 手册 k=1000 经验公式） |

### BME688 VOC 指数

当前 `bme688_voc_index()` 为**相对气体电阻指数**（非 Bosch BSEC 标定 IAQ）：

```text
idx = clamp(100 + 50 × log10(R_baseline / R_gas), 0, 500)
```

首次读数建立基线，空气接近基线（指数 85–115）时基线缓慢滑动（0.2%/次）。仅适合观察相对变化趋势，绝对值标定需集成 BSEC 库。

## 界面与操作

320×240 横屏（ST7789V，MADCTL=0x60）：

- **LIVE 页**：2×3 数据卡片（CO2、PM2.5、VOC、O3、TEMP、HUMID），无效值显示 `--`，超阈值卡片边框变红；顶部状态栏显示 `OK` / `CHECK` / `ALARM`。
- **HIST 页**：历史曲线（240 点环形缓存，2 s 采样，共约 8 分钟窗口），`<` / `>` 切换指标；在 LIVE 页点击任一卡片直接进入该指标历史曲线。
- **底部按钮**：`LIVE` 切换实时页，`HIST` 切换历史页，`ALARM ON/OFF` 开启或关闭蜂鸣器报警。
- 界面刷新：数据变化/触摸后立即重绘，否则每 500 ms 重绘一次（当前为整屏重绘，后续可做局部刷新优化）。
- 波形绘制：将 240 点插值到 296 列，每列用一次 `fill_rect` 画垂直段。

### 报警阈值（`src/app.c`）

| 指标 | 触发条件 |
| --- | --- |
| CO2 | > 1000 ppm |
| PM2.5 | > 75 μg/m³ |
| VOC 指数 | > 150 |
| O3 | > 70 ppb（需算法库接入后有效） |
| 温度 | > 40 ℃ 或 < 5 ℃ |

报警使能且触发时，蜂鸣器按 1 Hz（响 300 ms / 停 700 ms）间歇鸣叫。

## 已知限制与待实机确认

1. **ZMOD4510 O₃ 无读数**：Renesas OAQ O₃/NO₂ 转换算法为专有固件库，需申请后加入驱动并用 `zmod4510_set_algorithm()` 注册回调；当前仅探测器件并让界面显示 `--`。
2. **BME688 VOC**：为气体电阻相对指数，不是 BSEC 标定后的 IAQ/VOC 指数。
3. **显示方向与色彩**：按 HS280S010B（2.8 寸 240×320 ST7789V）横屏假设写死 `MADCTL=0x60`；若实际方向、镜像或 RGB/BGR 顺序不对，请调整 `src/st7789.c` 中初始化寄存器。
4. **触摸校准**：触摸控制器按 XPT2046 兼容协议驱动，原始坐标默认 `200..3900`、默认 `TOUCH_SWAP_XY=1`；实际面板可能需要修改 `include/xpt2046.h` 中 `TOUCH_RAW_MIN/MAX`、`TOUCH_SWAP_XY`、`TOUCH_INVERT_X/Y` 并上机校准。若实际触摸芯片不是 XPT2046 兼容型号，需替换 `src/xpt2046.c`。
5. **I2C 上拉**：I2C1 为开漏，需要确认总线上有合适上拉电阻（传感器模块自带上拉或主板预留）。
6. **传感器时序**：全部驱动仅经编译检查，未在实机波形下验证；如遇读失败可先确认供电、地址（BME688 的 SDO 电平可能把地址改为 0x77）与上拉。
7. **ZPH01 公式**：PM2.5 换算采用手册常用 k=1000 经验系数，不同固件版本模块可能需按实测修正。
8. **蜂鸣器**：按 S8550 PNP 低有效驱动，若实际为有源/无源蜂鸣器差异需确认 PA8 输出能力（当前为 GPIO 翻转高低电平，适合有源蜂鸣器）。

## 目录结构

```text
firmware/env-monitor/
  CMakeLists.txt
  cmake/arm-none-eabi.cmake
  linker/STM32F103C8Tx_FLASH.ld
  tools/build.ps1
  include/           寄存器定义、板级/外设/UI/传感器头文件
  src/               startup、main、板级、I2C/SPI/USART、LCD/触摸、传感器与 UI
  third_party/bme68x/  Bosch 官方 BME68x Sensor API（BSD-3-Clause，见 LICENSE）
  build/             本地构建产物（已被 .gitignore 忽略）
```
