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
import re
import sqlite3
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import radar_rules as rr  # noqa: E402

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

    # 明珠与随申办同盘归并（前端与推送共用同一 mirror_pid），并给明珠卡片打阶梯价/二房套数标签
    wp_projects = (wp or {}).get("projects") or {}
    pd_notices_total = pd_mirrored = 0
    for n in notices:
        n["bed2"] = rr.second_bedroom_count(n.get("layout"))
        if n.get("source") == "lease_home_pd":
            mp = rr.find_ssb_mirror(n, wp_projects)
            n["mirror_pid"] = mp
            n["ladder"] = rr.is_ladder_price(n.get("planRentLevel"))
            pd_notices_total += 1
            if mp:
                pd_mirrored += 1
        else:
            n["mirror_pid"] = str(n.get("pid") or "") if rr.is_ssb_project_key(n.get("pid"), wp_projects) else ""
            n["ladder"] = False
    extras["notices"] = notices
    extras["notice_changes"] = changes[:30]
    extras["notice_stats"] = {
        "ssb_native": len([n for n in notices if n.get("source") == "ssb_notice"]),
        "pd_total": pd_notices_total,
        "pd_mirrored": pd_mirrored,
        "pd_unlisted": pd_notices_total - pd_mirrored,
    }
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

    # 推送候选（只导出客观事实与信号触发，不内置任何个人偏好门槛；偏好过滤统一在 notify_update.py 按用户偏好执行）：
    # 1）预告剔除已上随申办的明珠镜像 + 随申办原生公告；
    # 2）可租机会仅保留客观信号（新上架或 0→有房、rentFlatNum>0），且随申办 Cookie 正常且非降级兜底时才生成，防冻结缓存误报。
    cand_notices = []
    for n in notices:
        if not (n.get("first_seen") or n.get("change_note")):
            continue
        if n.get("source") == "lease_home_pd" and n.get("mirror_pid"):
            continue
        ndist = str(n.get("projectDistrict") or "")
        if not ndist and (n.get("mirror_pid") or n.get("pid")):
            ndist = str((wp_projects.get(str(n.get("mirror_pid") or n.get("pid"))) or {}).get("projectDistrict") or "")
        if not ndist:
            m_nd = re.search(r"(浦东新|黄浦|徐汇|长宁|静安|普陀|虹口|杨浦|闵行|宝山|嘉定|金山|松江|青浦|奉贤|崇明)(?:区)?", str(n.get("projectAddress") or ""))
            if m_nd:
                ndist = m_nd.group(1) if m_nd.group(1).endswith("区") else m_nd.group(1) + "区"
                if ndist == "浦东新区区":
                    ndist = "浦东新区"
        cand_notices.append({
            "key": n.get("notice_key") or notice_key(n), "name": n.get("projectName") or "",
            "source": n.get("source") or "", "district": ndist,
            "plan": n.get("planSupplyDate") or "", "status": n.get("status") or "",
            "addr": n.get("projectAddress") or "", "url": n.get("url") or SSB_FIND_URL,
            "tel": n.get("contact") or "", "rent_raw": str(n.get("planRentLevel") or "")[:120],
            "ladder": bool(n.get("ladder")), "bed2": n.get("bed2") or 0,
            "first_seen": n.get("first_seen") or "", "change": n.get("change_note") or "",
        })
    prev_dt = delta.get("prev_dt") or {}
    cand_opps = []
    ssb_ok = str(extras.get("ssb_status") or "") == "ok" and os.environ.get("RADAR_DEGRADED") != "1"
    if ssb_ok and prev_dt:
        for it in (wp.get("items") or []):
            lay0 = str(it.get("layout") or "")
            bc = str(it.get("bclass") or "") or rr.bedroom_class(lay0)
            dist = str(it.get("projectDistrict") or it.get("township") or "")
            d = it.get("detail_json") or {}
            avail = to_num(d.get("rentFlatNum"))
            if avail is None or avail <= 0:
                continue
            al, ah = to_num(d.get("areaLow")), to_num(d.get("areaHigh"))
            rl = to_num(d.get("rentLow"))
            rh = to_num(d.get("rentHigh"))
            k = it.get("key")
            p0 = prev_dt.get(k)
            is_new_dt = p0 is None
            is_z2p = (p0 is not None and (p0.get("rentFlatNum") or 0) == 0)
            if not (is_new_dt or is_z2p):
                continue
            pid = str(it.get("pid") or "")
            pj = wp_projects.get(pid) or {}
            cand_opps.append({
                "key": k, "pid": pid, "project": it.get("project") or "未标注",
                "district": dist, "layout": it.get("layout") or d.get("doorTypeName") or "", "bclass": bc,
                "avail": int(avail), "turn": int(to_num(d.get("turnPersonNum")) or 0),
                "area_low": al, "area_high": ah if ah is not None else al,
                "rent_low": (int(rl) if rl is not None else None), "rent_high": (int(rh) if rh is not None else (int(rl) if rl is not None else None)),
                "qnaj": rr.has_qnaj_tag(pj), "tel": pj.get("projectTel") or "",
                "kind": "新上架" if is_new_dt else "0→有房",
                "url": "https://zwdt.sh.gov.cn/smzy/sh_zf_onething_mobile/rent-house/assurance-info?projectId=%s&supplyWay=2&isQingnian=0" % pid,
            })
    cand_opps.sort(key=lambda x: -(x.get("avail") or 0))
    save_json(os.path.join(STATUS, "notify_candidates.json"), {
        "snap_at": stamp, "exported_at": stamp, "ssb_status_label": extras.get("ssb_status_label") or "",
        "notices": cand_notices, "opps": cand_opps[:2000],
    })
    print("post_export_signals ok: notices=%d changes=%d first_seen_projects=%d candidates_n=%d opps=%d" % (
        len(notices), len(changes), len(pf), len(cand_notices), len(cand_opps)))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(0)