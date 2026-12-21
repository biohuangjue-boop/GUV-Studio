# GUV Studio 1.54.1

Windows x64 / macOS Apple Silicon · Python 3.13 · Tk / HTML

在二维显微图像里追踪 GUV，按帧查看清晰单球、尺寸分布和各通道荧光。全量观测和入选组分开保存，确认名单后再生成正式统计。

[下载安装](https://github.com/biohuangjue-boop/GUV-Studio-Releases#下载安装) · **[五步入门](docs/quickstart.md)** · [参数、按钮和结果表速查](docs/controls.md) · [报告问题](https://github.com/biohuangjue-boop/GUV-Studio-Releases/issues/new/choose)

## 开始使用

本仓库维护源码、测试和发布工具。可直接分享[最新版 Windows 安装包](https://github.com/biohuangjue-boop/GUV-Studio-Releases/releases/latest/download/GUVStudio-Setup-x64.exe)和[公开反馈入口](https://github.com/biohuangjue-boop/GUV-Studio-Releases/issues/new/choose)。原始显微图像、实验结果、复核意见及维护者的反馈快照留在本地。

Windows 安装版自带运行环境。旧版用户先关闭软件，下载并覆盖安装一次。1.54.0 起可在「智能分析」首页点「检查更新」，确认后下载、核验并重启。程序不会定时联网。1.54.1 起，若本机代理连接中断，用户可选择本次直连重试。便携版可查看更新，须从发行页另行安装。EXE 暂无 Windows 代码签名，软件内更新另行使用 Windows CNG 验证发布清单的签名和文件哈希。

1. 用「添加文件」或「图片文件夹」导入。核对帧序、定位通道、Z 层和尺寸单位。熟悉的数据直接点「运行全段并复核」，新条件可先试跑 3–10 帧。
2. 在追踪复核页点击轮廓或编号，查看单球直径与荧光。调节大小、清晰度、稳定性、入组范围和名单。更改定位、边界、追踪或取样时，页顶会提示计算范围。
3. 确认后生成独立统计结果。下次用「打开项目」按数据名、日期和阶段查找。分享结果用「打包分享」，接收者解压整个目录再打开 `index.html`。重测仍需匹配的原图。

Windows 1.54.1 有[拖入文件后退出的反馈](https://github.com/biohuangjue-boop/GUV-Studio-Releases/issues/1)，建议先用按钮导入。

单帧项目只能测该帧。图片序列保留导出的颜色分量，合并 RGB 图的亮度可能受调色、曝光和饱和影响。

## 常用入口

| 需要做什么 | 从哪里开始 |
| --- | --- |
| 从第一张图到入选组结果 | [五步入门](docs/quickstart.md) |
| 选入组帧、调接回力度、测膜和内部 | [按用途查参数](docs/controls.md) |
| 收集反馈和准备新版 | [维护者指南](docs/反馈与更新.md) |
| 接入本地 Agent 或脚本 | [JSON 命令行与 MCP](docs/Agent接口.md) |
| 查按钮、查输出文件 | [使用指南](viewer/阅读说明.md) |
| 确认测量口径 | [分析方法](viewer/分析方法.md) |
| 查看变化与复查版本 | [版本记录](CHANGELOG.md) · [提交和发布](CONTRIBUTING.md) |
| 维护代码 | [架构和计算范围](docs/需求与架构.md) · [迁移对照](docs/模块迁移.md) |
| 本地开发、检查或发布 | [Windows 构建说明](docs/从源码构建.md) |

## 自动查询和计算

`GUV Agent.exe` 与桌面版共用计算流程。在完整解压的目录运行 `& '.\GUV Agent.exe' tools` 查看可用工具。添加 `mcp` 子命令可通过标准输入输出接入 Agent。默认可读取本机项目。用 `--only-project` 可以只开放指定的实验。只有提供输入目录并显式启用 `--allow-run` 才允许试跑和全跑。Agent 不代替实验者确认统计。

## 对开发者

`app.py` 和 `python -m guvstudio` 进入同一个桌面程序。Python 接口见 [guvstudio/api.py](guvstudio/api.py)，批处理使用 [guvstudio/batch.py](guvstudio/batch.py)。`analysis.py` 仅保留旧脚本常用的导入名称。界面在 `guvstudio/desktop` 和 `viewer`，计算流程在 `guvstudio/pipeline`，安装器在 `installer`。测试样品、虚拟环境、构建缓存及安装包都放在源码之外。

## 在 Apple Silicon Mac 上使用

适用于 Apple 芯片和 macOS 14 及以上版本。打开「终端」，复制整行并按回车。安装脚本会优先用 Git 获取本仓库的 `main`，Git 不可用时自动下载 GitHub 源码快照。首次安装请保持联网。

```sh
curl -qfsSL --retry 3 https://raw.githubusercontent.com/biohuangjue-boop/GUV-Studio/main/installer/macos/install.command | /bin/bash
```

安装器优先使用本机原生 arm64 CPython 3.13 和 Tcl/Tk 8.6，把项目依赖装进独立虚拟环境。它会检查终端搜索路径、上次使用的解释器和常见安装目录，并在虚拟环境中实际创建窗口、注册拖放。找不到兼容环境时会复用或下载经 SHA-256 校验的备用 Python。使用本机 Python 时请保留它，若已移除或更换，重新运行安装命令即可。

如果已用 Git 克隆本仓库，也可以在仓库根目录执行 `/bin/bash installer/macos/install.command --from-clone`。安装器使用本地 `HEAD` 中已提交的文件，后续双击更新会跟随 GitHub 的 `main`。

在 Finder 按 ⇧⌘G，输入 `~/Applications/GUV Studio`。双击「启动 GUV Studio.command」可离线启动。保存复核并退出后，双击「更新 GUV Studio.command」获取最新源码。安装器显示所用提交号，窗口和拖放自检通过后才切换版本。结果默认保存在「文稿/GUV分析结果」，复核记录位于 `~/Library/Application Support/GUV Studio`。

维护 Mac 在线安装器时，若运行依赖有变更，请同步更新 [Apple Silicon 依赖哈希](installer/macos/runtime.lock)。[下载脚本](installer/macos/install.command)会读取同一份源码快照中的安装逻辑与依赖清单。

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
