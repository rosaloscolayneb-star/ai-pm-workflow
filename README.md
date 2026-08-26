# AI PM Workflow

面向非技术产品经理的 Codex / Cursor 工作流包。从需求分析、PRD、专业评审、体验设计、Feature Spec、研发交接到验收沉淀，由 `ai-pm-workflow` 统一判断阶段、可信基线、人工门禁和下一主动作。

## 一次安装

需要 Python 3 和网络连接。Codex 应已安装；Cursor 会兼容读取 `~/.codex/skills`。

```powershell
git clone https://github.com/rosaloscolayneb-star/ai-pm-workflow.git
python .\ai-pm-workflow\install.py
```

macOS / Linux：

```bash
git clone https://github.com/rosaloscolayneb-star/ai-pm-workflow.git
python3 ai-pm-workflow/install.py
```

安装完成后重启 Codex 或 Cursor，在项目中调用：

```text
$ai-pm-workflow 读取当前项目材料，判断阶段、门禁和一个下一主动作。
```

## 安装内容

- 7 个本仓库维护的 AI 产品经理 Skills；
- 13 个工作流实际使用的 Matt Pocock Skills；
- UI UX Pro Max；
- 6 个 Agency 评审角色，安装为 Codex/Cursor 共用 Skill，并为 Codex 同时生成自定义 Agent TOML；
- 多窗口项目初始化脚本，不创建 Hooks、自动锁或后台调度器。

第三方依赖固定到已经验证的提交，来源与转换方式见 [THIRD_PARTY.md](THIRD_PARTY.md)。安装器会从原仓库下载第三方内容，本仓库不直接再分发其源码。

## 安全行为

- 默认发现任何同名目标就停止，不覆盖已有技能；
- `--dry-run` 只下载和验证，不安装；
- 明确使用 `--force` 时，先备份旧目标再替换；
- 安装前在临时目录组装并验证全部 Skill。

```powershell
python .\install.py --dry-run
python .\install.py --force
```

## 初始化多窗口项目

进入目标项目后运行：

```powershell
python "$HOME/.codex/skills/ai-pm-workflow/scripts/init_project_workflow.py" "."
```

脚本只创建缺失的 `workflow/` 模板和阶段产物目录，不覆盖已有项目文件。初始化结果仍需由主控窗口依据真实材料填写。

## 目录

```text
skills/                 本仓库维护的 Skills
install.py              跨平台安装器
THIRD_PARTY.md          第三方来源与固定版本
```

