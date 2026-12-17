# 来源与修改说明

本仓库是 PadBridge 的独立衍生版本，**不向上游仓库推送改动**。

- 上游项目：[LittleChen12/Pad_Bridge](https://github.com/LittleChen12/Pad_Bridge)
- 上游基线提交：`fa112310a6858b50f345fa3a020de2c9452b7745`（`main`）
- 上游作者与维护者：LittleChen12 及 PadBridge 贡献者
- 衍生仓库：[dundunma0/PadBridge-Pen](https://github.com/dundunma0/PadBridge-Pen)
- 许可证：GPL-3.0-or-later，完整条款见 [LICENSE](LICENSE)，上游版权与许可证原文保留

## 本仓库新增或修改

- Windows 端 Apple Pencil 压感：协商 OpenDisplay 协议 v3，把 `pencil` / `proximity`
  事件转换为 Windows Ink 合成笔输入，支持压力、倾角、悬停、抬笔和防手掌误触。
- 「画面设置 → 手写笔压感」开关与命令行 `--pen` / `--no-pen`，默认开启。
- 压力与倾角结构按 Windows SDK 修正，非接触帧不再声明压力和倾角。
- 新增 `package-windows.ps1` 一键打包入口，生成 Windows 安装 EXE、便携 ZIP、
  对应源码包和 SHA-256 校验文件，并在打包后运行 EXE 自检。
- 版本号与发布说明更新为 0.3.9；USB 自动码率提升到 80 Mbps、手动上限 200 Mbps；
  新增双指缩放模式，完善手指与 Apple Pencil 的独立输入处理。

## 其他来源

OpenDisplay for X11 的来源、许可证和本地补丁见 [vendor/README.md](vendor/README.md)；
OpenDisplay iPad 接收端属于 [OpenDisplay](https://opendisplay.app/) 项目。
