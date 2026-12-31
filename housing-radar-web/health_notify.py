#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集健康告警（best-effort，始终 exit 0）。

检测：随申办 Cookie/鉴权失效、采集工作流失败、失败项目偏多、大量陈旧缓存兜底。
渠道：Server酱（SERVERCHAN_KEY）。状态：status/health_state.json，用于去重、冷却与恢复通知。

在 monitor.yml 成功轮末尾与 failure 步骤、lease_fallback.yml 末尾均可调用：
    python health_notify.py            # 按 data/ci_status.json + data/last_run.json 判定
    python health_notify.py --failure  # 强制按“采集工作流失败”告警
"""
import datetime
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import radar_rules as rr  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(BASE, "data")
STATUS_DIR = os.path.join(ROOT, "status")
STATE_CANDIDATES = [
    os.path.join(STATUS_DIR, "health_state.json"),
    os.path.join(DATA, "health_state.json"),
]
COOLDOWN_SEC = int(os.environ.get("HEALTH_ALERT_COOLDOWN_HOURS", "6")) * 3600
FAIL_PROJECT_THRESHOLD = int(os.environ.get("HEALTH_FAIL_THRESHOLD", "10"))
STALE_CACHE_THRESHOLD = int(os.environ.get("HEALTH_STALE_THRESHOLD", "100"))
FAIL_ROUNDS_FIRST_ALERT = int(os.environ.get("HEALTH_FAIL_ROUNDS_FIRST_ALERT", "3"))
MAX_ALERTS_PER_INCIDENT = int(os.environ.get("HEALTH_MAX_ALERTS_PER_INCIDENT", "3"))
MIN_COUNT_INTERVAL_SEC = int(os.environ.get("HEALTH_MIN_COUNT_INTERVAL_SEC", "600"))
MIN_ALERT_GAP_SEC = int(os.environ.get("HEALTH_MIN_ALERT_GAP_SEC", "1800"))


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def now_dt():
    return rr.now_bj().replace(tzinfo=None)


def now_str():
    return now_dt().strftime("%Y-%m-%d %H:%M:%S")


def parse_dt(value):
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::\d{2})?", s)
    if not m:
        return None
    try:
        return datetime.datetime.strptime(" ".join(m.groups()), "%Y-%m-%d %H:%M")
    except Exception:
        return None


def send_serverchan(title, desp):
    key = os.environ.get("SERVERCHAN_KEY", "").strip()
    if not key:
        print("[health] 未配置 SERVERCHAN_KEY，跳过：%s" % title)
        return False
    title = title[:32]
    body = urllib.parse.urlencode({"title": title, "desp": desp}).encode("utf-8")
    url = "https://sctapi.ftqq.com/%s.send" % key
    try:
        req = urllib.request.Request(url, data=body, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read(500).decode("utf-8", "ignore")
        ok = False
        try:
            ok = json.loads(text).get("code") == 0
        except Exception:
            ok = False
        print("[health] serverchan sent=%s resp=%s" % (ok, text[:160]))
        return ok
    except Exception as exc:  # 网络/接口异常不影响主流程
        print("[health] serverchan error: %s" % exc)
        return False


def run_url():
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if not run_id:
        return ""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "twthblzhm/sh-rent-radar")
    return "%s/%s/actions/runs/%s" % (server, repo, run_id)


def collect_events(force_failure=False):
    ci = load_json(os.path.join(DATA, "ci_status.json"), {})
    lr = load_json(os.path.join(DATA, "last_run.json"), {})
    summary = ci.get("summary") if isinstance(ci.get("summary"), dict) else {}
    ssb = str(lr.get("ssb_status") or ci.get("ssb_status") or summary.get("ssb_status") or "")
    snap = lr.get("snap_at") or ci.get("snap_at") or ""
    ran_at = ci.get("ran_at") or now_str()
    url = run_url()
    events = []

    def add(key, title, body):
        events.append((key, title, body))

    if force_failure or ci.get("ok") is False:
        err = ci.get("error") or ci.get("guard_message") or "采集工作流失败（详见 Actions 日志）"
        add(
            "collect_failed",
            "⚠️ 雷达采集失败",
            "**采集工作流失败**\n\n- 时间：%s\n- 最后快照：%s\n- 错误：%s%s"
            % (ran_at, snap or "无", str(err)[:400],
               ("\n- 运行日志：" + url) if url else ""),
        )

    if re.search(r"失效|鉴权|未登录|登录|login\.jsp|405|cookie", ssb, re.IGNORECASE):
        m = re.search(r"cache@([0-9\-: ]+)", ssb)
        cache_at = m.group(1).strip() if m else "未知"
        add(
            "ssb_auth",
            "🔑 随申办Cookie失效",
            "**随申办登录态/鉴权失败**，预告、可租套数与轮候已降级为缓存数据。\n\n"
            "- 最后原生数据时间：%s\n- 本轮快照：%s\n"
            "- 处理：在单位电脑微信「随申办」小程序重新抓取 `SSB_COOKIE`，更新到仓库 Secret "
            "`SSB_COOKIE`，或在本机更新后运行 Cookie 探针验证。%s"
            % (cache_at, snap or "", ("\n- 运行日志：" + url) if url else ""),
        )

    try:
        failed = lr.get("failed_projects")
        if failed is not None and int(failed) >= FAIL_PROJECT_THRESHOLD:
            add(
                "high_failed",
                "❗ 采集失败项目偏多",
                "本轮失败项目 **%s** 个（阈值 %s）；快照 %s，缓存兜底 %s。%s"
                % (failed, FAIL_PROJECT_THRESHOLD, snap, lr.get("from_cache"),
                   ("\n" + url) if url else ""),
            )
    except (TypeError, ValueError):
        pass

    try:
        stale = lr.get("stale_fallback")
        if stale is not None and int(stale) >= STALE_CACHE_THRESHOLD:
            add(
                "stale_cache",
                "🕘 大量项目使用陈旧缓存",
                "本轮 **%s** 个项目为陈旧缓存兜底（阈值 %s），可能随申办接口异常或 Cookie 失效；快照 %s。%s"
                % (stale, STALE_CACHE_THRESHOLD, snap, ("\n" + url) if url else ""),
            )
    except (TypeError, ValueError):
        pass

    return events


def resolve_state_path():
    for path in STATE_CANDIDATES:
        directory = os.path.dirname(path)
        try:
            os.makedirs(directory, exist_ok=True)
            probe = os.path.join(directory, ".health_write_test")
            with open(probe, "w") as f:
                f.write("1")
            os.remove(probe)
            return path
        except Exception:
            continue
    return STATE_CANDIDATES[-1]


def main():
    force_failure = "--failure" in sys.argv
    events = collect_events(force_failure)
    state_path = resolve_state_path()
    state = load_json(state_path, {"active": {}})
    active = state.get("active") if isinstance(state.get("active"), dict) else {}

    # Cookie 失效时失败数/陈旧缓存是它的连带症状，不单独成事件，避免一条根因连发多条吃掉 Server酱 免费额度
    cur_keys0 = {key for key, _, _ in events}
    if "ssb_auth" in cur_keys0:
        events = [e for e in events if e[0] not in ("high_failed", "stale_cache")]

    current_keys = {key for key, _, _ in events}
    prev_keys = state.get("prev_keys")
    prev_keys = set(prev_keys) if isinstance(prev_keys, list) else set(active.keys())
    quiet = rr.in_quiet_hours(now_dt())
    now = now_dt()
    sent = 0
    due_items = []

    for key, title, body in events:
        old = active.get(key) if isinstance(active.get(key), dict) else {}
        if key not in prev_keys or not old:
            # 新一轮故障（或从恢复态重新进入故障）：重新累计连续失败轮次与已告警次数
            rec = {"first": now_str(), "count": 1, "alerts_sent": 0,
                   "next_alert_at": FAIL_ROUNDS_FIRST_ALERT}
        else:
            rec = dict(old)
            rec["alerts_sent"] = int(rec.get("alerts_sent", 1 if rec.get("last_notify") else 0))
            rec.setdefault("next_alert_at", max(FAIL_ROUNDS_FIRST_ALERT, int(rec.get("count", 0)) + 3))
            last_seen = parse_dt(rec.get("last"))
            # 10 分钟内的重复调用（如主工作流失败分支与 lease_fallback 兜底紧挨着跑）只更新观察时间不重复计轮
            if last_seen is None or (now - last_seen).total_seconds() >= MIN_COUNT_INTERVAL_SEC:
                rec["count"] = int(rec.get("count", 0)) + 1
        rec["last"] = now_str()
        rec["first"] = rec.get("first") or now_str()
        last_notify = parse_dt(rec.get("last_notify"))
        due = (
            rec.get("alerts_sent", 0) < MAX_ALERTS_PER_INCIDENT
            and int(rec.get("count", 0)) >= int(rec.get("next_alert_at") or FAIL_ROUNDS_FIRST_ALERT)
            and (last_notify is None or (now - last_notify).total_seconds() >= MIN_ALERT_GAP_SEC)
        )
        if due:
            due_items.append((key, title, body))
        active[key] = rec

    # 同一轮多个健康异常合并为一条 Server酱 推送；夜间静默只累计计数，08:00 后若仍异常再合并发出
    short_label = {"collect_failed": "采集失败", "ssb_auth": "Cookie失效", "high_failed": "失败偏多", "stale_cache": "缓存陈旧"}
    label_map = dict(short_label)
    for k, t, _ in events:
        label_map.setdefault(k, t)

    pending_recovery = state.get("pending_recovery") if isinstance(state.get("pending_recovery"), dict) else {}
    # 故障恢复：曾被推送过（alerts_sent>0）的故障消失时记录恢复，合并为一条通知（Cookie 折叠项不弹恢复）
    for key in list(set(active.keys()) - current_keys):
        rec = active.pop(key) or {}
        was_notified = int(rec.get("alerts_sent") or (1 if rec.get("last_notify") else 0)) > 0
        if was_notified and not (key in ("high_failed", "stale_cache") and "ssb_auth" in current_keys):
            pending_recovery[key] = rec.get("title_label") or short_label.get(key, key)
    # 缓存 key 到中文名，方便恢复文案可读
    for key, title, _ in events:
        if key in active:
            active[key]["title_label"] = short_label.get(key, key)

    still_recovered = [k for k in pending_recovery.keys() if k not in current_keys]
    send_alerts = due_items if (not quiet and rr.quota_left(STATUS_DIR) > 0) else []
    send_recov = [k for k in still_recovered if k] if (not quiet and rr.quota_left(STATUS_DIR) > 0) else []

    # 同一次运行最多发 1 条合并消息（恢复与告警合并），配额充足且确有内容才外发
    if (send_alerts or send_recov):
        title_parts = [short_label.get(k, k) for k, _, _ in send_alerts[:3]]
        title = ("雷达异常：" + "、".join(title_parts))[:32] if send_alerts else ("雷达恢复：%d项故障已排除" % len(send_recov))[:32]
        body_parts = []
        if send_alerts:
            body_parts.append("\n\n---\n\n".join(b for _, _, b in send_alerts))
        if send_recov:
            body_parts.append("**✅ 以下故障已恢复**（%s）：%s" % (now_str(), "、".join(label_map.get(k, k) for k in send_recov)))
        if send_serverchan(title, "\n\n".join(body_parts)):
            rr.record_quota_sent(STATUS_DIR, 1)
            for key, _, _ in send_alerts:
                active[key]["last_notify"] = now_str()
                active[key]["alerts_sent"] = int(active[key].get("alerts_sent") or 0) + 1
                active[key]["next_alert_at"] = int(active[key].get("count", 0)) + 3
            for k in send_recov:
                pending_recovery.pop(k, None)
            sent += 1
    elif due_items or still_recovered:
        print("[health] held %d alerts / %d recoveries (quiet=%s, quota_left=%s)" % (
            len(due_items), len(still_recovered), quiet, rr.quota_left(STATUS_DIR)))

    state["active"] = active
    state["pending_recovery"] = pending_recovery
    state["prev_keys"] = sorted(current_keys)
    state["updated_at"] = now_str()
    try:
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception as exc:
        print("[health] state write failed: %s" % exc)

    print("[health] events=%s sent=%s state=%s" %
          ([k for k, _, _ in events], sent, state_path))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # 永不因告警脚本影响 CI
        print("[health] unexpected error ignored: %s" % exc)
    sys.exit(0)
