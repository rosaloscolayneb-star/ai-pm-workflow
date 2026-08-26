# 第三方依赖

安装器在执行时从下列公开仓库下载固定提交，并仅选择 `ai-pm-workflow` 实际需要的能力。第三方内容继续受各上游仓库许可证约束。

| 项目 | 固定提交 | 使用范围 |
|---|---|---|
| [mattpocock/skills](https://github.com/mattpocock/skills) | `6654f6b60cd9d5be8b54c6fafe44346dabeb3b76` | 访谈、问卷、原型、解释、任务、实现、测试、诊断、评审与交接 |
| [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | `e353a508767c6d39f0e7698b084dbfc8699fffd3` | `ui-ux-pro-max` |
| [msitarzewski/agency-agents](https://github.com/msitarzewski/agency-agents) | `ebe9c99acb5c96f9468de368d8bead775387d1a7` | UX、产品、架构、QA、安全与设计系统评审角色 |

## 安装期兼容处理

- 移除 Codex 不支持的 Claude/Cursor 专属 frontmatter 字段；
- 把 UI UX Pro Max 的 Claude 插件路径改为目标设备上的实际安装路径；
- 把选定 Agency Markdown 角色转换成标准 `SKILL.md`，并生成 Codex 自定义 Agent TOML；
- 不安装 Matt `to-spec`，PRD 到 Feature Spec 始终使用本包的 `prd-to-spec`。

