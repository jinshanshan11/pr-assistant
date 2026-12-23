# PR 智能助手（PR Assistant）

面向研发团队的 CI/CD PR 智能助手（Python 实现），基于 **双轨解耦架构**：

1. **轨道一：安全门禁（`security-gate`）—— 必选强阻断**
   - 采用确定性静态安全工具（**Gitleaks 密钥扫描 + Semgrep 增量高危 SAST**），不依赖大模型，误报可控、不受提示词注入影响，且外部 Fork PR 无需密钥即可安全受控。
2. **轨道二：AI 助手（`ai-assistant`）—— 非必选、永不阻断（Fail-Open）**
   - 在 PR 创建/更新时自动生成并幂等同步变更描述（保护开发者手写内容）。
   - 执行 AI 初步代码审查（聚焦逻辑缺陷、边界条件、可维护性），并在发现疑似业务逻辑安全隐患时以 `[安全复核提醒]` 高亮提示人工复核。
   - **异常默认放行**：超时、限流、网关故障或返回格式解析失败均恒定返回退出码 `0`，绝不让流水线变红。

---

## 快速接入指南

### 1. 配置仓库 Secrets 与 Variables

在 GitHub 仓库的 **Settings → Secrets and variables → Actions** 中配置：

- **Secrets**：
  - `LLM_API_KEY`：模型接口或企业内部网关的 API Key。
- **Variables**（可选，未配置时使用默认值）：
  - `LLM_BASE_URL`：兼容 OpenAI 协议的接口地址（如 `https://api.openai.com/v1` 或企业 LiteLLM / OneAPI / vLLM 网关）。
  - `LLM_MODEL`：默认模型名（如 `gpt-4o-mini`、`deepseek-chat`、`qwen-plus` 等）。

### 2. 配置分支保护规则（Branch Protection / Rulesets）

保护 `main`（或 `release/*`）分支时：

1. 开启 **Require status checks to pass before merging**。
2. **仅勾选 `security-gate`** 作为必选状态检查。
3. **切勿勾选 `ai-assistant`**，确保 AI 审查永不阻塞合并。
4. 建议开启 **Require a pull request before merging**（至少 1 名人工 Reviewer 批准）。

### 3. 自定义仓库配置（`.pr-assistant.yml`）

可在仓库根目录调整 `.pr-assistant.yml` 控制输出语言（默认 `zh-CN`）、功能开关、忽略路径与上下文长度预算。

---

## 本地开发与测试

本项目核心运行时**零强制第三方依赖**（仅依赖 Python 3.9+ 标准库；若安装 `PyYAML` 会自动优先使用）。

```bash
# 运行全部单元测试（使用内置 unittest 或 pytest 均可）
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 若已安装 pytest
pytest -v
```
