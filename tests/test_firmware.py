import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware" / "env-monitor"

# LCKFB-DKX-STM32F103C8T6 card header -> MCU port/pin mapping taken from the
# board pinout, verified against the env-monitor schematic netlist (U1 pins).
# net name: (U1 card pin, expected port, expected pin number)
BOARD_NETS = {
    "TOUCH_CS": (1, "GPIOB", 12),
    "TOUCH_SCK": (2, "GPIOB", 13),
    "TOUCH_MISO": (3, "GPIOB", 14),
    "TOUCH_MOSI": (4, "GPIOB", 15),
    "MCU_BUZZER": (5, "GPIOA", 8),
    "I2C1_SCL": (14, "GPIOB", 6),
    "I2C1_SDA": (15, "GPIOB", 7),
    "ZMOD_INT": (16, "GPIOB", 8),
    "TOUCH_IRQ": (17, "GPIOB", 9),
    "LCD_CS": (29, "GPIOA", 4),
    "LCD_SCK": (30, "GPIOA", 5),
    "LCD_MISO": (31, "GPIOA", 6),
    "LCD_MOSI": (32, "GPIOA", 7),
    "LCD_DC": (33, "GPIOB", 0),
    "LCD_RST": (34, "GPIOB", 1),
    "MCU_USART3_TX": (35, "GPIOB", 10),
    "MCU_USART3_RX": (36, "GPIOB", 11),
}


def _board_macros():
    text = (FW / "include" / "board.h").read_text(encoding="utf-8")
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"^#define\s+(\w+)\s+(\S+)", text, re.M)}


def _pin(macros, name):
    value = macros[name]
    m = re.fullmatch(r"(\d+)U?", value)
    assert m, f"{name} is not an integer pin macro: {value}"
    return int(m.group(1))


def test_board_pinmap_matches_schematic_netlist():
    ir = json.loads((ROOT / "cases" / "env-monitor" / "ir.json").read_text(encoding="utf-8"))
    u1_nets = {}
    for net in ir["nets"]:
        for ep in net["endpoints"]:
            if ep["ref"] == "U1":
                u1_nets[net["name"]] = int(ep["pin"])

    signal_nets = {
        name: pin
        for name, pin in u1_nets.items()
        if name not in ("GND", "VCC_3V3", "VBUS_5V") and not name.startswith("NC_")
    }
    assert set(signal_nets) == set(BOARD_NETS)
    for name, (card_pin, _port, _gpio) in BOARD_NETS.items():
        assert signal_nets[name] == card_pin, f"{name}: schematic U1 pin {signal_nets[name]} != {card_pin}"

    macros = _board_macros()
    port_macros = {
        "TOUCH_CS": "TOUCH_CS_PORT",
        "TOUCH_IRQ": "TOUCH_IRQ_PORT",
        "MCU_BUZZER": "BUZZER_PORT",
        "LCD_CS": "LCD_CS_PORT",
        "LCD_DC": "LCD_DC_PORT",
        "LCD_RST": "LCD_RST_PORT",
        "I2C1_SCL": "I2C_PORT",
        "I2C1_SDA": "I2C_PORT",
        "ZMOD_INT": "ZMOD_INT_PORT",
    }
    pin_macros = {
        "TOUCH_CS": "TOUCH_CS_PIN",
        "TOUCH_SCK": "TOUCH_SCK_PIN",
        "TOUCH_MISO": "TOUCH_MISO_PIN",
        "TOUCH_MOSI": "TOUCH_MOSI_PIN",
        "TOUCH_IRQ": "TOUCH_IRQ_PIN",
        "MCU_BUZZER": "BUZZER_PIN",
        "I2C1_SCL": "I2C_SCL_PIN",
        "I2C1_SDA": "I2C_SDA_PIN",
        "ZMOD_INT": "ZMOD_INT_PIN",
        "LCD_CS": "LCD_CS_PIN",
        "LCD_SCK": "LCD_SCK_PIN",
        "LCD_MISO": "LCD_MISO_PIN",
        "LCD_MOSI": "LCD_MOSI_PIN",
        "LCD_DC": "LCD_DC_PIN",
        "LCD_RST": "LCD_RST_PIN",
        "MCU_USART3_TX": "PM_UART_TX_PIN",
        "MCU_USART3_RX": "PM_UART_RX_PIN",
    }
    for name, (_card_pin, port, gpio) in BOARD_NETS.items():
        assert _pin(macros, pin_macros[name]) == gpio, f"{name}: board.h pin mismatch"
        if name in port_macros:
            assert macros[port_macros[name]] == port, f"{name}: board.h port mismatch"

    # SPI / UART pins without dedicated port macros are configured on the expected GPIO port.
    spi_c = (FW / "src" / "spi.c").read_text(encoding="utf-8")
    for pin_macro in ("LCD_SCK_PIN", "LCD_MISO_PIN", "LCD_MOSI_PIN"):
        assert re.search(rf"gpio_set_mode\(GPIOA,\s*{pin_macro}", spi_c)
    for pin_macro in ("TOUCH_SCK_PIN", "TOUCH_MISO_PIN", "TOUCH_MOSI_PIN"):
        assert re.search(rf"gpio_set_mode\(GPIOB,\s*{pin_macro}", spi_c)
    usart_c = (FW / "src" / "usart.c").read_text(encoding="utf-8")
    assert re.search(r"gpio_set_mode\(GPIOB,\s*PM_UART_TX_PIN", usart_c)
    assert re.search(r"gpio_set_mode\(GPIOB,\s*PM_UART_RX_PIN", usart_c)


def test_sensor_addresses_match_schematic():
    ir = json.loads((ROOT / "cases" / "env-monitor" / "ir.json").read_text(encoding="utf-8"))
    u3_nets = {}
    for net in ir["nets"]:
        for ep in net["endpoints"]:
            if ep["ref"] == "U3":
                u3_nets[int(ep["pin"])] = net["name"]
    # BME688: CSB (pin 6) high selects I2C, SDO (pin 5) low selects address 0x76.
    assert u3_nets[6] == "VCC_3V3"
    assert u3_nets[5] == "GND"

    sht40 = (FW / "src" / "sht40.c").read_text(encoding="utf-8")
    scd41 = (FW / "src" / "scd41.c").read_text(encoding="utf-8")
    bme = (FW / "src" / "bme688_port.c").read_text(encoding="utf-8")
    zmod = (FW / "src" / "zmod4510.c").read_text(encoding="utf-8")
    assert "#define SHT40_ADDR 0x44U" in sht40
    assert "#define SCD41_ADDR 0x62U" in scd41
    assert "#define BME688_ADDR 0x76U" in bme
    assert re.search(r"i2c1_probe\(0x33U\)", zmod)


def test_cmake_lists_all_firmware_sources_and_fits_target():
    cmake = (FW / "CMakeLists.txt").read_text(encoding="utf-8")
    sources = {p.name for p in (FW / "src").glob("*.c")}
    listed = set(re.findall(r"src/([A-Za-z0-9_]+\.c)", cmake))
    assert listed == sources
    assert "third_party/bme68x/bme68x.c" in cmake
    # objcopy/size must run with relative paths (the repo path contains non-ASCII characters).
    assert "chdir" in cmake and "$<TARGET_FILE:env-monitor>" not in cmake

    ld = (FW / "linker" / "STM32F103C8Tx_FLASH.ld").read_text(encoding="utf-8")
    assert re.search(r"FLASH\s*\(rx\)\s*:\s*ORIGIN\s*=\s*0x08000000,\s*LENGTH\s*=\s*64K", ld)
    assert re.search(r"RAM\s*\(rwx\)\s*:\s*ORIGIN\s*=\s*0x20000000,\s*LENGTH\s*=\s*20K", ld)
