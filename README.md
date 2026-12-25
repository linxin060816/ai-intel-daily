# AI 每日情报系统（GitHub Actions 免费版）

每天北京时间 **08:03** 自动采集过去 24 小时值得关注的 AI 新闻、开源项目和模型更新，
按热度与实用价值打分分类，原始链接全部保留；Muse 每天 08:12 左右读取结果，
整理成中文早报推送到专属空间「AI 情报早报」。

## 架构

```
GitHub Actions（免费定时器+采集器）          Muse（编辑+推送）
  cron UTC 00:03 = 北京时间 08:03     →     每天约 08:12 读取 data/latest.json
  scripts/collect.py 零依赖采集        →     翻译/分类/点评，剔除灌水条目
  提交 data/ + reports/*-raw.md       →     更新「AI 情报早报」空间并在聊天推送
```

为什么分两层：GitHub Actions 擅长免费定时抓取，但没有免费的中文编辑模型
（GitHub Models 已于 2026-07-30 停服）；Muse 擅长编辑判断，但需要一个稳定的数据源。
GitHub 仓库同时是历史存档，每天一期 JSON + 原始清单，永不丢。

在 GitHub 仓库接通之前，Muse 会在本地用同一份 `scripts/collect.py` 兜底采集，
所以早报从明天起就能出，不等仓库。

## 数据源（全部公开免费，零付费 Key）

| 类别 | 来源 | 热度信号 |
|---|---|---|
| AI 新闻 | OpenAI / DeepMind / Google AI / NVIDIA / Hugging Face 官方 RSS、TechCrunch、The Verge、量子位、Hacker News | HN points + 评论数、来源权威 |
| 开源项目 | GitHub Search API（过去 24 小时新建） | stars / forks（自动过滤刷星与成人 SEO 仓库） |
| 模型更新 | Hugging Face API（过去 24 小时更新） | likes / 下载量（累计值已降权，过滤灌水微调） |

评分：热度分看真实互动指标，实用分看开源/API/Agent/工具/免费/本地等关键词与来源权威，
综合分 = 热度×0.55 + 实用×0.45。分数只是初筛，中文版由 Muse 再做编辑判断。

## 部署（接通 GitHub 后三步）

1. 在 Muse 里连接 GitHub，并授权目标仓库（建议新建公开仓库 `ai-intel-daily`，
   公开仓库 Actions 免费不限量；私有仓库每月有免费额度，本系统每天只跑约 1 分钟也够）。
2. 把本目录全部文件推到仓库默认分支（`.github/workflows/ai-daily.yml` 必须在默认分支，
   定时任务才生效）。
3. 到仓库 Actions 页面手动点一次 **Run workflow** 验证，看到 `data/latest.json` 被提交即成功。

不需要配置任何 Secret：工作流只用内置 `GITHUB_TOKEN` 提高 GitHub Search 限额并提交结果。

## 已知限制（先说清）

- GitHub 定时任务在高负载时可能延迟、极端情况会被丢弃；已错开整点到 08:03 降低概率，
  Muse 侧 08:12 读不到新数据时会本地补采，不会开天窗。
- 公开仓库连续 60 天无活动，GitHub 会自动停用定时工作流；本系统每天提交报告，
  一般不会触发，真停了到 Actions 页面点 Enable 即可。
- 官方博客在节假日（如圣诞）常无更新，早报会如实标注「本期无官方发布」，不凑数。
