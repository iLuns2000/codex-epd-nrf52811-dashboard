# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

EPD-nRF5 is an e-paper display (EPD) firmware for Nordic nRF5 series MCUs (nRF51/nRF52811/nRF52810). It communicates with a [web-based host app](https://ycd12.github.io/EPD-nRF5_DYC/) via BLE to transfer images and configure display modes. The current branch is a personal fork maintained for Hema (盒马) 4.2" price tags.

Supported display modes: picture frame, calendar (with lunar/solar terms, holidays), clock, and daily info (weather/todo/quote).

## Build Commands

### Keil MDK (primary IDE)
Open `.uvprojx` project files in `Keil/`:
- `EPD-nRF52.uvprojx` — nRF52811 application firmware
- `EPD-nRF51.uvprojx` — nRF51822 application firmware
- `DFU-nRF52.uvprojx` / `DFU-nRF51.uvprojx` — DFU bootloader projects

### GCC Makefile
```bash
# nRF52 build
make -f Makefile.nRF52              # builds _build/nrf52811_xxaa.out/.hex
make -f Makefile.nRF52 flash        # flash via nrfjprog
make -f Makefile.nRF52 flash_softdevice  # flash S112 softdevice
make -f Makefile.nRF52 erase        # erase chip

# nRF51 build
make -f Makefile.nRF51              # builds _build/nrf51822_xxaa.out/.hex
make -f Makefile.nRF51 flash
make -f Makefile.nRF51 flash_softdevice
```

Requires: `arm-none-eabi-gcc`, `nrfjprog` (Nordic command line tools).

### Windows Emulator (for GUI development)
```bash
make -f Makefile.win32              # builds emulator.exe (requires gcc with -lgdi32)
```

### OTA Package Creation
```bash
tools/make-ota-nrf51.bat            # create DFU OTA package for nRF51
tools/make-ota-nrf52.bat            # create DFU OTA package for nRF52
```

## Code Architecture

### Three-layer architecture

1. **`main.c`** — Application entry point. Initializes BLE stack (SoftDevice), timers, power management, watchdog. Runs the main loop with `app_sched_execute()` + `idle_state_handle()`. Contains platform-specific code gated by `#if defined(S112)` (nRF52 SoftDevice S112) vs. older nRF51 SoftDevice S130.

2. **`EPD/`** — E-paper display subsystem:
   - `EPD_service.c/.h` — Custom BLE GATT service. Receives commands (init, write image, refresh, sleep, set config) over BLE characteristics. Handles image transfer with block-level CRC verification and resume support (`image_transfer_ctx_t`).
   - `EPD_driver.c/.h` — Hardware abstraction for EPD SPI communication (GPIO, SPI read/write, reset, busy-wait). Provides Arduino-like API (`pinMode`, `digitalWrite`, `delay`). Defines the `epd_driver_t` struct with function pointers for init/clear/write/refresh/sleep/read_temp.
   - `EPD_config.c/.h` — Persistent config storage (pin mapping, model ID, display mode, wakeup pin, LED pin, week start) using Nordic FDS.
   - `UC81xx.c` — Driver for UltraChip UC8176/UC8179/UC8159 ICs.
   - `SSD16xx.c` — Driver for Solomon Systech SSD1619/SSD1677 ICs.

3. **`GUI/`** — Display rendering engine (runs on MCU and in emulator):
   - `GUI.c/.h` — Main rendering logic. `DrawGUI()` takes `gui_data_t`, `daily_info_data_t*`, and a `buffer_callback` to output pixels. Supports calendar, clock, daily info, and picture modes. Font limitation: only 228 lunar calendar glyphs available; daily info mode renders ASCII text only.
   - `Adafruit_GFX.c/.h` — Graphics primitives (lines, rects, text).
   - `fonts.c/.h` — Bitmap font data.
   - `u8g2_font.c/.h` — Additional font rendering from u8g2 library.
   - `Lunar.c/.h` — Chinese lunar calendar calculations (solar terms, holidays, workday adjustments).

4. **`emulator.c`** — Windows GUI wrapper that renders the EPD display using Win32 GDI. Uses `DrawGUI()` with a bitmap callback. Keyboard: Space=toggle mode, R=toggle BWR, W=cycle week start, arrows=adjust date.

### Key data flow
BLE command → `EPD_service.c` command handler → `EPD_driver.c` SPI writes → EPD hardware. For calendar/clock/daily_info mode, `ble_epd_on_timer()` periodically calls `DrawGUI()` which renders to the framebuffer then refreshes the display.

### BLE Commands
Commands defined in `EPD_service.h` enum `EPD_CMDS`. Key commands: `EPD_CMD_SET_TIME (0x20)`, `EPD_CMD_WRITE_IMAGE (0x30)`, `EPD_CMD_WRITE_BLOCK (0x31)` (CRC transfer), `EPD_CMD_SET_DAILY_INFO (0x40)` (daily info text), `EPD_CMD_SET_CONFIG (0x90)`.

### Conditional compilation
- `defined(S112)` — nRF52 with SoftDevice S112 (newer API: `nrf_sdh`, `nrf_ble_gatt`, buttonless DFU)
- Otherwise — nRF51 with SoftDevice S130 (older API: `softdevice_handler`, `fstorage`)

### SDK
Nordic SDK 17.1.0 for nRF52 (`SDK/17.1.0_ddde560`) and SDK 12.3.0 for nRF51 (`SDK/12.3.0_d7731ad`). These are vendored in the repo.

## Coding Style
- `.clang-format`: Google style base, 120-column limit, 4-space indent, no tabs.
- C code throughout; no C++ in the project.
