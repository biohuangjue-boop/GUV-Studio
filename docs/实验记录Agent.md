# 实验记录与分析权限

本地实验记录版要求每次新分析引用已经提交的实验记录。图像导入和原图元数据检查可以先做，试跑、全段分析、预检、查看项目、复核与导出均需有效记录。原有的入选组统计确认仍需在复核页完成。

## 启动与填写

本机双击仓库内的 `启动实验记录版.command`。也可在仓库根目录执行 `.venv/bin/python -m guvstudio`。如需在另一台 Apple Silicon Mac 从源码安装，使用 Python 3.13 创建环境。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --require-hashes -r installer/macos/runtime.lock
.venv/bin/python -m guvstudio
```

1. 添加显微图像或图片序列，核对通道和像素标定。不同处理组的独立图片请分开添加。一个输入文件或一组连续图片对应一个分组，同一项目可有多份输入。
2. 点击「提交实验记录」，选择「选择 PDF 并自动识别」。每次都会从空白记录开始，向已配置的 API 发送提取的文字和表格。复核完成后自动切换到确认页面。旧草稿按 PDF 摘要和会话编号隔离，点击「恢复草稿」才会读取上一份。也可以选择离线入口并导入同一 PDF 的 JSON。
3. 原料表只登记身份与属性。修改类别后点击「更新类别」。每个实验组可多次点「加入原料」，从清单中选择任意多条原料。橙色提示需要核对的空值或格式问题。
4. 图片型 PDF 请先 OCR 或离线填写。不适用的必填项在页尾注明原因并清空对应值。原文与自动复核提示仅供人工核对。
5. 在「原文与待核对项」检查引文、存疑项和抽取警告。未提供引文的字段需要人工复核，程序不会判断实验事实是否正确。到「图像与分组」逐一关联输入与组名。
6. 点击「核对并提交」。程序重新计算缺项，验证数据类型、日期、单位、像素标定、列表和绑定，再保存正式 JSON。可以复制版本号用于脚本。回到主界面开始试跑或全跑。

## 多服务顺序

默认先调用 [DeepSeek Anthropic 兼容接口](https://api-docs.deepseek.com/guides/anthropic_api/)，再调用 [DeepSeek OpenAI 兼容接口](https://api-docs.deepseek.com/)。按以下顺序使用。

| 顺序 | 服务根地址 | 格式 | 默认模型 |
| --- | --- | --- | --- |
| 1 | https://api.deepseek.com/anthropic | anthropic | deepseek-flash |
| 2 | https://api.deepseek.com | openai | deepseek-flash |

源码版仅从仓库上一级目录读取精确名称 `key.txt`，文件不存在时使用 `DEEPSEEK_API_KEY`。忽略旧的 link 文件及其他密钥副本。可通过 `GUV_RECORD_MODEL` 切换默认模型。每次调用从首个服务开始，连接错误、HTTP 错误、空响应或无效 JSON 会尝试下一项，桌面提取单次超时 180 秒。两个默认地址使用同一账号，额度耗尽等问题可能同时影响它们。

需要额外服务时，按顺序设置环境变量 `GUV_RECORD_ENDPOINTS`。它替换整个默认列表。自定义服务必须使用 HTTPS，并在 `key_env` 中指定独立的密钥环境变量名称。下面最后一个地址是占位示例，使用前换成获准接收实验资料的实际服务。

```sh
export GUV_RECORD_ENDPOINTS='[
  {"url":"https://api.deepseek.com/anthropic","dialect":"anthropic"},
  {"url":"https://api.deepseek.com","dialect":"openai"},
  {"url":"https://gateway.example.org/v1","dialect":"openai","model":"your-model","key_env":"LAB_API_KEY"}
]'
.venv/bin/python -m guvstudio
```

如果所有服务都失败且未抽到字段，已有草稿保留并提示手填。部分成功时在待核对项中列出未完成的小节。当前采用标准库 HTTP 客户端，兼容 Anthropic Messages 和 OpenAI Chat Completions。

## JSON、来源及隐私

- 新保存的草稿和提交文件使用 v2。旧版 JSON 可直接导入，桌面编辑器直接编辑和保存 [v2 对象](../guvstudio/records/native.py)。旧版 CLI 路径只用于兼容旧记录，新版请使用桌面补录。
- `meta` 保存记录信息，`ingredients` 按编号登记原料。操作中的 `ingredient` 引用原料或中间产物，`n` 为用量，`unit` 为单位。未知量保留为 null，明确的零保留为 0。历史 `recorded_amounts` 导入时移入 `work_process.unassigned.inputs`，与已有过程完全相同的摘要用量不会再复制。
- `work_process` 依次记录脂质配制、Mix 配制、分装、乳化、离心和孵育。未标注层别时内外层共享一份脂质配方。Mix 的 inputs 是整批配方，分装的 tubes 各自引用 Mix 和另加的原料，不按管数推算用量。旧版配方备注仅在整行可明确解析时自动拆分，原文保留供核对。
- 成像和分析信息保存在 `imaging` 和 `analysis`。实际运行参数以项目 `分析参数.json` 为准。
- `origin` 记录来源文件名、页数和摘要。`sources` 区分手填和提取来源。`gaps` 为重算的缺项，`ambiguities`、`unverified` 和 `warnings` 供人工核对。人工确认覆盖本次整份记录。`not_applicable` 存放不适用原因。
- 已提交的 JSON 含 `status`、`confirmed_at` 和 `bindings`，按内容摘要作为版本号。修改后再次提交会生成新版本。输入标识根据原图路径、文件大小、修改时间、序列顺序和像素标定计算。移动、替换或修改原图后请重新核对提交。
- macOS 正式文件位于 `~/Library/Application Support/GUV Studio/实验记录/<版本号>.json`，草稿位于同级 `实验记录草稿`。Windows 使用 `%LOCALAPPDATA%\GUV Studio`。请单独备份记录库。完整 JSON 不自动放进分析目录，草稿也应导出到项目目录外。
- 项目只保存版本和输入引用。从试跑到正式统计都可追溯。默认 ZIP 排除实验记录、PDF 和备份。直接打开已交付的离线网页和 CSV 无需 Studio。应用内检查不能限制对已经存在的本地明文文件的读取。跨电脑在 Studio 内复核需要同一正式记录，重测还需校验原图。
- 已有旧项目可先导入对应原图，打开项目时选择补录。需要该项目的本机原图登记，无法验证时请使用原图新建项目。已关联的项目不能用另一份草稿覆盖。

## 命令行与 MCP

在仓库根目录使用项目环境。以下命令演示操作顺序，文件名和分组名请换成实际值。离线时将 `convert` 换为 `draft`。自动提取命令会直接发起服务请求。

```sh
source .venv/bin/activate
python -m guvstudio.records convert protocol.pdf -o draft.json
python -m guvstudio.records gaps draft.json
python -m guvstudio.records set draft.json 'groups[0].name=A'
python -m guvstudio.records show draft.json
python -m guvstudio.records submit draft.json --pdf protocol.pdf --input image.tif --group A --confirm
```

`gaps`、`exempt` 和 `set` 返回 2 表示尚有缺项，失败返回 1。列表索引从 0 开始。允许不适用的字段可使用 `exempt draft.json 字段路径 原因`。通过 `fields` 查看字段，`convert --only 成像 --into draft.json` 仅重抽指定小节，`--verify` 增加一次模型复核。多份图像按顺序重复传入 `--input` 与 `--group`。确认成功时打印 64 位版本号。补录旧项目使用 `attach 版本号 旧项目目录`。

[Agent 接口](Agent接口.md) 的 `guv_analyze` 必须传入 `record_id`。Python 和批处理通过每份 `Source` 的 `record_id` 传递相同版本。未提交或输入不匹配时不会发布分析项目。`guv_extend_trial` 和后续查询沿用原项目版本。MCP 只消费经用户确认的版本，不能代替用户确认。

## 如何判断提取改动有效

一个 PDF 上的错误用于定位问题。评估时分别记录模型原始输出、字段标准化后的值、原文核对后的值及用户手工修订，避免把人工修订算成自动提取成功。测试样本中的名称、文件名和数值不能作为生产代码的匹配条件。

- 每个小节使用相同的逐行字段归一化和证据核对入口。表格通过字段表中的 `table` 描述实体标识、表头别名、单位和允许的转置方向。
- 新增修复时检查不同实体名、表头顺序、单位位置、缺列、跨页、冲突和手工值保护。只修改某小节时不得影响其他小节。
- 用 `PYTHONPATH=tests .venv/bin/python -B -m unittest test_extraction_flow test_records` 运行离线回归。模拟模型响应只能证明处理逻辑符合样例预期。
- 评估真实模型需使用独立留出的已人工核对记录，固定模型与测试集，比较改动前后的正确字段数、误填数、漏填数及证据匹配情况。单份修复或合成测试结果不能当成总体准确率。

## 自主提取与本地评测

源码版先按上文安装基础环境，再使用 `uv pip install --python .venv/bin/python -r requirements-records.txt` 安装自主提取组件。运行中的桌面程序需要重启。依赖未安装时仍能分节提取。此扩展未加入打包安装器。

- 点击「自主提取」，确认接收服务后，pdfplumber 在本机读取正文、表格与页码。Claude Agent SDK 先获得正文、字段表和表格目录，通过只读工具自行请求当前 PDF 的一张或多张表。内置 Shell、文件和网页工具均不开放。没有可读文字时停止，部分页面不可读时给出提示。此次实现未自动调用 OCR。
- 这条路径使用第一个 Anthropic 兼容配置，默认模型为 DeepSeek。最多六个回合，整次限时 180 秒。若失败，保留旧草稿，用户可选择「分节提取」使用原有顺序回退。自主模式不自动更换服务商。
- 桌面端在本地合并结果并保护人工值。请核对重复条目、范围、日期、缺少证据的字段以及组名和原图绑定。证据由模型给出，仍需对照原件。提取不会提交记录。
- 命令行示例为 `.venv/bin/python -B -m guvstudio.records convert "记录.pdf" --sdk -o "草稿.json"`。分节提取可去掉 --sdk。

从 GUV-Studio 仓库根目录进行本地对照。测试文件和标注由于包含个人实验记录，保留在仓库上一级 records/agent-benchmark 下。脚本根据清单的文件名从仓库上一级的 records/inputs 读取（可用 --pdf-dir 指定其他目录），校验 SHA-256。每次运行都要使用新输出目录，避免覆盖旧结果。前三种输入依次为原生文字、网格 Markdown、SDK。compact 为精简版 SDK。评测会调用付费接口，评分脚本仅读本地文件。

```sh
export PYTHONPATH=.
B=../records/agent-benchmark
.venv/bin/python -B tools/record_bench.py "$B/gold.json" sdk "$B/new-sdk"
.venv/bin/python -B tools/score_records.py "$B" plain grid new-sdk
```

基准仅对标注事实打分。新增样本须在 gold.json 里提供来源文件名、哈希、分组和已核对的字段。评分时同一目标匹配到多个候选算未解决，组名额外记录忽略末尾英文行号的分数。未标注字段不计分，独立统计系统缺项和提示数量。不要将已参与开发的样本当作独立泛化验证集。

## 反向生成 Protocol 核对稿

点击「导出 Protocol」，选择新文件。选择「是」时，Claude Agent SDK 将结构化记录、缺项、疑点、警告和本地补充发给第一个 Anthropic 兼容接口。排除来源链接字段、图像绑定和 PDF 原件。Agent 自行撰写整篇 Markdown，程序直接保存原始响应，不拼接段落或修补数值。选择「否」只在本机按字段排版，不调用模型。关闭确认框取消导出。

命令行示例为 `.venv/bin/python -B -m guvstudio.records protocol 记录.json --sdk -o 核对稿.md`。同目录的 `核对稿.reverse.json` 保存模型输入、返回的 Markdown、模型与会话标识、校验结果及哈希。若服务失败不会自动改用模板。去掉 --sdk 可使用离线排版。导出不提交实验记录，不解锁分析。

脂质列表的可选 layer 字段只在有明确来源时标记 inner 或 outer。旧版明确标有 Inner layer 或 Outer layer 的备注在生成副本中保留层名。未区分时留空，不自动拆行。GUV 制备下的溶剂、体积、矿物油体积、振荡状态和溶解说明均为可选，振荡留空表示未知。

仓库上一级 `records/lipid-supplement.json` 为本机用户补充。对有脂质的记录，SDK 导出会将它作为单独的待核对信息，不回填 PDF 事实。该文件不存在时不添加补充。历史值冲突应先核实再手工更正。校验只检查部分表格与操作条目，不能保证语义和实验事实正确。

JSON 仅在本地保存，原有提交版本保持不变。没有添加局域网同步或监听服务。将来接入服务器时应独立确认接收地址、认证方式、上传范围与去重策略。


## 独立 API 回归

在仓库根目录设置 PYTHONPATH 为当前目录，运行 `python tools/native_bench.py 输入目录 新的输出目录`。每份文件独立调用，原始返回与最终结果分开保存。可用 `--ocr 目录` 提供同名的 txt 转录。测试资料必须保存在仓库外。使用 `python tools/score_native.py 输出目录 gold.json 分组基准.csv` 在提取结束后离线评分，分组 CSV 前四列依次为文件名前缀、组名、原料名和原文值，后面两列为历史结果。标注不会发给模型。
