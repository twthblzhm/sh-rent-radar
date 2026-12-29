#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集后处理（不改动主采集器逻辑）：增强已生成的 extras.json 与 delta_prev.json。
新增字段全部向后兼容：
  - extras.json.notices[*]: notice_key, first_seen, is_baseline, (可选) change_note；extras.notice_changes
  - delta_prev.json: project_first_seen（项目首次出现时间）、dt_first_seen（非基线批次户型首次出现时间）
  - status/notice_history.json、status/project_first_seen.json（随 git 持久化，跨缓存保留）
  - status/notify_candidates.json（供 notify_update.py 读取推送候选）
脚本内任何异常只打印日志并以 0 退出，绝不阻断 Pages 数据发布；前端对缺失字段自动回退。
"""
import datetime as dt
import json
import os
import sqlite3
import sys
import traceback

BASE = os.environ.get("RADAR_BASE") or os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
ROOT = os.path.dirname(BASE)
STATUS = os.environ.get("RADAR_STATUS_DIR") or os.path.join(ROOT, "status")
DB_PATH = os.path.join(ROOT, "archive", "radar.db")
SSB_FIND_URL = "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-find"


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def to_num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def notice_key(n):
    if n.get("source") == "ssb_notice" and n.get("noticeId"):
        return "ssb:" + str(n.get("noticeId"))
    if n.get("source") == "lease_home_pd" and n.get("pid"):
        return "pd:" + str(n.get("pid"))
    return "name:%s|%s" % (n.get("projectName") or "", n.get("planSupplyDate") or "")


def update_notice_history(notices, live_at):
    path = os.path.join(STATUS, "notice_history.json")
    hist = load_json(path, {}) or {}
    if not isinstance(hist, dict):
        hist = {}
    init_mode = "__meta__" not in hist
    if init_mode:
        hist["__meta__"] = {"initialized_at": live_at}
    changes = []
    cutoff = (dt.datetime.now() - dt.timedelta(days=180)).strftime("%Y-%m-%d")
    cur_keys = set()
    for n in notices:
        n.pop("change_note", None)
        k = notice_key(n)
        n["notice_key"] = k
        cur_keys.add(k)
        rec = hist.get(k)
        plan = n.get("planSupplyDate") or ""
        st = n.get("status") or ""
        if isinstance(rec, dict):
            fs = rec.get("first_seen") or ""
            note = ""
            old_plan = rec.get("plan") or ""
            old_st = rec.get("status") or ""
            if old_plan and plan and old_plan != plan:
                note = "计划供应变更：%s → %s" % (old_plan, plan)
            elif old_st and st and old_st != st:
                note = "预告状态变更：%s → %s" % (old_st, st)
            if note:
                n["change_note"] = note
                changes.append({"key": k, "name": n.get("projectName"), "note": note})
            rec.update({"last_seen": live_at, "plan": plan, "status": st, "name": n.get("projectName") or ""})
            n["first_seen"] = fs
        else:
            fs = "" if init_mode else live_at
            hist[k] = {"first_seen": fs, "last_seen": live_at, "plan": plan,
                       "status": st, "name": n.get("projectName") or ""}
            n["first_seen"] = fs
        n["is_baseline"] = not bool(n["first_seen"])
    for k in list(hist.keys()):
        r = hist.get(k) or {}
        ls = str(r.get("last_seen") or "")[:10] if isinstance(r, dict) else ""
        if k not in cur_keys and ls and ls < cutoff:
            hist.pop(k, None)
    save_json(path, hist)
    return changes


def compute_first_seen(prev_fs):
    pf = dict(prev_fs) if isinstance(prev_fs, dict) else {}
    dt_first_seen = {}
    if not os.path.exists(DB_PATH):
        print("radar.db not found; keep existing project_first_seen map (%d entries)" % len(pf))
        return pf, dt_first_seen
    con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
    try:
        try:
            gmin = (con.execute("SELECT MIN(snap_at) FROM project_snapshots").fetchone() or [""])[0] or ""
            for pid, fs in con.execute("SELECT pid, MIN(snap_at) FROM project_snapshots GROUP BY pid").fetchall():
                fs = str(fs or "")
                if pid and fs and gmin and fs > gmin and (pid not in pf or fs < pf[pid]):
                    pf[str(pid)] = fs
        except Exception as e:
            print("project_snapshots first_seen skipped:", e)
        try:
            prows = con.execute("SELECT pid, substr(first_seen,1,16) FROM projects").fetchall()
            buckets = {}
            for pid, fs in prows:
                if fs:
                    buckets[fs] = buckets.get(fs, 0) + 1
            for pid, fs in prows:
                if pid and fs and buckets.get(fs, 0) < 60 and (str(pid) not in pf or fs < pf[str(pid)]):
                    pf[str(pid)] = fs
        except Exception as e:
            print("projects.first_seen skipped:", e)
        try:
            drows = con.execute("SELECT pid, dt_id, substr(first_seen,1,16) FROM door_types").fetchall()
            dbuckets = {}
            for pid, dt_id, fs in drows:
                if fs:
                    dbuckets[fs] = dbuckets.get(fs, 0) + 1
            for pid, dt_id, fs in drows:
                if pid and fs and dbuckets.get(fs, 0) < 120:
                    dt_first_seen["v2d|%s|%s" % (pid, dt_id)] = fs
        except Exception as e:
            print("dt_first_seen skipped:", e)
    finally:
        con.close()
    if len(pf) > 6000:
        keys = sorted(pf.keys(), key=lambda k: pf[k], reverse=True)[:6000]
        pf = {k: pf[k] for k in keys}
    save_json(os.path.join(STATUS, "project_first_seen.json"), pf)
    return pf, dt_first_seen


def main():
    extras_path = os.path.join(DATA, "extras.json")
    delta_path = os.path.join(DATA, "delta_prev.json")
    wp_path = os.path.join(DATA, "web_pack.json")
    extras = load_json(extras_path, {}) or {}
    delta = load_json(delta_path, {}) or {}
    wp = load_json(wp_path, {}) or {}

    notices = extras.get("notices") or []
    stamp = str(extras.get("snapshot_at") or extras.get("exported_at") or dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    changes = update_notice_history(notices, stamp)

    extras["notices"] = notices
    extras["notice_changes"] = changes[:30]
    save_json(extras_path, extras)
    # base_pack.json 若存在同步 notices（CI 中 merge.py 使用 base_pack 作内联兜底）
    bp_path = os.path.join(DATA, "base_pack.json")
    bp = load_json(bp_path, None)
    if isinstance(bp, dict) and "notices" in bp:
        bp["notices"] = notices
        save_json(bp_path, bp)

    prev_fs = load_json(os.path.join(STATUS, "project_first_seen.json"), {}) or {}
    pf, dtf = compute_first_seen(prev_fs)
    delta["project_first_seen"] = pf
    delta["dt_first_seen"] = dtf
    save_json(delta_path, delta)

    # 推送候选：新发现预告 + 变更预告 + 0→有房/新上架且可租>0 户型
    cand_notices = []
    for n in notices:
        if n.get("first_seen") or n.get("change_note"):
            cand_notices.append({
                "key": n.get("notice_key") or notice_key(n), "name": n.get("projectName") or "",
                "plan": n.get("planSupplyDate") or "", "status": n.get("status") or "",
                "addr": n.get("projectAddress") or "", "url": n.get("url") or SSB_FIND_URL,
                "first_seen": n.get("first_seen") or "", "change": n.get("change_note") or "",
            })
    prev_dt = delta.get("prev_dt") or {}
    cand_opps = []
    if prev_dt:
        for it in (wp.get("items") or []):
            d = it.get("detail_json") or {}
            avail = to_num(d.get("rentFlatNum"))
            if avail is None or avail <= 0:
                continue
            k = it.get("key")
            p0 = prev_dt.get(k)
            is_new_dt = p0 is None
            is_z2p = (p0 is not None and (p0.get("rentFlatNum") or 0) == 0)
            if not (is_new_dt or is_z2p):
                continue
            rl = to_num(d.get("rentLow"))
            pid = str(it.get("pid") or "")
            cand_opps.append({
                "key": k, "pid": pid, "project": it.get("project") or "未标注",
                "district": it.get("township") or "", "layout": it.get("layout") or d.get("doorTypeName") or "",
                "avail": int(avail), "rent_low": int(rl) if rl is not None else None,
                "kind": "新上架" if is_new_dt else "0→有房",
                "url": "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=%s&supplyWay=2&isQingnian=0" % pid,
            })
    cand_opps.sort(key=lambda x: -(x.get("avail") or 0))
    save_json(os.path.join(STATUS, "notify_candidates.json"), {
        "snap_at": stamp, "exported_at": stamp, "ssb_status_label": extras.get("ssb_status_label") or "",
        "notices": cand_notices, "opps": cand_opps[:60],
    })
    print("post_export_signals ok: notices=%d changes=%d first_seen_projects=%d candidates_n=%d opps=%d" % (
        len(notices), len(changes), len(pf), len(cand_notices), len(cand_opps)))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(0)