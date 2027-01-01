# 上海保租房换房作战台 · sh-rent-radar

线上前端（GitHub Pages）：**https://twthblzhm.github.io/sh-rent-radar/**

## 使用模式（多用户 · 默认免登录 + 可选 Supabase 云同步）

- **打开即用（免登录）**：默认展示全部公开房源（随申办同源户型 + 明珠在线），不弹登录墙、不请求私有云表。
- **登录/注册云账号（可选，顶栏按钮）**：采用 **Supabase Auth**，前端用原生 `fetch` 直连 `/auth/v1` 与 `/rest/v1`，**不加载任何第三方云 SDK**。
  - 主推「邮箱密码（推荐）」：至少 6 位密码，支持直接「注册新账号」或「登录」（已开启邮箱免确认 `mailer_autoconfirm`，不依赖收信邮件，注册即用）；也保留「邮箱验证码」入口（默认发件限额较低，限流时可走密码）。
  - 登录后数据存储（PostgreSQL + RLS 行级安全隔离）：
    - 档案与偏好：`profiles`（多档案切换、面积/租金/房龄/大两房豁免等偏好）；
    - 高德 Key 与通勤缓存：`settings`（`owner_id` 每用户唯一）；
    - 个人房龄核实：`build_years`（`owner_id + project_name` 唯一，支持 upsert 覆盖公共基线）。
  - **安全与隔离**：未登录匿名角色 `anon` 已 `revoke` 全部三张表权限（直接 401）；登录态所有请求携带用户 JWT，数据库强制 `owner_id = auth.uid()`（含 `force row level security`），跨用户互相读写不到，伪造 `owner_id` 会被 403 拒绝。
  - 未登录：档案、偏好、Key、通勤缓存、房龄核实只写当前浏览器 `localStorage`（独立命名空间）；退出登录会调用 `/auth/v1/logout` 并清除本地保存的登录令牌、切回本机数据，不串账号隐私。
  - 「设置 → 本机偏好备份与恢复」支持导出/导入 JSON，换电脑或跨模式迁移数据。
- **公共房龄基线**：`data/build_baseline.json` 内置已核实建成年份（附官方来源 URL 与发布日期）；个人核实优先覆盖基线，可删除个人记录恢复基线。
- **通勤分档与未配 Key 兜底**：未配置高德 Key 时按项目坐标到工作地的**直线距离**粗排（≤7km 推定一档 / ≤15km 推定二档；工作地优先用已定位坐标或已知道路提示，否则用所在区近似中心坐标）；坐标缺失导致「待算」的房源归入「蹲守」，绝不误归入「较远」。

## 建表与配置（Supabase）

- 建表与 RLS 脚本：`housing-radar-web/supabase_schema.sql`（幂等可重复执行）。
- 前端公开配置：`housing-radar-web/config.js` 中 `supabaseUrl` 与 `supabaseAnonKey`（仅含公开 `anon` / `publishable` 值，不含任何 secret / service_role 密钥；数据安全完全由 RLS 保证）。

## 前端维护与构建（源码已全部入库）

- 唯一维护源（都在 `housing-radar-web/`）：`template.html`、`style.css`、`app.js`、`config.js` + `merge.py`。
- 修改源码后运行 `python merge.py`（或交给 CI 自动执行）生成单文件 `index.html`。`merge.py` 会校验所有 `$("...")` DOM ID 闭合，并在有 `node` 时做 `node --check` 语法检查。
- 首屏只加载轻量包 `data/web_pack.json`（已剥离项目介绍/配租规则/准入条件长文本与 `files` 数组）+ 若干小 JSON；项目长文本在后台通过 `data/project_texts.json` 异步加载。
- 所有公开 JSON 请求带 `?v=<timestamp>` + `cache: 'no-cache'`，规避 GitHub Pages CDN 默认缓存导致的延迟。
- **随申办外链 SSO 桥接**：所有 `zwdt.sh.gov.cn` 详情链接统一经 `ssbOpenUrl` 包装为一网通办登录页 `login.jsp?redirect_uri=` → 官方门户同款桥接接口 `/smzy/shspace/loginsso/in?callback=<目标详情地址>`。原因是官方登录回跳默认用 POST 断言，静态 H5 页面不接受 POST 会返回 nginx 405；桥接接口接收 POST 后以 GET 302 落回带 `projectId` 的详情地址。

## 定时采集（口径）

- 定时：北京时间**每小时 :23**（`cron: "23 * * * *"`，仍每小时一次，错开整点后拥堵分钟）。Collect 失败自动间隔 30s 重试 1 次（应对上游 SSL 偶发超时）。
- 运行命令：`python -u lease_collector.py --once --smart --comments-fast --photos --workers 4 --skip-db-rows`。
- **首页安全护栏**：仅当 `logged_in is True` 且首页解析出随申办项目数 **≥800** 才继续；否则写 `status/ci_status.json`（`status: "aborted_guard"`，含中文 `guard_message`）并以退出码 **2** 中止，不写快照、不更新原生基线、不部署。
- **数据时间如实标注**：可租/轮候来自 lease `/api/doortypes` 明细（`rentFlatNum`/`turnPersonNum`/`onlineFlatNum`），只有本轮新拉的项目 `live_at` 才是本轮时间；复用缓存项目卡片显示「拉取于 HH:MM」上次实际拉取时间，不再统一显示「实时」。
- **供应预告兜底**：随申办 `getNotice` 仍是首选富字段源；未配置 `SSB_COOKIE` 或原生接口失效时，解析 lease 首页公开的「随申办·供应预告」表（项目/计划供应日/租金/地址/电话/运营单位），按归一化项目名+供应日与上次原生缓存合并去重，尽量保留 `noticeId`，避免同一预告在 Cookie 恢复前后产生不同推送键。
- **`--smart` 触发（轮候与可租同权）**：无明细缓存、首页在线套数变化、原生 `rentFlatNum`/`turnPersonNum`/`onlineFlatNum`/`rentLow` 同源对比上一轮 `native_state` 变化都会触发 lease 明细重拉；其余项目按最久未拉取每轮轮转 120 个（`kz` 解析为空不触发全量），超 6 小时全量兜底一次。
- **快照保留**：`write_snapshot` 前自动裁剪 SQLite，保留最近 5 轮 + 最近 7 个自然日每天最早一轮（保留「今日早间」基准），裁剪后 `VACUUM` 防膨胀。

## CI 防回滚与资源控制

- `concurrency: {group: rent-radar, cancel-in-progress: true}`：新一轮取消未完成的旧轮，避免慢轮次后完成覆盖新结果。
- 持久化、`merge.py` 构建 `index.html`、部署 Pages、保存状态缓存全部仅在采集成功时执行：采集失败只单独回写 `status/ci_status.json`，不部署半截数据、不保存失败轮缓存；推送 `main` 先 `git pull --rebase` 并重试，不静默吞错。
- 每轮状态缓存 key 为 `state-<run_id>`，`Cleanup old state caches` 只保留最新 2 份，防止缓存无限膨胀。

## Pages 部署内容

- 页面单文件：`index.html`（CI 用 `merge.py` 生成并回写仓库）。
- 前端数据包：`data/web_pack.json`、`data/project_texts.json`、`data/delta_prev.json`、`data/extras.json`、`data/photo_index.json`、`data/build_baseline.json`。
- 图片：`data/photos/<fileId>.jpg`（新前端卡片头像与详情图集直接使用 Pages 同源图片）。
- 旧 WorkBuddy 站专用的 9MB `data/latest_snapshot.json` 不再发布到 Pages。

## Secrets（GitHub Settings → Secrets and variables → Actions）

| Secret | 说明 |
|---|---|
| `LEASE_EMAIL` | 租赁站登录邮箱 |
| `LEASE_PW` | 租赁站登录密码 |
| `SSB_COOKIE` | 随申办 Cookie（过期后由本人更新；失效时页面 `ssb_status_label` 给中文提示并降级缓存） |
| `SUPABASE_SERVICE_ROLE_KEY` | （可选，个人云订阅推送用）Supabase service_role / secret key，供后台读取开启推送的用户偏好；只存 GitHub Secret，绝不放前端 |
| `SUPABASE_URL` | （可选）Supabase 项目 URL，不配则从 `config.js` 读取 |

凭据只存在 GitHub Secrets 或本机 `.wb_credentials`，不进仓库、不进日志、不进对话。Supabase 管理 Token 仅在本机临时文件中使用，用完即删并在后台 Revoke。


## 面向所有人开放：筛选与推送全部以「设置」页偏好为准（代码不内置个人门槛）

- **新访客中性默认**：不限户型、不排除任何行政区、面积/租金/房龄/通勤硬门槛默认关闭（仅影响排序分组，不隐藏房源）。首次打开就能看到全部公开数据；你的旧偏好（如二房≤7000、排除闵行、房龄≤10年等）若在旧版本已保存在浏览器或云端，会自动迁移保留并可在设置页修改或一键「恢复中性默认」。
- **设置页统一控制**：意向户型多选（一房/二房/三房/单间/多居室/其他，全不勾=不限）、面积上/下限、分户型月租上限（一房/单间、二房、三房/其他各自独立上限，留空=不限）、16 区勾选排除、房龄上限与未核实放行、通勤档硬上限、大两房豁免开关、阶梯补贴价/人才公寓口径排除开关。
- **生效范围**：推荐捡漏、找房、异动、上新预告（预告卡片「符合偏好可租 X 套」及分组）、明珠在线、官方网页补充源（线索与市筹月度表的「符合我的偏好」）全部由前端按当前档案偏好实时计算。找房页顶栏的输入框只是当页临时微调，默认值同步自偏好页。
- **推送规则（无个人硬编码）**：
  1. 候选生成（`post_export_signals.py`、`web_notice_sources.py`）只导出客观事实与信号触发（预告/变更、可租>0 的新上架或 0→有房户型、近 30 天官网线索事实字段），不预筛任何面积/租金/排除区。
  2. **个人云订阅推送（推荐，面向所有用户）**：登录云账号 → 设置页填自己的 Server酱 SendKey 并开启「个人偏好推送」→ 偏好与 SendKey 写入本人 `profiles.preferences.push`（RLS 保护）。后台读取需仓库配置 Secret `SUPABASE_SERVICE_ROLE_KEY`（另可配 `SUPABASE_URL`，不配则从 `config.js` 读 URL）。开启后每个订阅用户独立过滤、独立 SendKey 独立计算每日 5 条配额、独立已读状态（`status/notify_state.json` 的 `subs`），状态文件只存 SendKey 的哈希、绝不写明文 Key。首次开启发 1 条开通确认并建基线，不轰炸历史存量。
  3. **维护者兜底推送（全局 `SERVERCHAN_KEY`）**：偏好读取 `housing-radar-web/push_preferences.json`（可在仓库里修改这个文件调整维护者口径，推送代码本身无内置限制）。
  4. 所有推送共同遵守：22:00–08:00 夜间不推且不推进已读（次日 8 点后合并补推）；发送失败不推进已读；随申办 Cookie 失效或降级时不推捡漏机会；明珠已上随申办镜像去重等客观去重规则保留。
