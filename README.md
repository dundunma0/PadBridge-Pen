# PadBridge

通过 USB 或同一局域网 Wi-Fi，把 iPad 用作电脑的镜像屏或扩展屏。
支持 Ubuntu/Xorg 和 Windows 11 x64；Windows 安装器会自动配置 USB 和扩展屏幕组件。
iPad 端使用 [OpenDisplay](https://apps.apple.com/app/id6780264891)（Philip Poloczek）。

> **来源说明**：本仓库是基于 [LittleChen12/Pad_Bridge](https://github.com/LittleChen12/Pad_Bridge)
> 的独立衍生版本，不向上游推送改动。上游基线、修改清单和许可证见 [SOURCE.md](SOURCE.md)。
> 本仓库新增 Windows Apple Pencil 压感、相关设置开关与一键打包脚本。
> 下方 0.3.4 下载链接指向上游发布页；本仓库 0.3.9 Windows 包使用
> `powershell -NoProfile -ExecutionPolicy Bypass -File .\package-windows.ps1` 构建。

[下载最新版本](https://github.com/LittleChen12/Pad_Bridge/releases/latest) ·
[Windows 11 使用说明](docs/windows.md) · [开发与构建](CONTRIBUTING.md) · [0.3.4 发布说明](docs/releases/v0.3.4.md)

本轮实现与实测数据见 [Windows 优化记录](docs/windows-optimization.md) 和
[Linux 优化记录](docs/linux-optimization.md)。**v0.3.4** 修复 Windows 设置权限，支持直接设置最高 120 FPS。

| 系统 | 下载 | 使用方式 |
| --- | --- | --- |
| Ubuntu 24.04 x86_64 / Xorg | [`.deb` 安装包](https://github.com/LittleChen12/Pad_Bridge/releases/download/v0.3.4/padbridge_0.3.4_amd64.deb) | 用 `apt install` 安装，从应用菜单启动 |
| Windows 11 x64 | [EXE 安装包](https://github.com/LittleChen12/Pad_Bridge/releases/download/v0.3.4/padbridge-0.3.4-windows-x64-setup.exe) | 一次配置主程序、USB 和扩展组件；从开始菜单启动 |
| Windows 便携使用 | [ZIP 压缩包](https://github.com/LittleChen12/Pad_Bridge/releases/download/v0.3.4/padbridge-0.3.4-windows-x64.zip) | 适合已配置组件的电脑；完整解压后运行 |

[源码包](https://github.com/LittleChen12/Pad_Bridge/releases/download/v0.3.4/padbridge-0.3.4-source.tar.gz)
与 SHA-256 校验文件一并提供在 [v0.3.4 发布页](https://github.com/LittleChen12/Pad_Bridge/releases/tag/v0.3.4)。

## Windows 11

下载 `padbridge-0.3.4-windows-x64-setup.exe`，双击按向导安装即可。
默认安装到当前用户目录，自动创建开始菜单入口，可选桌面快捷方式。
主程序运行库和扩展驱动已内置；缺少 Apple USB 通信组件时，向导自动从 Apple 官方获取并安装。
首次补齐系统组件需要联网和管理员确认，无需另装 Python、iTunes 或手动下载组件。
升级前从托盘退出旧版，再运行新版安装包，连接和画面设置会保留。
便携 ZIP 仍可完整解压使用。源码开发运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1
.\padbridge.cmd
```

默认镜像主屏；安装器配置扩展组件后，可自动创建 iPad 副屏，断开后收回。
扩展模式可保存副屏默认位于左侧或右侧；命令行还可选择 Windows 已启用的物理或虚拟副屏。
使用 Windows Graphics Capture（GDI 回退）、低延迟 NVENC / x264 编码和独立后台进程，
支持 USB、Wi-Fi、触控和托盘。Qt 界面延续 Ubuntu 版的侧栏、卡片和配色。
NVENC 直接处理 BGRA，画面处理与网络发送并行；切换镜像/扩展时自动同步 iPad 的画面比例。
USB 通信组件由 EXE 安装器配置。安装、测试、构建与实机验收范围见 [Windows 文档](docs/windows.md)。
以下安装及系统依赖说明针对 Ubuntu。

## 安装与支持范围

Linux 安装包目标为 **Ubuntu 24.04、x86_64、Xorg 会话**。

从 Releases 下载 `.deb` 后，在文件所在目录运行：

```bash
sudo apt install ./padbridge_0.3.4_amd64.deb
```

安装后从应用菜单打开 **PadBridge**。安装包使用系统依赖，不包含设备 IP、用户设置或开发缓存。
不设置开机启动、不更改启动参数、显卡驱动或 sudoers。
Ubuntu 默认使用 Wayland 的电脑，需要在登录界面选择 **Ubuntu on Xorg**。
其他 Ubuntu / Debian 版本、ARM 和 macOS 未作为本包的支持目标；Windows 使用独立安装包或便携包。

- **镜像**：读取现有主屏，不创建虚拟输出，不改主屏分辨率、刷新率或布局。
- **扩展**：需要 Intel / AMD 驱动支持的空闲 HDMI 接口；不是所有电脑都具备这个条件。
  第一次启动时通过系统认证，仅临时授予本次开机的接口访问权限；用户需属于 plugdev 组。
- **编码**：优先使用经过启动自检的 CUDA 转色/缩放和 NVENC 编码；不可用时回退 CPU 转色加
  NVENC，再尝试 x264 软件编码。无需安装 Windows 的 PyAV 或驱动组件。
  没有 NVIDIA 显卡也可尝试运行，但高分辨率和帧率下的 CPU 性能需要实测。
- 托盘需要系统支持 AppIndicator / StatusNotifier。Ubuntu 默认的 AppIndicators 扩展可用。

安装包结构与依赖可以检查；其他型号电脑的驱动、接口和性能尚未逐台实测。

## 使用

1. 在 iPad 上打开 OpenDisplay；USB 连接时按 iPad 提示信任电脑。
2. 在 PadBridge 选择 **扩展屏幕** 或 **镜像主屏**，以及 USB / Wi-Fi。
3. 点击 **连接 iPad**。修改模式或画面参数前，先点击 **断开连接**。

Wi-Fi 需要同一局域网，并允许 OpenDisplay 的“本地网络”权限。
可自动搜索；发现不到时，直接填写 iPad 的 IP 地址，默认接收端口为 9000。
自动发现使用 Avahi / Bonjour，不扫描整个网段；手动地址支持 IPv4、IPv6 和 .local。

**镜像必须在 PadBridge 中切换。系统设置里的“镜像”不是支持路径。**
扩展可选择副屏默认放在整个桌面的左侧或右侧，与主屏顶部对齐；当前连接中可通过
“排列屏幕”手动调整布局。左侧扩展会按 X11 要求平移桌面原点，保留物理屏幕的尺寸、刷新率和相对排列。
镜像时保留电脑显示设置，iPad 按比例显示完整主屏，
屏幕比例不同时留黑边。iPad 旋转不会改变电脑主屏方向。

### 画面参数

“画面设置”提供预设 / 自定义分辨率、Windows 15～120 FPS / Ubuntu 15～60 FPS、1～200 Mbps 或自动码率。
Windows 按用户设置的目标帧率发送，设置 120 就发送 120，不需要额外开关；实际显示刷新率由 iPad 决定。
参数在下次连接时应用并保存。

- 自动原生：扩展使用 iPad 原生尺寸；镜像尽量使用主屏原始尺寸。
- 自定义分辨率按横屏填写，宽是 8 的倍数，高是偶数，范围 320～3840。
  扩展时设定虚拟屏大小；镜像时作为等比缩放的上限，不修改电脑主屏。
- 自动码率：USB 80 Mbps；Wi-Fi 10 Mbps。码率、帧率都是目标值，实际受内容和设备限制。
- 镜像会遵守接收端解码尺寸和吞吐上限；必要时只缩放传输的视频。
- 保持持续采集，不做静止画面自动降帧。
- 状态卡显示最近两秒的实际发送 FPS；目标帧率仍在画面设置中，网络波动可能使实际值降低。

### 关闭与退出

- 点击窗口 **×**：隐藏到托盘，当前连接继续。
- 托盘 **显示窗口**：恢复界面；**断开连接**：停止串流。
- 托盘或窗口菜单 **退出 PadBridge**：先停止串流、收回属于本程序的虚拟屏，再结束整个软件。
- 镜像退出不会关闭电脑物理屏幕。
- 没有托盘宿主时，窗口不会直接隐藏失联，会提示启用托盘或使用菜单退出。
- 未连接时不运行采集、转换或编码，只有对应平台的界面、托盘和低频状态检查。

USB 拔线会收回扩展屏；Wi-Fi 连接不依赖数据线。正常连接中断时会尝试重连。
本版本修复了 XShm 截图与屏幕尺寸变化之间的特定 BadMatch 竞争：丢弃无效帧并重新采集。
每次启动或切换尺寸时，先发送视频配置，首帧发送后再同步一次真实光标状态，
让接收端及时更新视频显示区域；不会移动电脑鼠标，也不会持续增加关键帧。
这不代表系统显卡驱动的任意显示配置变更都已经兼容；不要通过系统设置强制镜像虚拟输出。

## 命令行

```bash
padbridge ui
padbridge start --display-mode mirror --transport usb
padbridge start --display-mode extend --transport wifi --address 192.168.8.123
padbridge start --display-mode extend --display-position left --transport usb
padbridge start --resolution 1920x1440 --fps 30 --bitrate 8
padbridge stop
padbridge status
padbridge doctor
journalctl --user -u padbridge.service -f
```

未指定的启动参数使用上次保存设置。`--resolution native` 与 `--bitrate 0` 恢复自动选项。
用户设置位于 `~/.config/padbridge/connection.json`，缓存位于 `~/.cache/padbridge/`。
`status` 同时提供转色/编码后端、各阶段平均/P95 耗时、最长帧间隔及接收端统计。
卸载使用 `sudo apt remove padbridge`；卸载前请从托盘退出。

## 开发与模块

仓库已包含固定版本的上游运行时代码，普通克隆即可，无需 Git 子模块。
源码运行 `./padbridge`。开发环境需要系统 GTK / GStreamer；`bootstrap.sh` 可下载并局部解压
部分缺失的运行库。发布包不捆绑这些开发运行库，通过 apt 安装标准依赖。

| 模块 | 职责 |
| --- | --- |
| `padbridge_app/cli.py` | 命令行入口 |
| `service.py`、`preferences.py` | 工作进程生命周期、状态、原子保存设置 |
| `worker.py` | 串流进程装配 |
| `displays.py`、`display_layout.py` | 只读镜像、扩展屏创建、左右布局与回收 |
| `encoding.py`、`encoding_profiles.py`、`x11_capture.py` | 管线、按插件能力选择转色/编码参数、截图保护 |
| `stream_sender.py`、`stream_metrics.py` | 有界顺序发送、完成帧与阶段耗时统计 |
| `network.py` | Bonjour 搜索、握手、TCP 缓冲 |
| `video.py` | 参数模型与边界校验 |
| `ui/application.py`、`ui/window.py` | 异步界面行为与窗口布局 |
| `ui/panels.py`、`ui/tray.py`、`ui/styles.css` | 控件、托盘、样式 |
| `enable_display.py` | 独立的最小权限辅助程序 |
| `windows/` | Windows 的采集、编码、设备、输入、工作进程和 Qt 界面，详见 [跨平台架构](docs/architecture.md) |

界面不直接设置显示模式，也不启动编码器；用户连接后才创建独立工作进程，Linux 由 systemd 用户服务管理。
镜像适配器仅查询 RandR。输入与光标始终按原始采集区域映射，与视频缩放解耦。

```bash
./test.sh
python3 packaging/build_deb.py
```

无显示器 / iPad 的 CI 使用 `./test.sh --unit-only`；完整发布使用
`python3 packaging/build_release.py`，生成 `.deb`、对应提交的源码压缩包和 `SHA256SUMS`。
推送与源码版本一致的 `v*` 标签会在测试通过后自动发布到 GitHub Releases。

回归测试覆盖协议 / 会话、PRIME 接口匹配、授权范围、参数迁移、解码上限和主屏不被修改。
`tests/isolated_capture.py` 在离屏 Xephyr 中复现尺寸变化导致的截图错误，对照无保护与有保护的行为；
不调整真实显示器。额外实机检查包括镜像、扩展、参数应用、托盘退出和闲置占用。
构建输出为 `dist/padbridge_0.3.1_amd64.deb`。

## 已知边界与来源

Windows 支持 Apple Pencil 压感与倾角（Windows Ink 合成笔，无需安装驱动）；
Ubuntu 版仍不支持 Pencil 压感。当前不支持 Wayland、音频、剪贴板或多 iPad 并行。
Wi-Fi 使用原生 OpenDisplay TCP 协议，当前不加密且没有身份认证，适用于可信局域网。
无云服务器或公网中转。

基于 [OpenDisplay for X11](https://github.com/cray2015/opendisplay-x11)，作者 Vibhanshu Biswas，
GPL-3.0-or-later，保留在 `vendor/opendisplay-x11/`，上游提交
`0301158192212c5aa7ad46d5901048251a46e936`。本地代码同样采用 GPL-3.0-or-later。
来源、保留范围和上游补丁见 [vendor/README.md](vendor/README.md)。
上游会话循环的局部扩展包括：套接字/发送适配器、编码尺寸解码预算、首帧前后同步，以及串流期间发布统计。
接收端属于 [OpenDisplay](https://opendisplay.app/) 项目，单独通过 App Store 安装。
