# 文档增量翻译（`devtools/i18n/`）

本目录是“术语表 + 标准 PO 翻译记忆（TM）+ 百炼 Qwen-MT 机器翻译初稿 + 自动检查”的
低成本文档多语言方案，不随 sdist/wheel 分发。当前阶段暂不做 AI 审校，译文作为机器翻译
初稿，可由人工在 PO 中审校定稿。

## 工作方式

1. `devtools/i18n/markdown_i18n.py` 按行/结构提取中文自然语言片段，保留标题前缀、列表/引用前缀、
   表格竖线与行尾换行；只把含中文的片段送翻译。围栏代码块保留代码本体与缩进，但会提取中文注释
   （如 `bash`/`yaml`/`powershell` 等支持 `#` 注释的语言）、`text` 围栏自然语言行，以及代码中
   `[选项]`、`'替换为随机长主题'` 这类占位符中文短语。普通段落与列表项的软换行续行先合并为一个
   片段再翻译，避免句子、行内代码在换行处被拆断。`text` 围栏按连续两个以上空白拆成多列单元格
   分别翻译，分隔空白原样保留；渲染后对同块内单元格数一致的多列行按源列起点重新对齐，单列行与
   多段流程图不强行重排，并移除整篇行尾多余空格与制表符。渲染英文镜像后，仅把指向存在英文镜像
   （或本批计划生成英文镜像）的相对 `.md` 链接改写为 `.en.md`，保留 `#anchor`，跳过外链、绝对
   路径、围栏代码块与行内代码中的假链接。
2. `devtools/i18n/tokens.py` 把 URL、Markdown 标记、XML 敏感字符、字面输出示例与代码语法字符替换为
   `<x id="N"/>` 标签；链接标签、占位符式行内代码以及 `<挂载点>` 这类带中文描述的尖括号占位符
   内部中文仍会送翻译，返回后校验标签完整再恢复。
   英文目标在恢复占位标签前会先把译文中的中文标点（顿号、全角句读、全角括号与中文引号、范围号等）
   规范为英文标点与空格，因此受保护的行内代码、链接目标与字面示例中的中文标点保持原样。字面运行
   输出示例（例如 `上传超时（N 秒）`）不含占位符线索时原样保留，不随文档翻译。术语由 Qwen-MT
   原生 `translation_options.terms` 干预：只发送本批次命中的术语，占位标签只保护结构。
3. `devtools/i18n/translation_memory.py` 使用标准 gettext PO 文件保存翻译记忆（默认
   `docs/i18n/tm/zh-en.po`，由 Babel 读写），可直接用 Poedit、Weblate 等标准本地化工具打开和审校。
   每个条目以源文本为 `msgid`、最终译文为 `msgstr`，提取注释记录 `provider:` 与
   `glossary-sig:`；术语签名为该片段实际命中的术语集合哈希，修改术语表时只让命中集合变化的条目
   失效，不再整表全量失效。带 `#, reviewed` 标记的人工定稿条目不会被普通重译或 `--refresh`
   覆盖；带 `#, fuzzy` 标记的条目视为待审校草稿并按未命中处理。保存时使用先写临时文件再原子替换。
4. `devtools/i18n/qwenmt_client.py` 调用百炼 DashScope OpenAI 兼容接口
   `POST /chat/completions`，默认模型 `qwen-mt-flash`，把源/目标语言、命中的术语与可选英文领域提示
   放入非标准参数 `translation_options`；多行文本打包为单条 user message，按 `MAX_BATCH_ITEMS=16`
   与 `MAX_BATCH_CHARS=2500` 分批，返回行数不一致时逐条回退重译；占位标签丢失时先单独重译一次，
   仍失败则拆成更小的安全片段逐块翻译并校验标签，避免超长复杂段落中断整批任务；默认最小请求间隔
   1.0 秒（对应 RPM 60），429/5xx/网络错误按 `Retry-After` 或指数退避重试。翻译中途失败时也会把
   已成功写入内存的翻译记忆落盘，避免重复消耗。Key 只从环境变量 `DASHSCOPE_API_KEY` 读取，
   基地址可用 `DASHSCOPE_BASE_URL` 或 `--endpoint` 覆盖。
5. `devtools/i18n/translate_docs.py` 生成同目录 `*.en.md` 镜像，支持 `--all`（选择 `docs/dev/`
   下全部中文文档，排除 `archive/` 与 `.en.md`）、`--dry-run`、`--check`、`--refresh`、
   `--max-chars` 与模型/领域提示/请求间隔参数。`--check --all` 不联网，作为 pre-commit/CI 门禁检查
   开发文档英文镜像是否与 PO 渲染结果一致。

## Qwen-MT API 免费额度与 Key

- 默认 `qwen-mt-flash`（北京地域）按 Token 计费：输入 ¥0.7/百万 Token、输出 ¥1.95/百万 Token；
  免费额度为每个模型 100 万 Token，有效期 90 天；不同模型是否提供免费额度、剩余额度与到期时间
  请以百炼控制台或 `bl benefit free-tier` 的当前查询结果为准。**无需额外订阅**，按量付费即可，
  额度或模型变更后请重新核对。
- 北京地域 `qwen-mt-flash` 限流为 RPM 60 / TPM 35,000；单次请求输入上限 8192 Token、输出上限
  8192 Token、上下文上限 16384 Token，只接受单轮单条 user message。脚本通过多行打包、保守的字符
  分批与默认 1 秒最小请求间隔控制消耗；若模型合并/拆分换行导致返回行数不一致，会自动逐条回退，
  此时请求数与 Token 消耗会增加。
- `--model` 可切换 `qwen-mt-plus` / `qwen-mt-flash` / `qwen-mt-lite`；`--domain-hint` 只接受英文，
  传空字符串表示不发送领域提示。
- Key 只放在当前终端环境变量中，不要写入仓库、`.env` 提交或命令行历史：

```bash
export DASHSCOPE_API_KEY='sk-你的百炼Key'
```

可选覆盖基地址（业务空间专属域名或测试假服务）：

```bash
export DASHSCOPE_BASE_URL='https://dashscope.aliyuncs.com/compatible-mode/v1'
```

## 使用命令

```bash
# 干跑：只统计片段、翻译记忆命中与待翻译字符数，不读 Key、不联网、不写文件
uv run python devtools/i18n/translate_docs.py --dry-run docs/dev/README.md

# 真实翻译单篇文档（默认 qwen-mt-flash；受 --max-chars 默认 50000 字符保护）
uv run python devtools/i18n/translate_docs.py docs/dev/README.md

# 批量更新 docs/dev 下全部中文文档的英文镜像
uv run python devtools/i18n/translate_docs.py --all

# 切换模型或关闭领域提示
uv run python devtools/i18n/translate_docs.py --model qwen-mt-plus --domain-hint "" docs/dev/README.md

# 二次运行应命中 PO 翻译记忆、不发起请求
uv run python devtools/i18n/translate_docs.py --all

# 离线检查全部开发文档英文镜像（pre-commit/CI 使用，不读取 API Key）
uv run python devtools/i18n/translate_docs.py --check --all

# 重译机器译文，保留 reviewed 人工定稿条目
uv run python devtools/i18n/translate_docs.py --refresh --all
```

默认语言为 `--source-lang zh --target-lang en`（也接受 `Chinese`、`English`、`EN-US` 等别名）。
术语表默认读取 `docs/i18n/glossary.zh-en.yaml`，翻译记忆默认读写
`docs/i18n/tm/zh-en.po`（两者都可用 `--glossary` / `--cache` 覆盖）。

## 人工审校

- 在 PO 中直接修改 `msgstr` 并给该条目加上 `#, reviewed` 标记（如 `#, reviewed` 行），即可让人工
  定稿优先于机器译文；`--refresh` 不会重新发送这些条目，机器写入也不会覆盖它们。
- 需要重新机器翻译某条草稿时，可移除 `reviewed` 标记或添加 `#, fuzzy` 标记后重跑 `translate_docs.py`。
- PO 文件是标准 gettext 格式，可由 Poedit/Weblate 等工具审校；`msgid` 变更（源文修改）会产生新条目。

## 当前边界

- 当前阶段暂不做 AI 自动审校：译文是机器翻译初稿，仍需人工审核；人工审校通过 PO 的 `reviewed`
  标记固定。
- Qwen-MT 只向每批次发送命中的术语，未命中的术语不会传入；领域提示只支持英文。多行打包返回行数
  不一致时逐条回退重译，会增加请求数和 Token 用量。
- 暂不处理超长段落的上下文、脚注与跨行链接；链接标签与代码占位符翻译覆盖现有 `docs/user/` 与
  `docs/dev/` 约定，但行内代码中的字面运行输出示例（如 `上传超时（N 秒）`）按现状保留中文，
  不强行翻译。代码块注释翻译目前按 `#` 注释语言与 `text` 围栏处理，其他注释语法需按需扩展。
