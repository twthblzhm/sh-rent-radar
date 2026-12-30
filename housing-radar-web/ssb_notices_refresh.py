#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lease.tfworks.cn 故障时的轻量降级：冻结最后完整发布包，仅刷新随申办预告。

不改动 projects/户型/可租套数/轮候（保持最后成功快照值），不重新 merge。
前置：已从 Pages 下载最后一轮 web_pack/extras/last_run 等到 data/。
"""
import datetime as dt
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
ROOT = os.path.dirname(BASE)
sys.path.insert(0, BASE)
import lease_collector as lc  # noqa: E402


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main():
    extras = load(os.path.join(DATA, "extras.json"), {}) or {}
    web_pack = load(os.path.join(DATA, "web_pack.json"), {}) or {}
    last_run = load(os.path.join(DATA, "last_run.json"), {}) or {}
    cache = load(os.path.join(DATA, "ssb_notices_cache.json"), {}) or {}

    cookie = lc.clean_cookie(os.environ.get("SSB_COOKIE", ""))
    raw = extras.get("ssb_notices") or cache.get("notices") or []
    count = extras.get("ssb_list_count") or cache.get("list_count") or 0
    status = "no_cookie"

    if cookie:
        try:
            rows = lc.fetch_ssb_list(cookie)
            raw = lc.fetch_ssb_notices(cookie)
            count = len(rows)
            status = "ok" if count >= lc.MIN_SSB_HOME_COUNT else "partial_list"
            save(os.path.join(DATA, "ssb_notices_cache.json"), {
                "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "list_count": count,
                "notices": raw,
            })
        except Exception as exc:
            status = "error:" + str(exc)[:90]
            raw = extras.get("ssb_notices") or cache.get("notices") or []
            if raw:
                status += "|cache"

    projects = {
        str(pid): {"projectName": (p or {}).get("projectName"), "src": (p or {}).get("src")}
        for pid, p in (web_pack.get("projects") or {}).items()
    }
    old_notices = extras.get("notices") or []

    # 与主采集器同口径：SSB 条目由接口结果重建；lease 明珠预告在源站故障时
    # 沿用冻结包；接口失败或无 Cookie 时整体保留冻结预告，不臆造。
    if status in ("ok", "partial_list"):
        fresh = [lc.norm_ssb_notice(n, projects) for n in (raw or [])]
        frozen_pd = [
            n for n in old_notices
            if n.get("source") == "lease_home_pd"
            or str(n.get("notice_key") or "").startswith("pd:")
        ]
        notices = fresh + frozen_pd
    else:
        notices = old_notices

    try:
        import post_export_signals as _sig

        def _key(n):
            return _sig.notice_key(n)
    except Exception:

        def _key(n):
            if n.get("source") == "ssb_notice" and n.get("noticeId"):
                return "ssb:" + str(n.get("noticeId"))
            if n.get("source") == "lease_home_pd" and n.get("pid"):
                return "pd:" + str(n.get("pid"))
            return "name:%s|%s" % (n.get("projectName") or "", n.get("planSupplyDate") or "")

    deduped, seen = [], set()
    for n in notices:
        k = _key(n)
        if k in seen:
            continue
        seen.add(k)
        n["notice_key"] = k
        deduped.append(n)
    notices = deduped

    snap = extras.get("snapshot_at") or last_run.get("snap_at") or ""
    reason = ("lease.tfworks.cn 采集失败，本轮冻结最后完整快照（%s）的房源/户型/轮候，"
              "仅实时刷新随申办供应预告；源站恢复后下一轮自动回到全量采集。" % snap)
    label = lc.ssb_status_label(status)

    extras.update({
        "notices": notices,
        "ssb_notices": raw or [],
        "ssb_list_count": count,
        "ssb_status": status,
        "ssb_status_label": label,
        "source_degraded": True,
        "degraded_reason": reason,
        "detail_cache_at": snap,
    })
    extras.setdefault("summary", {}).update({"degraded": True, "detail_cache_at": snap})
    save(os.path.join(DATA, "extras.json"), extras)

    last_run.update({
        "degraded": True,
        "degraded_reason": reason,
        "detail_cache_at": snap,
        "ssb_status": status,
        "ssb_status_label": label,
    })
    save(os.path.join(DATA, "last_run.json"), last_run)

    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ci_status = {
        "ok": True,
        "status": "degraded",
        "ran_at": now,
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "snap_at": snap,
        "ssb_status": status,
        "degraded": True,
        "degraded_reason": reason,
        "detail_cache_at": snap,
        "summary": {
            "snap_at": snap, "degraded": True, "detail_cache_at": snap,
            "ssb_status": status, "ssb_status_label": label,
        },
    }
    save(os.path.join(DATA, "ci_status.json"), ci_status)
    status_dir = os.path.join(ROOT, "status")
    if os.path.isdir(status_dir):
        save(os.path.join(status_dir, "ci_status.json"), ci_status)

    print("[ssb-refresh] notices=%d list=%d ssb=%s snap=%s"
          % (len(notices), count, status, snap or "none"))


if __name__ == "__main__":
    main()
