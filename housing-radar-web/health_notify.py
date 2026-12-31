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

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(BASE, "data")
STATUS_DIR = os.path.join(ROOT, "status")
STATE_CANDIDATES = [
    os.path.join(STATUS_DIR, "health_state.json"),
    os.path.join(DATA, "health_state.json"),
]
COOLDOWN_SEC = int(os.environ.get("HEALTH_ALERT_COOLDOWN_HOURS", "6")) * 3600
FAIL_PROJECT_THRESHOLD = 10
STALE_CACHE_THRESHOLD = 100


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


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
    sent = 0
    due_items = []

    for key, title, body in events:
        rec = active.get(key) if isinstance(active.get(key), dict) else {}
        rec["first"] = rec.get("first") or now_str()
        rec["last"] = now_str()
        rec["count"] = int(rec.get("count", 0)) + 1
        last_notify = parse_dt(rec.get("last_notify"))
        due = (not rec.get("last_notify")) or (
            last_notify is not None
            and (datetime.datetime.now() - last_notify).total_seconds() >= COOLDOWN_SEC
        )
        if due:
            due_items.append((key, title, body))
        active[key] = rec

    # 同一轮多个健康异常合并为一条 Server酱 推送（标题<=32字符）
    if due_items:
        short_label = {"collect_failed":"采集失败","ssb_auth":"Cookie失效","high_failed":"失败偏多","stale_cache":"缓存陈旧"}
        short_names = [short_label.get(k, k) for k, _, _ in due_items]
        title = ("雷达异常：" + "、".join(short_names))[:32]
        body = ("\n\n---\n\n").join(b for _, _, b in due_items)
        if send_serverchan(title, body):
            for key, _, _ in due_items:
                active[key]["last_notify"] = now_str()
            sent += 1

    # 故障恢复：合并为一条恢复通知（曾被推送过的故障消失时）
    recovered = []
    for key in list(set(active.keys()) - current_keys):
        rec = active.pop(key) or {}
        # Cookie失效期间被折叠的连带项不弹“恢复”，仅移除跟踪
        if rec.get("last_notify") and not (key in ("high_failed", "stale_cache") and "ssb_auth" in current_keys):
            recovered.append(key)
    if recovered:
        if send_serverchan("✅ 雷达故障已恢复（%d项）" % len(recovered),
                           "以下故障已恢复（%s）：%s" % (now_str(), "、".join(recovered))):
            sent += 1

    state["active"] = active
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
