# 上海保租房换房作战台 · GitHub Actions 定时采集

每小时（北京时间约 :07，GitHub 免费 runner 可能排队 1–10 分钟）由 GitHub Actions 运行
`lease_collector.py --once --smart --comments-fast --photos --workers 4`，
从租凭站与随申办抓取实时余量/预告，生成静态数据并通过 GitHub Pages 发布。

## 产物地址

- 数据：`https://twthblzhm.github.io/sh-rent-radar/data/latest_snapshot.json`、`extras.json`、`delta_prev.json`、`photo_index.json`
- 图片：`https://twthblzhm.github.io/sh-rent-radar/data/photos/<fileId>.jpg`
- 站点镜像：`https://twthblzhm.github.io/sh-rent-radar/`（整站独立可开，同源读数据）

原 WorkBuddy 分享链接 `https://sh-rent-radar.app.workbuddy.host/?sharecode=54I7FOAJ6P` 仍可用：
页面已改为优先读取上述 Pages 数据（失败才退回同目录旧数据），所以只要 Actions 在跑，不需要本机开机。

## 运行所需 Secrets（Settings → Secrets and variables → Actions）

| Secret | 说明 |
|---|---|
| `LEASE_EMAIL` | 租赁站登录邮箱 |
| `LEASE_PW` | 租赁站登录密码 |
| `SSB_COOKIE` | 随申办 Cookie（过期后更新即可；为空时仍可跑，只是没有原生供应预告） |

凭据只存在 Secrets，不进仓库、不进日志。

## 状态与缓存

- 每次运行的 SQLite（`archive/radar.db`）、户型缓存（`archive/lease/`）、`last_full.json`、`comments.json`
  通过 Actions Cache 在轮次间传递（`restore-keys: state-`）；数据库只保留最近 3 个快照以控制体积。
- 首次引导（`scripts/ci_bootstrap.py`）从现有站点取回采集脚本与全部图片，之后随仓库提交保留（`data/photos/`）。
- 每轮状态写入 `status/ci_status.json`、`status/last_run.json` 便于排查；采集日志末尾 7000 字符在 `ci_status.json.tail`。
- 采集节奏：默认走 `--smart` 智能增量（首页比对在线套数，仅重拉变化项目，约 20–50 个请求）；
  `last_full.json` 超过 6 小时自动做一次全量校对（约 4 分钟）。请勿改成每轮全量，避免触发租凭站风控。
