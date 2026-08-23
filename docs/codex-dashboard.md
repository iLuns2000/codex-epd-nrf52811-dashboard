# Codex Dashboard for Alibaba/Hema nRF52811 tags

This firmware mode is intended for the Alibaba Cloud Computing label shown as
`EL042H2WWR/UCA1`, model `AESL0420C-Nordic52811-V0`. The existing nRF52811
default board mapping is used:

| Signal | GPIO |
| --- | ---: |
| MOSI | 20 |
| SCLK | 19 |
| CS | 6 |
| DC | 5 |
| RESET | 4 |
| BUSY | 3 |
| BS | 2 |
| Wake | 18 |
| LED | 7 |

The label does not have network access. A computer companion reads Codex status
and sends a compact snapshot over the existing EPD BLE characteristic. The
screen refreshes only after a commit packet, so intermediate writes never leave
a half-updated dashboard on the display.

## BLE protocol

Command `0x41` uses the packet layout `[command, field, payload_length, payload...]`.
Text is UTF-8, but the current small firmware font should be treated as ASCII for
task titles.

| Field | Payload |
| ---: | --- |
| `0` | `remaining_percent, used_percent, window_hours, stale, privacy` |
| `1` | Reset time text, at most 24 bytes |
| `2` | Last-sync text, at most 20 bytes |
| `3..5` | `status, title...` for recent tasks 1..3; title at most 48 bytes |
| `0x7f` | Empty commit payload; switches to dashboard mode and refreshes |

Task status values are `0` empty, `1` running, `2` completed, `3` failed, and
`4` interrupted. Percentages are clamped by the renderer. A typical update is:

```text
41 00 05 48 1c 05 00 00                 # 72% remaining, 28% used, 5h
41 01 0c 41 75 67 20 31 39 20 32 32 3a 30 30  # "Aug 19 22:00"
41 02 0c 41 75 67 20 31 39 20 31 34 3a 33 32  # "Aug 19 14:32"
41 03 1f 01 ...                         # running task + title
41 7f 00                                # commit and refresh
```

Data is intentionally RAM-only. After a power cycle the device keeps dashboard
mode but displays a waiting message until the companion sends a fresh snapshot.
This avoids showing an old quota as current.

## Hardware verification

The case label confirms the nRF52811 product variant, but not the panel controller
or the PCB routing. Before flashing, retain a dump of the original firmware and
verify the default mapping above against the PCB/test pads. Start with the
fork's default `EPD_SSD1619_420_BWR` 400x300 model (model ID `2`). If initialization or BUSY polarity differs,
select the detected controller through the existing web configurator rather than
changing the dashboard code.
