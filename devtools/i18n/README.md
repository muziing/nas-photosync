# 文档增量翻译 POC（`devtools/i18n/`）

本目录是“术语表 + 翻译记忆（TM）+ 百炼 Qwen-MT 机器翻译初稿（默认）+ DeepL（备选）+ 自动检查”的
低成本文档多语言方案最小可用 POC。它只依赖 Python 标准库与项目已有的 PyYAML，不随 sdist/wheel
分发。当前阶段暂不做 AI 审校。

## 工作方式

1. `devtools/i18n/markdown_i18n.py` 按行/结构提取中文自然语言片段，保留标题前缀、列表/引用前缀、
   表格竖线与行尾换行；只把含中文的片段送翻译。围栏代码块保留代码本体与缩进，但会提取中文注释
   （如 `bash`/`yaml`/`powershell` 等支持 `#` 注释的语言）、`text` 围栏自然语言行，以及代码中
   `[选项]`、`'替换为随机长主题'` 这类占位符中文短语。渲染英文镜像后，仅把指向存在英文镜像
   （或本批计划生成英文镜像）的相对 `.md` 链接改写为 `.en.md`，保留 `#anchor`，跳过 `docs/dev/`
   等无英文镜像链接、外链、绝对路径、围栏代码块与行内代码中的假链接。
2. `devtools/i18n/tokens.py` 把 URL、Markdown 标记、XML 敏感字符、字面输出示例与代码语法字符替换为
   `<x id="N"/>` 标签；链接标签与占位符式行内代码中的中文仍会送翻译，返回后校验标签完整再恢复。
   字面运行输出示例（例如 `上传超时（N 秒）`）不含占位符线索时原样保留，不随文档翻译。Qwen-MT
   默认走原生术语干预：`translation_options.terms` 只发送本批次命中的术语，占位标签只保护结构；
   DeepL 备选则把命中的术语也替换为占位标签，译文返回后再恢复为目标术语。
3. `devtools/i18n/translation_memory.py` 以“源语言 + 目标语言 + 源文本”哈希缓存最终译文，并记录
   术语表指纹与 provider；修改中文时只重译变化的行/片段，修改术语表时自动让旧译文失效。语言键统一为
   `zh`/`en`，DeepL 与 Qwen-MT 共享同一份缓存。
4. `devtools/i18n/qwenmt_client.py`（默认）调用百炼 DashScope OpenAI 兼容接口
   `POST /chat/completions`，默认模型 `qwen-mt-flash`，把源/目标语言、命中的术语与可选英文领域提示
   放入非标准参数 `translation_options`；多行文本打包为单条 user message，按 `MAX_BATCH_ITEMS=16`
   与 `MAX_BATCH_CHARS=2500` 分批，返回行数不一致时逐条回退重译；默认最小请求间隔 1.0 秒（对应
   RPM 60），429/5xx/网络错误按 `Retry-After` 或指数退避重试。Key 只从环境变量
   `DASHSCOPE_API_KEY` 读取，基地址可用 `DASHSCOPE_BASE_URL` 或 `--endpoint` 覆盖。
5. `devtools/i18n/deepl_client.py`（备选，`--provider deepl`）调用 `POST /v2/translate`，按 DeepL
   的 128 KiB 请求限制自动分批，429/5xx 指数退避重试，456（配额耗尽）快速失败；Key 只从环境变量
   `DEEPL_API_KEY` 读取，按 Key 是否以 `:fx` 结尾自动选择端点，也可用 `DEEPL_API_URL` 覆盖。
6. `devtools/i18n/translate_docs.py` 生成同目录 `*.en.md` 镜像，支持 `--dry-run`、`--check`、
   `--refresh`、`--max-chars` 与 provider/模型/领域提示/请求间隔参数。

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

## DeepL 备选 API 免费额度与 Key

- 旧版 **DeepL API Free** 官方帮助页写明每月 50 万字符免费，Key 以 `:fx` 结尾，端点
  `https://api-free.deepl.com`；该帮助页同时标注旧 Free 套餐已不可新购。
- 当前官网面向新用户提供 **DeepL API Developer** 免费额度（帮助页写总计 100 万字符，不按月重置），
  端点 `https://api.deepl.com`；注册入口：
  <https://www.deepl.com/en/signup?cta=checkout&is_api=true&productId=api-developer>。
- 以 <https://www.deepl.com/your-account/keys> 控制台显示的 Key 与套餐为准。脚本会按 Key 是否以
  `:fx` 结尾自动选择端点，也可用 `--endpoint` 或 `DEEPL_API_URL` 显式覆盖。
- Key 只放在当前终端环境变量中，不要写入仓库、`.env` 提交或命令行历史：

```bash
export DEEPL_API_KEY='你的Key'
```

## 使用命令

```bash
# 干跑：默认 Qwen-MT，只统计片段、缓存命中与待翻译字符数，不读 Key、不联网、不写文件
uv run python devtools/i18n/translate_docs.py --dry-run docs/dev/README.md

# 真实翻译（默认 qwen-mt-flash；受 --max-chars 默认 50000 字符保护，0 表示不限制）
uv run python devtools/i18n/translate_docs.py docs/dev/README.md

# 切换模型或关闭领域提示
uv run python devtools/i18n/translate_docs.py --model qwen-mt-plus --domain-hint "" docs/dev/README.md

# 二次运行应命中缓存、不发起请求
uv run python devtools/i18n/translate_docs.py docs/dev/README.md

# 检查英文镜像是否与缓存渲染结果一致（不联网，可作为后续 CI 门禁雏形）
uv run python devtools/i18n/translate_docs.py --check docs/dev/README.md

# 强制忽略缓存重译
uv run python devtools/i18n/translate_docs.py --refresh docs/dev/README.md

# DeepL 备选路径
uv run python devtools/i18n/translate_docs.py --provider deepl docs/dev/README.md
```

默认语言为 `--source-lang zh --target-lang en`（也接受 `Chinese`、`English`、`EN-US` 等别名）。
术语表默认读取 `docs/i18n/glossary.zh-en.yaml`，翻译记忆默认写入
`docs/i18n/tm/zh-en.json`（两者都可用 `--glossary` / `--cache` 覆盖）。

## 当前 POC 边界

- 当前阶段暂不做 AI 审校：译文是机器翻译初稿，仍需人工审核。审校后的定稿若要进入缓存，需要同步
  修改缓存条目或后续增加“人工覆盖层/TMX 导入”，否则 `--refresh` 会覆盖镜像。
- Qwen-MT 只向每批次发送命中的术语，未命中的术语不会传入；领域提示只支持英文。多行打包返回行数
  不一致时逐条回退重译，会增加请求数和 Token 用量。
- 暂不处理超长段落的上下文、脚注与跨行链接；链接标签与代码占位符翻译覆盖现有 `docs/user/`
  约定，但行内代码中的字面运行输出示例（如 `上传超时（N 秒）`）按现状保留中文，不强行翻译。
  代码块注释翻译目前按 `#` 注释语言与 `text` 围栏处理，其他注释语法需按需扩展。
- 建议先从一篇 `docs/dev/` 高价值文档验证质量与成本，再决定是否推广到全量开发文档并接入
  pre-commit/CI。
