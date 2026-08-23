# Codex EPD Dashboard for nRF52811

把 4.2 英寸三色电子价签变成 Codex 状态看板：Windows 后台程序读取本机 Codex 状态，通过 BLE 自动连接价签，并将额度、最近任务、电池信息和同步时间显示在 400×300 墨水屏上。

本仓库当前主要适配：

- 设备型号：`AESL0420C-Nordic52811-V0`
- 标签型号：`EL042H2WWR/UCA1`
- MCU：Nordic nRF52811
- 屏幕：4.2 英寸 400×300 黑/白/红三色屏
- 控制器：SSD1619 系列适配
- BLE 名称：`NRF_EPD_*`

> 刷写第三方固件有变砖风险。操作前请备份原厂固件，并确认 PCB、屏幕控制器和引脚定义与本项目一致。

## 功能

- 自动扫描并连接信号最强的 `NRF_EPD_*` 设备，也可指定设备名。
- 从本机 `codex app-server` 读取额度与最近任务，不上传第三方服务。
- Windows 托盘后台运行、单实例保活、开机自动启动。
- Codex 内容变化后等待 20 秒重新读取，将连续变化合并成一次刷新。
- 三色屏每次全刷都会清空红色层，减少红色杂点和旧画面残留。
- 固件 `0x22+` 支持受控局部刷新；连续 5 次局刷后自动全刷清残影。
- 固件 `0x23+` 提供真实电池电压；电脑端按 CR 系列纽扣电池曲线估算百分比。
- 估算电量不高于 20% 时显示 `LOW` 提醒。
- 自动记录诊断日志，便于排查 Codex CLI 和蓝牙连接问题。

## 工作方式

```text
本机 Codex app-server
        ↓ 只读
Windows companion（渲染 400×300 图像）
        ↓ BLE
nRF52811 固件
        ↓ SPI
三色电子墨水屏
```

价签本身不联网。自动同步默认每 30 秒检查一次 Codex 可见状态；内容不变时不会连接蓝牙或刷新屏幕。电池遥测默认每 10 分钟读取一次。

## Windows companion

源码位于 [`companion/codex_epd.py`](companion/codex_epd.py)。

### 源码运行

```powershell
cd companion
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe codex_epd.py --preview-only
.venv\Scripts\python.exe codex_epd.py --once --force
```

持续同步：

```powershell
.venv\Scripts\python.exe codex_epd.py --interval 30
```

常用参数：

- `--device NRF_EPD_8054`：固定连接指定设备。
- `--privacy`：隐藏任务标题。
- `--preview-only`：只生成预览，不连接蓝牙。
- `--once --force`：立即执行一次全屏刷新。
- `--tray`：以托盘后台模式运行。

### 打包 Windows EXE

```powershell
python -m pip install -r companion/requirements.txt pyinstaller
python -m PyInstaller --clean --noconfirm codex-epd.spec
```

生成的文件位于 `dist/`。`codex-epd.spec` 已显式包含动态加载的 `pystray._win32` 托盘后端。

## 固件构建

项目包含 Nordic SDK 17.1.0，可使用 Keil MDK 打开：

- `Keil/EPD-nRF52.uvprojx`：nRF52811 应用固件
- `Keil/DFU-nRF52.uvprojx`：nRF52 DFU Bootloader

也可使用 GCC：

```powershell
make -f Makefile.nRF52
```

更多硬件与协议说明见 [`docs/codex-dashboard.md`](docs/codex-dashboard.md) 和 [`docs/devices.md`](docs/devices.md)。

## OTA 与密钥安全

本项目支持 Nordic Secure DFU。OTA 包必须使用与你设备 Bootloader 公钥匹配的私钥签名。

仓库**不会提供或提交 `tools/priv.pem`**。请自行生成并妥善保管私钥；不要使用陌生人的私钥替换 Bootloader，也不要把自己的签名私钥上传到公开仓库。

本项目的目标硬件可通过 Buttonless Secure DFU 进入 `DfuTarg`，应用地址通常会从末位 `54` 变为 `55`。只有在硬件型号、SoftDevice、Bootloader、公钥和固件布局均兼容时才能刷写。

## 局部刷新策略

- 顶部额度、电量、日期以及底部同步时间变化时，优先局部刷新黑白层。
- 任务列表变化时执行全屏刷新。
- 红色层只在全屏刷新时写入并清白。
- 连续 5 次局部刷新后强制全屏刷新，降低残影累积。
- 手动“立即同步（全刷）”始终跳过 20 秒防抖并立即刷新。

## 致谢与来源

本项目是在开源社区已有工作的基础上完成的，特别感谢：

- [YCD12/EPD-nRF5_DYC](https://github.com/YCD12/EPD-nRF5_DYC)：提供 nRF5 电子价签固件、屏幕驱动、BLE 上位机与设备适配基础。本仓库的固件主体由该项目派生。
- [BarryBarrywu/codex-zectrix-dashboard](https://github.com/BarryBarrywu/codex-zectrix-dashboard)：提供将 Codex 状态展示到外部看板的产品思路与参考实现。
- [tsl0922/EPD-nRF5](https://github.com/tsl0922/EPD-nRF5)：更早期的 EPD-nRF5 基础项目。
- [ZinggJM/GxEPD2](https://github.com/ZinggJM/GxEPD2) 与 [Waveshare e-Paper](https://github.com/waveshareteam/e-Paper)：电子墨水屏驱动相关参考。

请同时遵守上游项目的许可证与署名要求。

## 许可证

本仓库延续当前代码库的 [GNU General Public License v3.0](LICENSE)。第三方组件和 Nordic SDK 仍分别受其原有许可证约束。
