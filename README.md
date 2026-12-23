# PR 智能助手（PR Assistant）

面向研发团队的 GitHub Actions PR 智能助手（Python 3.9+，核心运行时零强制第三方依赖）。  
在 PR 创建或更新时自动同步变更摘要并执行 AI 初步代码审查，同时以**双轨解耦架构**守住研发效率与安全底线：

- **轨道一：安全门禁（`security-gate`）—— 必选强阻断**
  - 使用确定性静态安全工具（**Gitleaks 密钥扫描 + Semgrep 增量高危 SAST**），误报可控、不受提示词注入影响，且外部 Fork PR 无需任何密钥即可安全受控。
- **轨道二：AI 助手（`ai-assistant`）—— 非必选、永不阻断（Fail-Open）**
  - **PR 变更摘要自动同步**：通过固定占位标记（`<!-- pr-assistant:summary:start/end -->`）幂等更新，绝不覆盖开发者手写描述。
  - **AI 初步代码审查**：聚焦逻辑缺陷、边界条件与可维护性；发现疑似业务逻辑安全隐患时以 `⚠️ 安全复核提醒` 高亮提示人工复核，依然不阻断合并。
  - **不刷屏**：多次推送新提交时原位更新已有 Sticky 评论（`<!-- pr-assistant:review:v1 -->`）。
  - **大改动降噪与分片**：自动过滤锁文件、构建产物与二进制文件；超大 PR 自动按优先级截断分片。
  - **异常默认放行（Fail-Open）**：模型超时、限流、网关报错或 JSON 解析失败均恒定 `exit 0`，绝不阻塞合并。
  - **开放协议兼容**：支持任意 OpenAI 兼容接口（OpenAI / DeepSeek / 通义千问 / LiteLLM / OneAPI / 企业内部网关）。

---

## 其他仓库 3 步快速接入

业务仓库无需复制本项目的 Python 源码，只需在目标仓库完成以下 3 步：

### 第 1 步：添加双轨工作流文件

在目标仓库中新建以下两个文件：

#### 1) `.github/workflows/security-gate.yml`（安全门禁 · 强阻断）

```yaml
name: Security Gate

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

permissions:
  contents: read

concurrency:
  group: security-gate-${{ github.event.pull_request.number }}
  cancel-in-progress: true

jobs:
  security-gate:
    name: security-gate
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository with history
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Secret scanning with Gitleaks
        uses: gitleaks/gitleaks-action@v2
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Incremental SAST with Semgrep (ERROR blocks merge)
        run: |
          pip install --no-cache-dir semgrep
          semgrep scan \
            --config p/security-audit \
            --config p/owasp-top-ten \
            --severity ERROR \
            --baseline-commit "${{ github.event.pull_request.base.sha }}" \
            --error \
            --metrics=off
```

#### 2) `.github/workflows/ai-assistant.yml`（AI 助手 · 永不阻断）

```yaml
name: AI PR Assistant

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

permissions:
  contents: read
  pull-requests: write

concurrency:
  group: ai-assistant-${{ github.event.pull_request.number }}
  cancel-in-progress: true

jobs:
  ai-assistant:
    name: ai-assistant
    runs-on: ubuntu-latest
    steps:
      - name: Skip external fork PRs safely
        id: fork_check
        env:
          IS_FORK: ${{ github.event.pull_request.head.repo.fork }}
        run: |
          if [ "$IS_FORK" = "true" ]; then
            echo "skip=true" >> "$GITHUB_OUTPUT"
          else
            echo "skip=false" >> "$GITHUB_OUTPUT"
          fi

      - name: Checkout repository
        if: steps.fork_check.outputs.skip != 'true'
        uses: actions/checkout@v4

      - name: Set up Python
        if: steps.fork_check.outputs.skip != 'true'
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install pr-assistant
        if: steps.fork_check.outputs.skip != 'true'
        continue-on-error: true
        run: pip install --no-cache-dir "git+https://github.com/jinshanshan11/pr-assistant.git@main"

      - name: Run AI PR summary & review (Fail-Open)
        if: steps.fork_check.outputs.skip != 'true'
        continue-on-error: true
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          LLM_API_KEY: ${{ secrets.LLM_API_KEY }}
          LLM_BASE_URL: ${{ vars.LLM_BASE_URL || 'https://api.openai.com/v1' }}
          LLM_MODEL: ${{ vars.LLM_MODEL || 'gpt-4o-mini' }}
        run: pr-assistant --mode all --config .pr-assistant.yml
```

### 第 2 步：配置 Secrets 与 Variables

进入目标仓库（或整个 GitHub Organization）的 **Settings → Secrets and variables → Actions**：

| 类型 | 名称 | 说明 |
| :--- | :--- | :--- |
| **Secret** | `LLM_API_KEY` | 模型服务或内部网关的 API Key（必填） |
| **Variable** | `LLM_BASE_URL` | OpenAI 兼容接口地址，默认 `https://api.openai.com/v1` |
| **Variable** | `LLM_MODEL` | 模型名称（如 `gpt-4o-mini`、`deepseek-chat`、`qwen-plus` 等） |

> 注意：`LLM_BASE_URL` 和 `LLM_MODEL` 请填在 **Variables** 标签页，不要填错到 Secrets 标签页。

### 第 3 步：配置分支保护规则

在目标仓库的 **Settings → Rules / Branches** 中保护 `main`（或 `release/*`）：

1. 开启 **Require status checks to pass before merging**。
2. **仅勾选 `security-gate`** 作为必选状态检查。
3. **切勿勾选 `ai-assistant`**，保证 AI 审查永远不阻塞合并。
4. 建议开启 **Require a pull request before merging**（至少 1 名人工 Reviewer 批准）。

---

## 可选：自定义仓库配置（`.pr-assistant.yml`）

可在业务仓库根目录按需新增 `.pr-assistant.yml`（不添加则全部使用内置默认值）：

```yaml
language: zh-CN # zh-CN | en-US

features:
  summary:
    enabled: true
    skip_draft: true
  review:
    enabled: true
    skip_draft: true

ignore_paths:
  - "docs/generated/**"
  - "migrations/**"

limits:
  max_files: 60
  max_chunk_chars: 12000
  max_total_chars: 48000
  max_single_file_chars: 10000

llm:
  temperature: 0.2
  timeout_seconds: 45
  max_retries: 2
  max_output_tokens: 1800
```

---

## 本地调试与单元测试

```bash
# 运行全部单元测试
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 本地 Dry-Run 调试（不回写 GitHub）
GITHUB_TOKEN=... LLM_API_KEY=... LLM_BASE_URL=... LLM_MODEL=... \
  pr-assistant --repo owner/repo --pr 1 --dry-run
```
