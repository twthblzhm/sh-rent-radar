# 上海保租房换房作战台 · sh-rent-radar

线上前端（GitHub Pages）：**https://twthblzhm.github.io/sh-rent-radar/**
WorkBuddy 旧站镜像 `https://sh-rent-radar.app.workbuddy.host/?sharecode=54I7FOAJ6P` 保持独立运行（只读 Pages 数据，不受新前端部署覆盖）。

## 使用模式（多用户 · 方案 A）

- **打开即用（免登录）**：默认展示全部公开房源（随申办同源户型 + 明珠在线），不弹登录墙、不请求云库私有表。
- **登录/注册云账号（可选，顶栏按钮）**：手机号或邮箱 OTP 验证，首次验证即自动注册（WorkBuddy Cloud SDK 按需动态加载，固定版本，不阻塞首屏）。
  - 登录后：档案/偏好存 `profiles`、高德 Key 与通勤缓存存 `settings`、个人房龄核实存 `build_years`，按账号隔离（RLS）。
  - 未登录：档案、偏好、Key、通勤缓存、房龄核实只写当前浏览器 `localStorage`（独立命名空间，退出登录后自动切回本机数据，不串账号隐私）。
  - 「设置 → 本机偏好备份与恢复」支持导出/导入 JSON，换电脑或跨模式迁移数据。
- **公共房龄基线**：`data/build_baseline.json` 内置 33 条已核实建成年份（附官方来源 URL 与发布日期）；个人登录后的同名核实覆盖基线，可删除个人记录恢复基线。
- **通勤分档与未配 Key 兜底**：未配置高德 Key 时按项目坐标到工作地的**直线距离**粗排（≤7km 推定一档 / ≤15km 推定二档；工作地优先用已定位坐标，否则用内江路/江上印精确坐标或区近似中心坐标）；坐标缺失导致「待算」的房源归入「蹲守」，绝不误归入「较远」。

## 前端维护与构建（源码已全部入库）

- 唯一维护源（都在 `housing-radar-web/`）：`template.html`、`style.css`、`app.js`、`config.js` + `merge.py`。
- 修改源码后运行 `python merge.py`（或交给 CI 自动执行）生成单文件 `index.html`。`merge.py` 会校验所有 `$("...")` DOM ID 闭合，并在有 `node` 时做 `node --check` 语法检查。
- 首屏只加载轻量包 `data/web_pack.json`（已剥离项目介绍/配租规则/准入条件长文本与 `files` 数组）+ 4 个小 JSON；项目长文本在后台通过 `data/project_texts.json` 异步加载，已打开的详情弹窗在加载完成后原位刷新不滚动。
- 所有公开 JSON 请求带 `?v=<timestamp>` + `cache: 'no-cache'`，规避 GitHub Pages 默认 10 分钟 CDN 缓存导致的"刚部署完看到旧数据"。

## 定时采集（P0.2/P0.3 口径）

- 定时：北京时间**每小时 :23**（`cron: "23 * * * *"`，仍每小时一次，错开整点后拥堵分钟）。
- 运行命令：`python -u lease_collector.py --once --smart --comments-fast --photos --workers 4 --skip-db-rows`。
- **首页安全护栏**：仅当 `logged_in is True` 且首页解析出随申办项目数 **≥800** 才继续；否则判定登录态/页面异常，写 `status/ci_status.json`（`status: "aborted_guard"`，含中文 `guard_message`）并以退出码 **2** 中止，不写快照、不更新原生基线、不部署。
- **数据时间如实标注**：户型卡片的可租/轮候来自 lease `/api/doortypes` 明细（`rentFlatNum`/`turnPersonNum`/`onlineFlatNum`），只有本轮新拉的项目 `live_at` 才是本轮时间；复用缓存项目卡片显示「上次实际拉取时间 HH:MM」，重拉失败回落缓存也显式标记，不再统一显示「实时」。
- **`--smart` 四层触发（轮候与可租同权）**：
  1. 无本地明细缓存（`no_cache`）；
  2. 首页在线套数变化（`home_online_change`）；
  3. 随申办原生清单同源指标（`rentFlatNum` / `turnPersonNum` / `onlineFlatNum` / `rentLow`）与上一轮基线 `native_state`（存于 SQLite `radar.db`，随 Actions Cache 传递）相比变化（`native_rent_turn_change`）——**可租套数与轮候人数变化都能触发 lease 户型明细重拉**；
  4. 其余有缓存项目按最久未拉取时间轮转平滑补拉（默认每轮 120 个切片，`--smart-slice` 可调，`kz` 解析为空永不直接触发重拉）。
  此外 `last_full.json` 超过 6 小时自动全量校对一次。
- **快照保留**：`write_snapshot` 前自动裁剪 SQLite，保留最近 5 轮 + 最近 7 个自然日每天最早一轮（保留「今日早间」基准），裁剪后 `VACUUM` 防止缓存膨胀。

## CI 防回滚与资源控制

- `concurrency: {group: rent-radar, cancel-in-progress: true}`：新一轮取消未完成的旧轮，避免慢轮次后完成覆盖新结果。
- 持久化、合并 `index.html`、部署 Pages、保存状态缓存全部带 `if: success()`：
  - 采集失败只单独回写 `status/ci_status.json`，**不会**部署半截数据、**不会**保存失败轮缓存、**不会**提交半截图片；
  - 推送 `main` 先 `git pull --rebase` 并最多重试 3 次，**不再 `git push || true` 静默吞错**；机器人提交均带 `[skip ci]` 防 push 死循环。
- 每轮状态缓存 key 为 `state-<run_id>`，`Cleanup old state caches` 自动清理旧的 `state-*` 缓存（只保留最新 2 份），防止每小时缓存无限膨胀。
- 快照裁剪（保留最近 5 轮 + 早间锚点）在采集器内部、`build_exports` 之前执行；删除了旧版部署之后才执行且只留 3 轮的无效裁剪步骤。

## 产物与图片取舍

- 页面：`https://twthblzhm.github.io/sh-rent-radar/`
- 前端首屏：`data/web_pack.json`、`data/project_texts.json`、`data/delta_prev.json`、`data/extras.json`、`data/photo_index.json`、`data/build_baseline.json`
- 兼容旧站保留：`data/latest_snapshot.json`（保留原 `rows` 结构供旧站与兜底读取）与 `data/photos/<fileId>.jpg`。
  - 取舍说明：新前端卡片头像已改用 Pages 图片地址，但仍把 `photos` 继续部署在 Pages 上，确保**未改动的旧站图片不会失效**。

## Secrets（Settings → Secrets and variables → Actions）

| Secret | 说明 |
|---|---|
| `LEASE_EMAIL` | 租赁站登录邮箱 |
| `LEASE_PW` | 租赁站登录密码 |
| `SSB_COOKIE` | 随申办 Cookie（过期后由本人更新；失效时页面 `ssb_status_label` 给中文提示并降级缓存，不误报为其他异常） |

凭据只存在 Secrets 或本机 `E:\BZF_tools\.wb_credentials`，不进仓库、不进日志、不进对话。Cookie/Token 过期排查：看仓库根目录 `status/ci_status.json` 的 `guard_message` / `error` 与 `ssb_status_label`。
