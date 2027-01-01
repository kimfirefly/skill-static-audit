# skill-static-audit

一个离线、零第三方依赖的 Skill 目录静态审计工具。仅使用 Python 标准库（Python 3.10+），检查目录结构、YAML frontmatter 元数据、本地引用、本机绝对路径残留、常见密钥形态以及 Python/JSON 语法。工具不会调用真实大模型，也不会执行被审计 skill 中的任何脚本。

## 功能与检查规则表

每条检查结果都有稳定的规则 ID 和默认级别（`error` 或 `warning`）。

| 规则 ID | 默认级别 | 触发条件 |
|---|---|---|
| `SKILL_MD_MISSING` | error | 被审计 skill 目录下不存在名为 `SKILL.md` 的常规文件。 |
| `FRONTMATTER_INVALID` | error | `SKILL.md` 未以 `---` 行开头、缺少闭合的 `---` 行，或 frontmatter 块内出现无法解析的非缩进非注释行。 |
| `NAME_MISSING` | error | frontmatter 缺少 `name` 字段，或去引号/去首尾空白后为空。 |
| `NAME_DIR_MISMATCH` | error | frontmatter 的 `name` 与 skill 目录名不完全一致。 |
| `NAME_FORMAT` | warning | frontmatter 的 `name` 超过 64 个字符，或不符合 kebab-case（`^[a-z0-9]+(?:-[a-z0-9]+)*$`）。 |
| `DESCRIPTION_MISSING` | error | frontmatter 缺少 `description` 字段，或其值为空/纯空白。 |
| `LOCAL_REF_MISSING` | error | `SKILL.md` 中识别出的本地相对引用，相对 skill 目录解析后在文件系统中不存在。 |
| `ABSOLUTE_LOCAL_PATH` | error | `SKILL.md` 中出现 Windows 盘符路径、Windows UNC 共享路径前缀，或 POSIX 用户目录路径（`/Users/...`、`/home/...`）。 |
| `SECRET_LITERAL` | error | skill 内文本文件命中内置密钥模式：`sk-` 或 `sk-proj-` 加 20 位以上字母数字尾缀的 key、GitHub token（`ghp_`、`gho_`、`ghu_`、`ghs_`、`ghr_` 加 20 位以上字母数字尾缀）、AWS Access Key ID（`AKIA` 加 16 位大写字母数字）、PEM 私钥头。 |
| `PYTHON_SYNTAX` | error | skill 内的 `.py` 文件未通过内存内 `compile()` 语法检查（不写 pyc 字节码、不执行代码）。 |
| `JSON_SYNTAX` | error | skill 内的 `.json` 文件未通过 `json.loads()` 解析。 |

### 检查口径细节

- **Frontmatter 解析**：纯标准库实现，支持顶层 `key: value` 标量（可带单/双引号）以及 `|` / `>` 块标量；不是完整 YAML 解析器（不支持锚点、标签、flow mapping）。接受带或不带 BOM 的 UTF-8 文件，以及 LF 或 CRLF 行尾。
- **本地引用识别**：检查 `SKILL.md` 中的 Markdown 链接/图片目标 `[label](target)`，以及裸露的 `references/...`、`scripts/...` 路径片段（支持中文等非 ASCII 文件名字符）。跳过带协议 scheme（如 `https:`、`mailto:`）、`#fragment` 锚点以及以 `/` 或 `\` 开头的根绝对目标；剥离查询串与片段并解码百分号编码；最终用 `Path.exists()` 判断存在性。
- **密钥不回显**：`SECRET_LITERAL` 结果绝不输出匹配到的密钥原文，消息里只包含模式标签和匹配内容 SHA-256 摘要的前 12 位十六进制指纹，便于关联去重。文本扫描跳过常见二进制/媒体/压缩包扩展名、大于 2 MiB 的文件、前 8 KiB 含 NUL 字节的文件，以及名为 `.git`、`__pycache__`、`node_modules`、`.venv`、`venv` 的目录。

## CLI 用法

在本仓库目录中直接运行，无需安装：

```bash
# 直接审计一个或多个 skill 目录
python skill_static_audit.py ./skills/my-skill ./skills/other-skill

# 审计父目录下所有非隐藏的下一级子目录
python skill_static_audit.py --scan ./skills

# 严格模式：warning 也视为失败
python skill_static_audit.py --strict ./skills/my-skill

# 仅在 stdout 输出 JSON（固定 UTF-8 编码）
python skill_static_audit.py --scan --json ./skills
```

参数说明：

- `paths`（位置参数，至少一个）：默认每个路径视为一个 skill 目录；指定 `--scan` 时视为父目录。
- `--scan`：审计每个输入父目录下所有非隐藏的下一级子目录（缺少 `SKILL.md` 的子目录也会被审计并报告 `SKILL_MD_MISSING`）。解析后路径重复的 skill 会去重。若父目录下没有可审计的子目录，按输入错误返回退出码 2。
- `--strict`：存在 warning（即使无 error）也以退出码 1 结束。
- `--json`：stdout 只输出一个 JSON 文档；stdout 与 stderr 会显式设为 UTF-8，保证在 Windows 不同区域编码下含非 ASCII 路径的输出也能被 `json.loads` 正常解析。

## 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 审计完成，无 `error`（开启 `--strict` 时也要求无 `warning`），且无输入错误。 |
| `1` | 审计完成，至少发现 1 个 `error`（开启 `--strict` 时任意 finding 均触发）。 |
| `2` | 输入/用法错误：输入路径不存在、不是目录、`--scan` 未找到子目录，或命令行参数不合法。使用 `--json` 时，路径类输入错误同时写入 stdout JSON 的 `input_errors` 字段。 |

## `--json` 输出结构

顶层字段：

- `ok`（bool）：综合当前 `--strict` 设置与输入有效性得出的整体是否通过。
- `strict`（bool）：是否开启 `--strict`。
- `summary`（object）：
  - `skills`（int）、`findings`（int）、`errors`（int）、`warnings`（int）
  - `by_rule`（object）：规则 ID 到命中次数的映射（按键名排序）。
- `input_errors`（string 数组）：输入路径错误列表（正常情况为空数组）。
- `skills`（object 数组）：每个 skill 的结果对象：
  - `path`（string）：skill 目录解析后的绝对路径。
  - `dir_name`（string）：skill 目录名。
  - `name`（string | null）：解析出的 frontmatter `name`，未解析到则为 `null`。
  - `ok`（bool）：按当前 `--strict` 口径，该 skill 是否有导致失败的 finding。
  - `findings`（object 数组），每项字段固定为：
    - `rule_id`（string）
    - `severity`（string：`"error"` 或 `"warning"`）
    - `file`（string）：相对 skill 目录的文件路径（入口检查为 `SKILL.md`）。
    - `line`（int | null）：1 起始的行号，无对应行时为 `null`。
    - `message`（string）：说明文字，绝不包含匹配到的密钥明文。

示例结构（路径仅为示意）：

```json
{
  "ok": true,
  "strict": false,
  "summary": {
    "skills": 1,
    "findings": 0,
    "errors": 0,
    "warnings": 0,
    "by_rule": {}
  },
  "input_errors": [],
  "skills": [
    {
      "path": "/abs/path/to/my-skill",
      "dir_name": "my-skill",
      "name": "my-skill",
      "ok": true,
      "findings": []
    }
  ]
}
```

## 测试命令

所有测试夹具都在运行期动态生成到 `tempfile.TemporaryDirectory()` 中，不联网、不读取真实凭据、不需要第三方包，测试过程 0 skipped。

```bash
python -B -m unittest discover -s tests -v
```

## 持续集成（CI）

仓库附带可直接使用的 GitHub Actions 模板 `ci/test.yml`（最小权限 `permissions: contents: read`，Python 3.10–3.13 矩阵跑离线 unittest）。把它复制到目标仓库的 `.github/workflows/` 下即可启用：

```bash
mkdir -p .github/workflows
cp ci/test.yml .github/workflows/test.yml
```

## 测试口径与已知边界（Testing scope & limitations）

- **仅做静态文本与结构检查**：不调用真实 LLM 或 agent 运行时，不运行 shell 命令，不执行被审计 skill 里的任何 Python 代码；`compile()` 只作为内存语法解析器使用。
- **未随附任何第三方 skill 样本**：仓库只包含审计脚本本身和测试时临时生成的合成 fixture。
- **不是完整的 YAML 或 Markdown 校验器**：frontmatter 仅支持上文所述的顶层标量与块标量子集，不解析嵌套映射、锚点或 flow 集合；引用提取使用定向正则而非完整 CommonMark AST，且只验证目标路径存在，不验证目标文件内容质量或安全性；指向 skill 根目录之外但确实存在的相对引用不会被单独判为越界错误。
- **基于模式的密钥检测**：只能覆盖内置的常见 token 格式，无法保证识别所有自定义密钥格式；高安全发布门禁建议配合专业密钥扫描工具一起使用。
- **绝对路径检查的覆盖面**：`ABSOLUTE_LOCAL_PATH` 只针对 `SKILL.md` 中的盘符、UNC 和用户目录前缀，不会把所有 POSIX 绝对路径（如 `/usr/bin/env` 解释器行或系统配置路径）一概判错。
- **不包含 ZIP 包审计**：本工具审计磁盘上已解包展开的 skill 目录，不打开、不解压也不校验 ZIP 压缩包。

## 许可证

MIT，详见 [LICENSE](LICENSE)。
