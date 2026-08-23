# Windows Codex → EPD-NRF5 companion

This is the no-flash path for an existing `NRF_EPD_*` tag. It reads Codex through
the official local `codex app-server`, renders a 400×300 monochrome image, and
writes that image to the existing EPD BLE characteristic. No account data is sent
to a third-party cloud.

For B/W/red panels, every update writes the monochrome plane and then overwrites
the complete red plane with white before one refresh. This prevents stale red RAM
from appearing as colored speckles.

## First run

1. Close nRF Connect and disconnect the web EPD tool; the tag accepts one BLE
   central at a time.
2. Double-click `install-and-preview.cmd`. It creates a local virtual environment,
   installs `bleak` and Pillow, and writes `codex-dashboard.png` without BLE.
3. Inspect the preview.
4. Double-click `push-once.cmd`; it automatically scans for a compatible
   `NRF_EPD_*` tag, connects to the strongest match, and refreshes it.

For continuous updates:

```powershell
.venv\Scripts\python.exe codex_epd.py --interval 120
```

The companion hashes visible state and skips an EPD refresh when nothing changed.
Add `--privacy` to hide task titles. Add `--preview-only` to render without BLE.
If several tags are nearby, use `--device NRF_EPD_8054` to select one explicitly.

Firmware 0x22 and later supports guarded partial refresh. Changes confined to
the quota/header and last-sync footer use black/white partial windows. Task-list
changes use a full B/W/red refresh, and five partial cycles force a full refresh
to clear ghosting. Older firmware automatically stays on full refresh.

Firmware 0x23 and companion 0.4.1 display the measured battery voltage and an
estimated CR-series coin-cell percentage in the top-right header. The estimate
uses a persistent smoothed discharge curve; it is intended as a replacement
trend indicator, not fuel-gauge-grade capacity measurement.

Companion 0.4.2 changes the header to `LOW nn%` at or below 20%. Automatic
content updates are debounced for 20 seconds and re-read before transmission,
so a burst of Codex changes produces one EPD refresh. Manual force sync remains
immediate.

Current task metadata is read-only. On Codex versions that do not expose a task
state through `thread/list`, the task label is shown as `RECENT`; quota and task
titles still update normally.

## Prebuilt executable

When a prebuilt Windows package is published, download it from the repository's
Releases page. The package contains a console executable, a tray executable, and
Chinese launchers for preview, one-shot push, continuous sync, and startup setup.

Diagnostic details are appended to `codex-epd.log` beside the executable. The log
includes the located Codex CLI, RPC method lifecycle, timeouts, and Codex
app-server stderr so failures on another computer can be diagnosed.
