# GUV Agent 1.0

GUV Studio 1.53.0 起包含本地命令行程序 `GUV Agent.exe`。普通用户继续使用 `GUV Studio.exe`。两个入口共用读图、计算、追踪和项目文件格式。Agent 可读取兼容的 1.52 至 1.54 系列智能分析项目。无需启动桌面窗口，不监听网络端口。

## 初次接入

先打开应用的「使用说明」→「给 AI 使用」，或直接阅读[给 AI 的说明](../viewer/给AI的说明.md)。1.54.2 起，终端可运行 `guide` 获得当前权限下的 JSON 示例。它不扫描项目。`tools` 和 MCP 建连时也会返回操作提示。先查看工具清单，再按需申请运行权限。

Mac 安装版可在终端执行以下命令。项目父目录和项目名请替换为用户允许读取的值。

```sh
agent="/Applications/GUV Studio.app/Contents/MacOS/GUV Agent"
"$agent" --version
"$agent" --projects "/Users/Shared/GUV/结果" --only-project "示例项目" guide
"$agent" --projects "/Users/Shared/GUV/结果" --only-project "示例项目" tools
"$agent" --projects "/Users/Shared/GUV/结果" --only-project "示例项目" call guv_projects
```

MCP 客户端把上面的可执行文件绝对路径作为 command，参数列表最后一项改为 `mcp`。程序不会为客户端自动开权限。普通对话助手只能根据用户发给它的内容提供建议。

## 先只读查一个项目

在已解压的便携版根目录执行。把示例项目及其父目录换为你指定的目录。安装版可将第一行改为 `$agent = Join-Path $env:LOCALAPPDATA 'GUVStudio\app\GUV Agent.exe'`。源码环境可将 `& $agent` 换成 `python -m guvstudio.agent`。

```powershell
$agent = (Resolve-Path '.\GUV Agent.exe').Path
& $agent --version
$scope = @('--projects', 'D:\GUV\结果', '--only-project', '示例项目')
& $agent @scope guide
& $agent @scope tools
& $agent @scope call guv_projects
```

默认读取当前用户主目录下的 `Documents\GUV分析结果`，只列直接子目录。若需限定范围，在命令名前指定 `--projects <项目父目录>`。可重复设置 `--only-project <目录名>` 只开放指定项目。此时只提供 6 个项目查询工具，任务查询和原图访问一并关闭。若希望在独立目录中操作，可以将要授权的项目完整复制到该目录下。

以下命令适用于 PowerShell 7。Windows PowerShell 5.1 传递中文参数时也可用 `--file` 读取 UTF-8 JSON。

```powershell
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Invoke-GuvTool([string]$Name, [hashtable]$Params) {
    $reply = ($Params | ConvertTo-Json -Depth 8 -Compress) | & $agent @scope call $Name --stdin | ConvertFrom-Json
    if (-not $reply.ok) { throw $reply.error.message }
    return $reply.result
}
$projects = Invoke-GuvTool guv_projects @{}
if ($projects.total -ne 1) { throw "请确认所授权的唯一项目" }
$project = $projects.items[0].project
$info = Invoke-GuvTool guv_project @{ project = $project }
$field = $info.field_page.items[0].field
$frames = Invoke-GuvTool guv_frames @{ project = $project; field = $field; limit = 20 }
$frames.items | Format-Table frame,detected,clear_in_range,uncertain,selected_count
$tracks = Invoke-GuvTool guv_tracks @{ project = $project; field = $field; limit = 5 }
$track = $tracks.items[0].track
$curve = Invoke-GuvTool guv_track @{ project = $project; field = $field; track = $track }
$curve.items | ForEach-Object {
    [pscustomobject]@{ Frame = $_.frame; Detected = $_.observed; Diameter = $_.measurement.diameter }
}
```

## 接口约定

- `tools` 返回机器可读的工具名、字段类型、允许值、必填项和接口版本。调用方式为 `call 工具名`，可追加 `--json`、`--file` 或 `--stdin` 之一。未传参数时使用空对象。单条请求上限 1 MiB。
- 结果为单行 UTF-8 JSON。成功时读取 `ok=true` 和 `result`，失败时读取 `ok=false`、`error.code` 和 `error.message`。任务提交成功只代表已接收，还需要检查后台状态。
- 列表默认每页 50 项。以返回的 `next_offset` 请求下一页，值为空时结束。单页最多 100 项。视野和完整 GUV 编号直接传回，不要按整数重新编号。
- 帧号、通道编号和 Z 层从 1 开始，与正式 CSV 的通道编号相同。旧 `--batch` 和 Python `Source` 的内部通道、Z 索引从 0 开始，调用时不要混用。
- `detected` 是当帧观测数，`clear_in_range` 使用已保存的大小范围和清晰度规则。`uncertain` 表示身份待定。`selected_count` 和单球 `selected` 仅在确认项目的正式统计窗口内有值。未确认、窗口外或缺测返回空值，不能换成 0。未保存的网页调整不进入接口。
- `screening_diameter` 是按大小筛选时使用的检测直径，`shape_reasons` 是当前清晰度规则给出的形态排除原因。大小排除不会改变形态标签。
- `diameter` 是所选测量边界的等效直径，`area` 是二维截面积。单位由 `size_unit` 给出，面积取平方单位。中心为原图像素。每个通道返回固定核心、膜区和内部的实测值。`raw` 表示直接读数，`net` 表示扣背景。合并 RGB 仅代表导出像素值。

| 工具 | 用途 |
| --- | --- |
| `guv_projects` | 按名称和保存阶段搜索项目 |
| `guv_project` | 查看参数、视野、单位、通道与复核入口 |
| `guv_frames` | 查看全部或指定视野的逐帧计数与平均实测直径 |
| `guv_tracks` | 按观测覆盖查找编号，可设置最少观测帧数 |
| `guv_frame` | 查看某一原始帧所有单球的实测，可翻页 |
| `guv_track` | 读取一个编号的时间序列。缺测保留原帧，measurement 为空 |
| `guv_job` | 查询该项目根目录下的 Agent 任务。桌面或旧版批处理没有 Agent 任务号 |
| `guv_inspect` | 指定 --inputs 后可检查其下原图或序列的通道、Z 层和尺寸单位 |
| `guv_analyze` | 授权计算后开始一次试跑或全段分析 |
| `guv_extend_trial` | 沿用已保存的试跑参数扩展至全段，需要本机原图记录 |
| `guv_cancel` | 请求安全取消本接口创建的任务 |

### 数据与索引

首次使用 `guv_frames`、`guv_frame` 或 `guv_track` 会逐帧读取项目。索引保存在 `%LOCALAPPDATA%\GUV Studio\Agent索引`，内容包括编号、文件中的字节位置、帧号和计数摘要。每次查询仍从项目文件读取实测值。项目数据、大小范围或清晰度设置改变后重新索引。清除缓存后，下次查询会重建。无缓存目录写权限时可直接查询，速度会受影响。项目和原图不会被修改。

## 可选计算

明确指定原图与项目的父目录。默认只允许读取，增加 `--allow-run` 才开放计算。不要将整个磁盘作为授权目录。以下示例的目录和文件名需要换成本地实际值。

```powershell
$roots = @('--projects', '.\results', '--inputs', '.\images', '--allow-run', '--max-workers', '4')
@{source='example.czi'} | ConvertTo-Json -Compress | & $agent @roots call guv_inspect --stdin
$trial = @{source='example.czi'; mode='trial'; trial_frames=3; request_id='example-run-1'}
$r = $trial | ConvertTo-Json -Compress | & $agent @roots call guv_analyze --stdin | ConvertFrom-Json
@{job=$r.result.job} | ConvertTo-Json -Compress | & $agent @roots call guv_job --stdin
```

如输入为同一组连续图片，可给出包含这些图片的相对目录，或在 `--inputs` 直接指向该序列目录时使用 `source="."`。默认沿用桌面的通道推断与智能检测，也可明确传入 `primary_channel` 与 `locator_channel`。如需按实际轮廓尽可能多地找球，设置 `candidate_mode="free_outline"`、`detection_policy="quantity"`。调整清晰单球条件、直径、追踪匹配和稳定性的参数以 `tools` 返回的字段为准。直径上下限为 0 时表示该侧不限。已标定数据用 µm，其余用 px。

| 需要调整 | 参数 | 含义 |
| --- | --- | --- |
| 断轨接回 | `relink_level` | 整数 0–10，默认 5。0 关闭接回，不关闭相邻帧追踪 |
| 稳定性 | `stability` | 独立设置 off、cautious、balanced、flexible |
| 清晰单球 | `clear_only` 和 `clarity` | 是否只选清晰单球，宽松 relaxed、标准 standard、严格 strict |
| 面积边界 | `area_boundary` | 跟随策略 follow、亮带内缘 inner_rim、膜峰 rim、外侧强度边缘 disk。具体取决于所选轮廓方法 |
| 采样区域 | `membrane_in_px`、`membrane_out_px`、`interior_gap_px` | 膜内宽、膜外宽、与内部的间隔，均为原图像素。默认各 1.5，允许 0–20，步长 0.5。内外宽不得同时为 0 |
| 计算资源 | `workers` | 单次任务的进程上限，默认沿用 `--max-workers`（默认 4，可指定 1–12）。同时提交多项任务时开销会叠加 |

`mode="full"` 表示从原图全跑。已有试跑时用 `guv_extend_trial`，传入 `project` 和新的 `request_id`。请求编号由客户端生成，同一组根目录、进程上限和参数重试时使用相同编号即可取回任务。任务描述和进度保存在 `%LOCALAPPDATA%\GUV Studio\Agent任务`，其中可能有原图相对名称。变更设置或重新分析时换用新编号。

任务状态包括 queued、running、cancelling、cancelled、succeeded、failed、interrupted。每隔几秒调用 `guv_job` 检查状态。`done` 和 `total` 是当前步骤进度，可能随阶段重置。后台任务独立于连接，只有成功后才会返回新的项目目录名。取消会等到计算到达可安全退出的位置。桌面程序打开新项目后可继续复核。正式确认、修改名单和删除数据不在本接口范围内。

### 查询中断时

1.53.1 起，进度文件读写使用短时互斥。查询失败时先保留任务号。若返回 `error.code="job_busy"`，按 `retry_after_ms` 等待后，用同一任务号调用 `guv_job`。当提交响应丢失时，可用同样的根目录、参数和 `request_id` 查询原任务。换用新的请求编号会启动新计算。不要将短暂的进度读取失败解释为任务终止。

## 接入 MCP 客户端

使用标准输入输出，进程命令为 `GUV Agent.exe` 绝对路径，默认参数为 `["mcp"]`。以下配置示例只读，请替换为实际路径。不会自动注册到任何客户端。

```json
{
  "mcpServers": {
    "guv-studio": {
      "command": "D:/Tools/GUV Studio/GUV Agent.exe",
      "args": ["--projects", "D:/Data/SharedProjects", "--only-project", "示例项目", "mcp"]
    }
  }
}
```

例如，只授权一个已保存的项目时可将参数设为 `["--projects","D:/Data/SharedProjects","--only-project","GUV待复核_示例","mcp"]`。项目名必须与磁盘上的文件夹名一致。

需要开放计算时，请由用户明确授权，另选专用项目目录，去掉所有 `--only-project` 项，在 `mcp` 前增加 `--inputs`、原图父目录和 `--allow-run`。本地程序不联网。客户端可能把返回的项目名、编号和数值提交给其所使用的服务，请按数据权限选择目录。当前实现支持 [MCP 初始化握手](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)、[标准输入输出传输](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) 与 [服务发现](https://modelcontextprotocol.io/specification/2026-07-28/server/discover)，提供 tools/list 和 tools/call。
