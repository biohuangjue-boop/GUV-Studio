# GUV Studio 1.54.2

Windows x64 / macOS Apple Silicon · Python 3.13 · Tk / HTML

在二维显微图像里追踪 GUV，按帧查看清晰单球、尺寸分布和各通道荧光。全量观测和入选组分开保存，确认名单后再生成正式统计。

## 开始使用

本仓库维护源码、测试和发布工具。可直接分享[Windows 和 Mac 下载页](https://github.com/biohuangjue-boop/GUV-Studio-Releases/releases/latest)和[公开反馈入口](https://github.com/biohuangjue-boop/GUV-Studio-Releases/issues/new/choose)。原始显微图像、实验结果、复核意见及维护者的反馈快照留在本地。

Windows 安装版自带运行环境。旧版用户先关闭软件，下载并覆盖安装一次。1.54.0 起可在「智能分析」首页点「检查更新」，确认后下载、核验并重启。程序不会定时联网。1.54.1 起，若本机代理连接中断，用户可选择本次直连重试。便携版可查看更新，须从发行页另行安装。EXE 暂无 Windows 代码签名，软件内更新另行使用 Windows CNG 验证发布清单的签名和文件哈希。

1. 将原图、视频或整组连续图片拖入窗口。核对帧序、定位通道和尺寸单位。直接全跑，或选 3–10 帧试跑。
2. 在追踪复核页点击轮廓或编号，查看单球直径与荧光。调节大小、清晰度、稳定性、入组范围和名单。更改定位、边界、追踪或取样时，页顶会提示计算范围。
3. 确认后生成独立统计结果。下次用「打开项目」按数据名、日期和阶段查找。分享结果用「打包分享」，接收者解压整个目录再打开 `index.html`。重测仍需匹配的原图。

单帧项目只能测该帧。图片序列保留导出的颜色分量，合并 RGB 图的亮度可能受调色、曝光和饱和影响。

**随软件附带离线说明书。** 在主窗口点击「使用说明」或按 F1。复核页和新分享包也提供说明书。要交给助手，可从说明书中复制只读提示，或提供[给 AI 的说明](viewer/给AI的说明.md)。

## 常用入口

| 需要做什么 | 从哪里开始 |
| --- | --- |
| 收集反馈和准备新版 | [维护者指南](docs/反馈与更新.md) |
| 接入本地 Agent 或脚本 | [JSON 命令行与 MCP](docs/Agent接口.md) |
| 查按钮、查输出文件 | [使用指南](viewer/阅读说明.md) |
| 确认测量口径 | [分析方法](viewer/分析方法.md) |
| 查看变化与复查版本 | [版本记录](CHANGELOG.md) · [提交和发布](CONTRIBUTING.md) |
| 维护代码 | [架构和计算范围](docs/需求与架构.md) · [迁移对照](docs/模块迁移.md) |
| 本地开发、检查或发布 | [Windows 构建说明](docs/从源码构建.md) |

## 自动查询和计算

`GUV Agent.exe` 与桌面版共用计算流程。在完整解压的目录运行 `& '.\GUV Agent.exe' tools` 查看可用工具。添加 `mcp` 子命令可通过标准输入输出接入 Agent。默认可读取本机项目。用 `--only-project` 可以只开放指定的实验。只有提供输入目录并显式启用 `--allow-run` 才允许试跑和全跑。Agent 不代替实验者确认统计。

命令行助手可以先运行 `GUV Agent.exe guide` 或 `python -m guvstudio.agent guide` 了解当前授权范围和调用示例。Mac 入口为 `/Applications/GUV Studio.app/Contents/MacOS/GUV Agent`。整理结果时应保留缺测与统计窗口，按项目和视野使用原编号。

## 对开发者

`app.py` 和 `python -m guvstudio` 进入同一个桌面程序。Python 接口见 [guvstudio/api.py](guvstudio/api.py)，批处理使用 [guvstudio/batch.py](guvstudio/batch.py)。`analysis.py` 仅保留旧脚本常用的导入名称。界面在 `guvstudio/desktop` 和 `viewer`，计算流程在 `guvstudio/pipeline`，安装器在 `installer`。测试样品、虚拟环境、构建缓存及安装包都放在源码之外。

## 在 Apple Silicon Mac 上使用

在 macOS 14 或更新版本上，解压 `GUVStudio-<版本>-macOS-arm64.zip`，将 `GUV Studio.app` 拖到「应用程序」后双击打开。可以从 Finder 拖入显微图像、视频或图片目录，也可使用窗口内的文件选择按钮。结果目录默认在「文稿/GUV分析结果」。本地复核记录保存在 `~/Library/Application Support/GUV Studio`。

Mac 压缩包使用本机临时签名（ad hoc），未经 Apple 公证。若 Gatekeeper 阻止打开，请先核对发布者提供的 SHA-256，确认来源后按 Apple 的「隐私与安全性」提示打开。Mac 版通过替换应用手动更新。

### 在 Mac 上从源码构建

使用 Apple Silicon、带 Tcl/Tk 8.6 的 CPython 3.13（例如 python.org 安装包）以及 Xcode Command Line Tools。在仓库根目录执行

```sh
python3.13 -m venv ../.guv_build/mac-venv
. ../.guv_build/mac-venv/bin/activate
python -m pip install --only-binary=:all: -r requirements-macos-build.txt
python -m guvstudio
./build-macos.sh
```

脚本会生成并校验 `../.guv_build/macos-arm64/dist/GUV Studio.app` 及同目录的版本化 ZIP。可用 `python tests/verify_release.py "../.guv_build/macos-arm64/dist/GUV Studio.app"` 在临时目录验证打包后的试跑、全跑、确认导出及 Agent。独立命令行入口位于应用包的 `Contents/MacOS/GUV Agent`。

## 在 Windows 上从新的克隆启动

使用 Windows x64、带 Tcl/Tk 和 pip 的 CPython 3.13，以及 Node.js 和 npm。进入仓库根目录后，在 PowerShell 中运行以下命令。

```powershell
.\prepare.ps1
.\check.ps1
& ..\.guv_build\dependencies\python\Scripts\python.exe -B -X utf8 -m guvstudio
```

首次准备会下载锁定的开发依赖，已备齐离线包可执行 `.\prepare.ps1 -Offline`。默认开发缓存和发布目录均位于仓库的上一级。构建前用 `.\build.ps1 -CheckOnly` 核对依赖。完整命令和独立缓存配置见 [构建说明](docs/从源码构建.md)。

## 结果解释

逐球观测按帧计数。连续三帧观测同一个编号会产生三条记录。对软件版本做复现测试只能验证结果是否一致。评价检出率、边界误差与身份关联准确率需要独立标注。
