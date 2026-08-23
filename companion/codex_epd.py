#!/usr/bin/env python3
"""Render local Codex status and push it to an EPD-nRF5 400x300 tag over BLE."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime

from PIL import Image, ImageChops, ImageDraw, ImageFont

SERVICE_UUID = "62750001-d828-918d-fb46-b6c11c675aec"
CHAR_UUID = "62750002-d828-918d-fb46-b6c11c675aec"
VERSION_UUID = "62750003-d828-918d-fb46-b6c11c675aec"
WIDTH, HEIGHT = 400, 300
CMD_INIT, CMD_WRITE_IMAGE, CMD_REFRESH = 0x01, 0x30, 0x05
CMD_SET_WINDOW, CMD_PARTIAL_REFRESH = 0x34, 0x35
CMD_QUERY_DEVICE_INFO, RSP_DEVICE_INFO = 0x36, 0xA2
PARTIAL_FIRMWARE_VERSION = 0x22
TELEMETRY_FIRMWARE_VERSION = 0x23
FULL_REFRESH_AFTER = 5
TELEMETRY_INTERVAL = 600
BATTERY_STATE_FILE = ".battery-state.json"
LOW_BATTERY_PERCENT = 20
UPDATE_DEBOUNCE_SECONDS = 20
WAKE_EVENT = threading.Event()
FORCE_EVENT = threading.Event()
STOP_EVENT = threading.Event()


def app_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


LOG_PATH = app_directory() / "codex-epd.log"


def write_log(message: str) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    try:
        with LOG_PATH.open("a", encoding="utf-8") as output:
            output.write(f"[{timestamp}] {message}\n")
    except OSError:
        pass


def acquire_tray_mutex() -> bool:
    if os.name != "nt":
        return True
    import ctypes

    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\CodexEpdTrayAutoSync")
    if not handle:
        return False
    # ERROR_ALREADY_EXISTS: another tray instance owns the named mutex.
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.kernel32.CloseHandle(handle)
        return False
    acquire_tray_mutex.handle = handle
    return True


def codex_program() -> str:
    explicit = os.environ.get("CODEX_CLI")
    if explicit:
        return explicit
    # Prefer the CLI shim. The Microsoft Store executable may be discoverable
    # through PATH while direct CreateProcess access is denied to child programs.
    for name in ("codex.cmd", "codex", "codex.exe"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("找不到 Codex CLI；请先安装 Codex，或设置 CODEX_CLI 环境变量")


def rpc_request(method: str, params) -> dict:
    child_env = os.environ.copy()
    if os.name == "nt" and not child_env.get("HOME"):
        windows_home = child_env.get("USERPROFILE")
        if not windows_home:
            drive = child_env.get("HOMEDRIVE", "")
            home_path = child_env.get("HOMEPATH", "")
            windows_home = drive + home_path
        if not windows_home:
            windows_home = str(Path.home())
        child_env["HOME"] = windows_home
        child_env.setdefault("USERPROFILE", windows_home)
        home_drive, home_path = os.path.splitdrive(windows_home)
        if home_drive:
            child_env.setdefault("HOMEDRIVE", home_drive)
            child_env.setdefault("HOMEPATH", home_path or "\\")
        write_log(f"RPC supplied HOME={windows_home!r}")
    program = codex_program()
    write_log(f"RPC start method={method} codex={program!r}")
    stderr_log = LOG_PATH.open("a", encoding="utf-8")
    stderr_log.write(f"\n--- Codex stderr: {method} ---\n")
    stderr_log.flush()
    popen_options = {}
    if os.name == "nt":
        # The tray executable has no console. Without these flags Windows opens
        # a visible cmd window every time the npm codex.cmd shim is launched.
        startup_info = subprocess.STARTUPINFO()
        startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup_info.wShowWindow = 0
        popen_options["startupinfo"] = startup_info
        popen_options["creationflags"] = subprocess.CREATE_NO_WINDOW
    process = subprocess.Popen(
        # Stdio is the default transport. Omitting --stdio also supports older
        # Codex CLI builds where that compatibility flag did not exist yet.
        [program, "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr_log,
        text=True,
        encoding="utf-8",
        bufsize=1,
        env=child_env,
        **popen_options,
    )
    assert process.stdin and process.stdout
    messages: queue.Queue[str | None] = queue.Queue()

    def read_stdout() -> None:
        try:
            for output_line in process.stdout:
                messages.put(output_line)
        finally:
            messages.put(None)

    threading.Thread(target=read_stdout, daemon=True, name="codex-rpc-reader").start()

    def send(message: dict) -> None:
        write_log(f"RPC send method={method} id={message.get('id')} rpc_method={message.get('method')}")
        process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        process.stdin.flush()

    def receive(request_id: int) -> dict:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                line = messages.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                try:
                    exit_code = process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    exit_code = process.poll()
                write_log(f"RPC stdout closed method={method} exit={exit_code}")
                raise RuntimeError(
                    f"Codex app-server 启动失败（退出码 {exit_code}），请查看 {LOG_PATH.name}"
                )
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                write_log(f"RPC non-JSON stdout method={method}: {line.rstrip()[:500]}")
                continue
            write_log(
                f"RPC recv method={method} id={message.get('id')} "
                f"has_result={'result' in message} has_error={'error' in message}"
            )
            if message.get("id") != request_id:
                continue
            if "error" in message:
                write_log(f"RPC error method={method}: {message['error']!r}")
                raise RuntimeError(f"Codex app-server 返回错误：{message['error']}")
            return message.get("result", {})
        write_log(f"RPC timeout method={method} waiting_for_id={request_id} exit={process.poll()}")
        raise RuntimeError("Codex app-server 响应超时")

    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {
            "name": "codex-epd-nrf5", "version": "0.1.0"}}})
        receive(1)
        send({"method": "initialized"})
        send({"id": 2, "method": method, "params": params})
        return receive(2)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        stderr_log.close()
        write_log(f"RPC end method={method} exit={process.returncode}")


def read_codex_state() -> dict:
    quota = rpc_request("account/rateLimits/read", None)
    threads = rpc_request("thread/list", {
        "cursor": None,
        "limit": 3,
        "sortKey": "updated_at",
        "sortDirection": "desc",
        "archived": False,
        "sourceKinds": ["cli", "vscode", "exec", "appServer", "unknown"],
        "useStateDbOnly": True,
    })
    rate_limits = quota.get("rateLimits", quota.get("rate_limits", {}))
    windows = []
    for key in ("primary", "secondary"):
        value = rate_limits.get(key)
        if value:
            windows.append({
                "name": "5 HOUR" if key == "primary" else "WEEKLY",
                "used": int(value.get("usedPercent", value.get("used_percent", 0))),
                "minutes": int(value.get("windowDurationMins", value.get("window_duration_mins", 0))),
                "resets": int(value.get("resetsAt", value.get("resets_at", 0))),
            })
    tasks = []
    for thread in threads.get("data", [])[:3]:
        title = thread.get("name") or "Untitled task"
        raw_status = thread.get("status") or thread.get("state")
        status = raw_status if isinstance(raw_status, str) else "RECENT"
        tasks.append({"title": str(title), "status": str(status).upper()})
    return {"windows": windows, "tasks": tasks, "synced": int(time.time())}


def font(size: int, bold: bool = False):
    candidates = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / ("msyhbd.ttc" if bold else "msyh.ttc"),
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / ("segoeuib.ttf" if bold else "segoeui.ttf"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size)
    return ImageFont.load_default()


def fit(draw: ImageDraw.ImageDraw, text: str, selected_font, max_width: int) -> str:
    if draw.textlength(text, font=selected_font) <= max_width:
        return text
    suffix = "…"
    while text and draw.textlength(text + suffix, font=selected_font) > max_width:
        text = text[:-1]
    return text + suffix


def render(state: dict, privacy: bool = False) -> Image.Image:
    image = Image.new("1", (WIDTH, HEIGHT), 1)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH - 1, 126), fill=0)
    small, body, title, number = font(13), font(16), font(17, True), font(39, True)
    draw.text((14, 10), "CODEX", font=title, fill=1)
    draw.text((386, 12), datetime.now().strftime("%Y-%m-%d"), font=small, fill=1, anchor="ra")

    windows = state.get("windows") or [{"name": "QUOTA", "used": 0, "resets": 0}]
    for index, window in enumerate(windows[:2]):
        x = 14 + index * 200
        remaining = max(0, min(100, 100 - int(window.get("used", 0))))
        draw.text((x, 38), window.get("name", "QUOTA"), font=small, fill=1)
        draw.text((x, 55), f"{remaining}%", font=number, fill=1)
        reset = window.get("resets", 0)
        reset_text = datetime.fromtimestamp(reset).strftime("reset %m-%d %H:%M") if reset else "reset unknown"
        draw.text((x, 108), reset_text, font=small, fill=1)
    if len(windows) > 1:
        draw.line((199, 34, 199, 104), fill=1)

    draw.text((14, 142), "RECENT TASKS", font=title, fill=0)
    tasks = state.get("tasks", [])
    for index in range(3):
        y = 170 + index * 35
        if index < len(tasks):
            task = tasks[index]
            label = task.get("status", "RECENT")[:9]
            task_title = "Private task" if privacy else task.get("title", "Untitled task")
            draw.text((14, y), label, font=small, fill=0)
            draw.text((92, y - 2), fit(draw, task_title, body, 292), font=body, fill=0)
        if index < 2:
            draw.line((14, y + 27, 386, y + 27), fill=0)
    synced = datetime.fromtimestamp(state.get("synced", time.time())).strftime("%Y-%m-%d %H:%M")
    draw.text((14, 286), f"Last sync  {synced}", font=small, fill=0)
    return image


def crc16(payload: bytes) -> int:
    crc = 0xFFFF
    for value in payload:
        crc ^= value
        for _ in range(8):
            crc = ((crc >> 1) ^ 0x8408) if crc & 1 else crc >> 1
    return crc & 0xFFFF


async def find_epd_device(device_name: str | None):
    from bleak import BleakScanner

    target = device_name.strip() if device_name else ""
    print(f"正在扫描 {target or 'NRF_EPD_*'} ...")
    found = await BleakScanner.discover(timeout=12, return_adv=True)
    candidates = []
    for device, advertisement in found.values():
        name = advertisement.local_name or device.name or ""
        advertised_services = {value.lower() for value in (advertisement.service_uuids or [])}
        if target:
            matches = name.casefold() == target.casefold()
        else:
            matches = name.upper().startswith("NRF_EPD_") or SERVICE_UUID in advertised_services
        if matches:
            # Prefer a device advertising our service, then the strongest signal.
            service_score = 1 if SERVICE_UUID in advertised_services else 0
            candidates.append((service_score, advertisement.rssi, name, device))
    if not candidates:
        write_log(f"BLE scan found {len(found)} devices, 0 compatible NRF_EPD candidates")
        raise RuntimeError(
            f"没有找到 {target or 'NRF_EPD_*'}；请关闭 nRF Connect 和网页蓝牙连接后重试"
        )
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, rssi, name, device = candidates[0]
    write_log(f"BLE selected name={name!r} address={device.address} rssi={rssi} candidates={len(candidates)}")
    print(f"已找到：{name or device.address}（{device.address}，{rssi} dBm）")
    return device, name


def estimated_battery_percent(millivolts: int | None) -> int | None:
    """Estimate CR-series primary-cell capacity from its resting voltage.

    Coin cells have a long, flat discharge curve, so this is deliberately an
    estimate rather than a fuel-gauge reading. A small persistent EMA prevents
    display refresh load from making the percentage jump between samples.
    """
    if millivolts is None or not 1800 <= millivolts <= 3600:
        return None

    state_path = app_directory() / BATTERY_STATE_FILE
    filtered_mv = float(millivolts)
    try:
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        previous_mv = float(saved.get("filtered_mv", millivolts))
        if 1800 <= previous_mv <= 3600:
            filtered_mv = previous_mv * 0.75 + millivolts * 0.25
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    try:
        state_path.write_text(
            json.dumps({"filtered_mv": round(filtered_mv, 1), "sample_mv": millivolts}),
            encoding="utf-8",
        )
    except OSError:
        pass

    # Approximate unloaded CR2450/CR2430 curve. Interpolate between anchors.
    curve = ((2500, 0), (2700, 10), (2800, 25), (2900, 50),
             (3000, 75), (3100, 90), (3200, 100))
    if filtered_mv <= curve[0][0]:
        return 0
    if filtered_mv >= curve[-1][0]:
        return 100
    for (low_mv, low_pct), (high_mv, high_pct) in zip(curve, curve[1:]):
        if filtered_mv <= high_mv:
            ratio = (filtered_mv - low_mv) / (high_mv - low_mv)
            return round(low_pct + ratio * (high_pct - low_pct))
    return 0


def decorate_device_header(image: Image.Image, device_name: str, millivolts: int | None) -> None:
    draw = ImageDraw.Draw(image)
    draw.rectangle((190, 0, WIDTH - 1, 31), fill=0)
    suffix = (device_name.rsplit("_", 1)[-1] if "_" in device_name else device_name)[-4:].upper()
    voltage = f"{millivolts / 1000:.2f}V" if millivolts else "--.--V"
    percent = estimated_battery_percent(millivolts)
    if percent is not None and percent <= LOW_BATTERY_PERCENT:
        text = f"{datetime.now():%m-%d} LOW {percent}% {suffix or '----'}"
    else:
        capacity = f"{percent}%" if percent is not None else "--%"
        text = f"{datetime.now():%m-%d} {voltage}/{capacity} {suffix or '----'}"
    draw.text((390, 12), text, font=font(11), fill=1, anchor="ra")
    write_log(f"Battery display voltage_mv={millivolts} estimated_percent={percent}")


def changed_box(previous: Image.Image, current: Image.Image, area: tuple[int, int, int, int]):
    difference = ImageChops.difference(previous.crop(area), current.crop(area)).getbbox()
    if not difference:
        return None
    x0 = area[0] + difference[0]
    y0 = area[1] + difference[1]
    x1 = area[0] + difference[2]
    y1 = area[1] + difference[3]
    x0 &= ~7
    x1 = min(WIDTH, (x1 + 7) & ~7)
    return x0, y0, x1, y1


async def push(image: Image.Image, device_name: str | None, previous_image: Image.Image | None,
               partial_count: int, force_full: bool) -> int:
    from bleak import BleakClient, BleakScanner

    device, detected_name = await find_epd_device(device_name)
    async with BleakClient(device, timeout=20) as client:
        loop = asyncio.get_running_loop()
        telemetry_future = loop.create_future()

        def notification_handler(sender, payload: bytearray):
            data = bytes(payload)
            if len(data) >= 3 and data[0] == RSP_DEVICE_INFO and not telemetry_future.done():
                telemetry_future.set_result(data[1] | (data[2] << 8))

        await client.start_notify(CHAR_UUID, notification_handler)
        await client.write_gatt_char(CHAR_UUID, bytes([CMD_INIT]), response=True)
        await asyncio.sleep(0.2)
        try:
            version = await client.read_gatt_char(VERSION_UUID)
            print(f"固件版本：0x{version[0]:02x}")
            write_log(f"BLE connected firmware=0x{version[0]:02x}")
        except Exception:
            version = b"\x00"

        millivolts = None
        if version and version[0] >= TELEMETRY_FIRMWARE_VERSION:
            try:
                await client.write_gatt_char(CHAR_UUID, bytes([CMD_QUERY_DEVICE_INFO]), response=True)
                millivolts = await asyncio.wait_for(telemetry_future, timeout=2)
                write_log(f"Device telemetry voltage_mv={millivolts} name={detected_name!r}")
            except Exception as telemetry_error:
                write_log(f"Device telemetry unavailable: {telemetry_error!r}")
        decorate_device_header(image, detected_name, millivolts)

        if previous_image is not None and not force_full:
            if ImageChops.difference(previous_image, image).getbbox() is None:
                write_log("Display skipped after telemetry: rendered pixels unchanged")
                return partial_count

        bitmap = image.convert("1").tobytes()
        # Legacy 0x30 works on old and new firmware. Windows normally negotiates a larger MTU,
        # but 180-byte payloads remain conservative for the nRF52811 SoftDevice configuration.
        characteristic = client.services.get_characteristic(CHAR_UUID)
        max_write = getattr(characteristic, "max_write_without_response_size", 20)
        chunk_size = max(18, min(180, max_write - 2))
        async def send_plane(data: bytes, layer: int, label: str) -> None:
            for offset in range(0, len(data), chunk_size):
                # High nibble 0 starts a plane; 0xF continues it.
                # Low nibble 0xF selects black RAM and 0 selects color RAM.
                cfg = layer if offset == 0 else 0xF0 | layer
                packet = bytes([CMD_WRITE_IMAGE, cfg]) + data[offset:offset + chunk_size]
                response = ((offset // chunk_size) % 12 == 11) or offset + chunk_size >= len(data)
                await client.write_gatt_char(CHAR_UUID, packet, response=response)
                if not response:
                    await asyncio.sleep(0.006)
                print(f"\r发送{label}层 {min(offset + chunk_size, len(data))}/{len(data)} bytes", end="")
            print()

        supports_partial = bool(version and version[0] >= PARTIAL_FIRMWARE_VERSION)
        partial_regions = []
        if previous_image is not None and supports_partial and not force_full and partial_count < FULL_REFRESH_AFTER:
            # The task list is intentionally full-refresh only. It occupies the
            # largest high-detail area and is most susceptible to ghosting.
            tasks_changed = changed_box(previous_image, image, (0, 127, WIDTH, 275)) is not None
            if not tasks_changed:
                for area in ((0, 0, WIDTH, 127), (0, 275, WIDTH, HEIGHT)):
                    box = changed_box(previous_image, image, area)
                    if box:
                        partial_regions.append(box)

        if partial_regions:
            try:
                for x0, y0, x1, y1 in partial_regions:
                    width, height = x1 - x0, y1 - y0
                    header = bytes([CMD_SET_WINDOW]) + b"".join(
                        value.to_bytes(2, "little") for value in (x0, y0, width, height)
                    )
                    await client.write_gatt_char(CHAR_UUID, header, response=True)
                    region = image.crop((x0, y0, x1, y1)).convert("1").tobytes()
                    await send_plane(region, 0x0F, f"局部 {x0},{y0} {width}x{height}")
                    await client.write_gatt_char(CHAR_UUID, bytes([CMD_PARTIAL_REFRESH]), response=True)
                print(f"局部刷新完成（第 {partial_count + 1}/{FULL_REFRESH_AFTER} 次）。")
                write_log(f"Display partial refresh regions={partial_regions!r} count={partial_count + 1}")
                return partial_count + 1
            except Exception as partial_error:
                write_log(f"Partial refresh failed, falling back to full: {partial_error!r}")
                print("局部刷新失败，自动改为全屏刷新。")

        await send_plane(bitmap, 0x0F, "黑白")
        # A three-color controller keeps the red plane independently. Always
        # overwrite it with white, otherwise pixels from the previous image
        # remain visible as red speckles/ghosting.
        await send_plane(bytes([0xFF]) * len(bitmap), 0x00, "红色清除")
        await client.write_gatt_char(CHAR_UUID, bytes([CMD_REFRESH]), response=True)
        print("全屏刷新完成，局刷计数已清零。")
        write_log("Display full refresh completed")
        return 0


def state_hash(state: dict, privacy: bool) -> str:
    visible = {"windows": state.get("windows"), "tasks": state.get("tasks"), "privacy": privacy}
    return hashlib.sha256(json.dumps(visible, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


async def run(args) -> None:
    cache_path = app_directory() / ".last-frame"
    image_cache_path = app_directory() / ".last-image.png"
    partial_count_path = app_directory() / ".partial-count"
    telemetry_check_path = app_directory() / ".last-telemetry-check"
    while not STOP_EVENT.is_set():
        try:
            force_now = args.force or FORCE_EVENT.is_set()
            state = read_codex_state()
            image = render(state, args.privacy)
            image.save(args.preview)
            digest = state_hash(state, args.privacy)
            previous = cache_path.read_text(encoding="ascii").strip() if cache_path.exists() else ""
            try:
                last_telemetry_check = float(telemetry_check_path.read_text(encoding="ascii"))
            except (OSError, ValueError):
                last_telemetry_check = 0
            telemetry_due = time.time() - last_telemetry_check >= TELEMETRY_INTERVAL
            task_names = [str(task.get("title", ""))[:40] for task in state.get("tasks", [])]
            write_log(
                f"Cycle state digest={digest[:12]} previous={previous[:12]} force={force_now} telemetry_due={telemetry_due} "
                f"tasks={task_names!r}"
            )
            if args.preview_only:
                print(f"预览已生成：{Path(args.preview).resolve()}")
                return
            content_changed = digest != previous
            if content_changed and previous and not force_now:
                write_log(
                    f"Content change detected; debounce waiting {UPDATE_DEBOUNCE_SECONDS}s digest={digest[:12]}"
                )
                print(f"检测到内容变化，等待 {UPDATE_DEBOUNCE_SECONDS} 秒合并连续更新……")
                await asyncio.sleep(UPDATE_DEBOUNCE_SECONDS)
                state = read_codex_state()
                image = render(state, args.privacy)
                image.save(args.preview)
                digest = state_hash(state, args.privacy)
                force_now = args.force or FORCE_EVENT.is_set()
                content_changed = digest != previous
                task_names = [str(task.get("title", ""))[:40] for task in state.get("tasks", [])]
                write_log(
                    f"Debounce settled digest={digest[:12]} previous={previous[:12]} force={force_now} "
                    f"changed={content_changed} tasks={task_names!r}"
                )

            if force_now or content_changed or telemetry_due:
                previous_image = None
                if image_cache_path.exists():
                    try:
                        with Image.open(image_cache_path) as cached:
                            if cached.size == (WIDTH, HEIGHT):
                                previous_image = cached.convert("1").copy()
                    except OSError:
                        previous_image = None
                try:
                    partial_count = int(partial_count_path.read_text(encoding="ascii"))
                except (OSError, ValueError):
                    partial_count = 0
                partial_count = await push(image, args.device, previous_image, partial_count, force_now)
                cache_path.write_text(digest, encoding="ascii")
                image.save(image_cache_path)
                partial_count_path.write_text(str(partial_count), encoding="ascii")
                telemetry_check_path.write_text(str(time.time()), encoding="ascii")
                FORCE_EVENT.clear()
            else:
                print("可见内容没有变化，跳过墨水屏刷新。")
                write_log("Cycle skipped: visible content unchanged")
        except Exception as error:
            if not args.tray:
                raise
            write_log(f"Tray cycle error type={type(error).__name__}: {error}")
        if args.once or STOP_EVENT.is_set():
            return
        if args.tray:
            await asyncio.to_thread(WAKE_EVENT.wait, args.interval)
            WAKE_EVENT.clear()
        else:
            await asyncio.sleep(args.interval)


def run_tray(args) -> None:
    import pystray

    if not acquire_tray_mutex():
        write_log("Tray start ignored: another instance is already running")
        return

    icon_image = Image.new("RGB", (64, 64), "white")
    icon_draw = ImageDraw.Draw(icon_image)
    icon_draw.rounded_rectangle((4, 4, 59, 59), radius=9, fill="black")
    icon_draw.rectangle((13, 13, 50, 50), fill="white")
    icon_draw.text((32, 32), "C", fill="black", font=font(28, True), anchor="mm")

    def sync_now(icon, item):
        FORCE_EVENT.set()
        WAKE_EVENT.set()
        write_log("Tray requested immediate full sync")

    def open_log(icon, item):
        LOG_PATH.touch(exist_ok=True)
        os.startfile(LOG_PATH)

    def exit_tray(icon, item):
        STOP_EVENT.set()
        WAKE_EVENT.set()
        icon.stop()

    worker = threading.Thread(target=lambda: asyncio.run(run(args)), daemon=True, name="codex-epd-sync")
    worker.start()
    tray = pystray.Icon(
        "codex-epd",
        icon_image,
        "Codex EPD 自动同步",
        pystray.Menu(
            pystray.MenuItem("立即同步（全刷）", sync_now),
            pystray.MenuItem("打开诊断日志", open_log),
            pystray.MenuItem("退出", exit_tray),
        ),
    )
    write_log("Tray started")
    tray.run()
    worker.join(timeout=3)
    write_log("Tray stopped")


def main() -> None:
    write_log(f"Program start version=0.4.3 argv={sys.argv[1:]!r}")
    parser = argparse.ArgumentParser(description="Codex status -> EPD-nRF5 BLE dashboard")
    parser.add_argument("--device", default=None, help="optional exact BLE device name; default scans NRF_EPD_*")
    parser.add_argument("--preview", default="codex-dashboard.png", help="preview PNG path")
    parser.add_argument("--preview-only", action="store_true")
    parser.add_argument("--privacy", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=120, help="poll seconds")
    parser.add_argument("--tray", action="store_true", help="run as a persistent system tray app")
    args = parser.parse_args()
    if Path(sys.executable).stem.casefold().endswith("-tray"):
        args.tray = True
    if args.tray:
        run_tray(args)
    else:
        asyncio.run(run(args))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f"错误：{error}", file=sys.stderr)
        write_log(f"Fatal error type={type(error).__name__}: {error}")
        print(f"诊断日志：{LOG_PATH}", file=sys.stderr)
        raise SystemExit(1)
