#!/usr/bin/env python3
"""上新预告 / 捡漏机会 / 官网新线索统一推送（Server酱 Turbo 主通道 + 兼容旧通道）。

开放多用户原则：
- 推送候选（status/notify_candidates.json）只含客观事实，代码里不内置面积/租金/排除区等个人限制条件。
- 维护者兜底推送（全局 SERVERCHAN_KEY）：偏好从 housing-radar-web/push_preferences.json 读取，状态沿用顶层 seen_*。
- 个人云订阅推送：仓库配置 SUPABASE_SERVICE_ROLE_KEY 后，读取 profiles 中 preferences.push.enabled=true 的档案，
  按每个人各自的 preferences 过滤、推送到各自的 preferences.push.serverchan_key；状态按档案哈希隔离存 status/notify_state.json 的 subs，
  配额按 SendKey 哈希隔离存 status/serverchan_quota.json 的 by_key（绝不把明文 SendKey 写进 git 状态文件）。
- 共同遵守：22:00-08:00 夜间不推且不推进已读（早 8 点后合并补推）；Server酱 每 key 每日最多 5 条（code==0 才算成功）；
  发送失败不推进已读；Cookie 失效/降级（RADAR_DEGRADED=1）不推捡漏机会。
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import radar_rules as rr  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
STATUS = os.environ.get("RADAR_STATUS_DIR") or os.path.join(os.path.dirname(BASE), "status")
STATE_PATH = os.path.join(STATUS, "notify_state.json")
CAND_PATH = os.path.join(STATUS, "notify_candidates.json")
PUSH_PREF_PATH = os.path.join(BASE, "push_preferences.json")
QUIET_H_START, QUIET_H_END = 22, 8
SERVERCHAN_DAILY_LIMIT = int(os.environ.get("SERVERCHAN_DAILY_LIMIT", "5"))
MAX_GO_ITEMS = int(os.environ.get("MAX_GO_ITEMS", "12"))
MAX_PUSH_ITEMS = int(os.environ.get("MAX_PUSH_ITEMS", "6"))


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


def in_quiet_hours(now=None):
    return rr.in_quiet_hours(now)


def load_quota_state():
    d = load_json(os.path.join(STATUS, "serverchan_quota.json"), {}) or {}
    return d if isinstance(d, dict) else {}


def key_hash(key):
    return hashlib.sha256(str(key or "").encode("utf-8")).hexdigest()[:16]


def key_quota_used_today(qs, key=None):
    today = time.strftime("%Y-%m-%d")
    if key is None:
        return int(qs.get("count") or 0) if qs.get("date") == today else 0
    by = qs.get("by_key") if isinstance(qs.get("by_key"), dict) else {}
    rec = by.get(key_hash(key)) or {}
    return int(rec.get("count") or 0) if rec.get("date") == today else 0


def quota_left_today(key=None):
    return max(0, SERVERCHAN_DAILY_LIMIT - key_quota_used_today(load_quota_state(), key))


def record_quota_sent(sent_count, key=None):
    if sent_count <= 0:
        return
    qs = load_quota_state()
    today = time.strftime("%Y-%m-%d")
    if key is None:
        cur = int(qs.get("count") or 0) if qs.get("date") == today else 0
        qs["date"], qs["count"] = today, cur + sent_count
    else:
        by = qs.get("by_key") if isinstance(qs.get("by_key"), dict) else {}
        kid = key_hash(key)
        rec = by.get(kid) if isinstance(by.get(kid), dict) else {}
        cur = int(rec.get("count") or 0) if rec.get("date") == today else 0
        by[kid] = {"date": today, "count": cur + sent_count}
        qs["by_key"] = by
    save_json(os.path.join(STATUS, "serverchan_quota.json"), qs)


def http_json(url, method="GET", headers=None, payload=None, timeout=12):
    body = None
    hd = {"User-Agent": "sh-rent-radar/1.0"}
    if headers:
        hd.update(headers)
    if payload is not None:
        body = urllib.parse.urlencode(payload).encode("utf-8") if isinstance(payload, dict) else payload
        hd.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, method=method, headers=hd)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except ValueError:
            return {"_raw": raw[:200]}


def send_serverchan(title, text, send_key=None):
    key = (send_key or os.environ.get("SERVERCHAN_KEY") or "").strip()
    if not key:
        return False, "no SERVERCHAN_KEY"
    u = "https://sctapi.ftqq.com/%s.send" % urllib.parse.quote(key)
    try:
        r = http_json(u, method="POST", payload={"title": title[:64], "desp": text[:6000]})
        ok = r.get("code") == 0
        return ok, json.dumps(r, ensure_ascii=False)[:200]
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def broadcast(title, text, only_keys=None):
    """向启用的渠道发送；only_keys 指定仅向某 SendKey 发（个人订阅），不传则按配置通道发（维护者兜底）。"""
    results = {}
    if only_keys is not None:
        ok, msg = send_serverchan(title, text, send_key=only_keys)
        return {"serverchan": (ok, msg)} if ok else {"serverchan": (False, msg)}
    chs = (os.environ.get("NOTIFY_CHANNELS") or "serverchan").split(",")
    for ch in [c.strip() for c in chs if c.strip()]:
        if ch == "serverchan":
            results[ch] = send_serverchan(title, text)
    if not results:
        results["serverchan"] = (False, "no enabled channel")
    return results


def load_maintainer_pref():
    cfg = load_json(PUSH_PREF_PATH, {}) or {}
    return rr.normalize_preferences(cfg.get("preferences") or {})


def supabase_cfg_for_backend():
    url = os.environ.get("SUPABASE_URL") or ""
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_SERVICE_KEY") or ""
    if not url:
        txt = ""
        try:
            with open(os.path.join(BASE, "config.js"), encoding="utf-8") as f:
                txt = f.read()
        except OSError:
            pass
        m = re.search(r'supabaseUrl\s*:\s*"([^"]+)"', txt)
        url = m.group(1) if m else ""
    return url.strip(), key.strip()


def fetch_cloud_subscribers():
    """读取开启个人推送的云端档案；失败仅打日志返回 []，不影响维护者推送。"""
    url, skey = supabase_cfg_for_backend()
    if not url or not skey:
        return []
    try:
        req = urllib.request.Request(
            url.rstrip("/") + "/rest/v1/profiles?select=id,is_active,name,preferences",
            headers={"apikey": skey, "Authorization": "Bearer " + skey})
        with urllib.request.urlopen(req, timeout=15) as resp:
            rows = json.loads(resp.read().decode("utf-8", errors="replace"))
        out = []
        for r in rows if isinstance(rows, list) else []:
            pref = rr.normalize_preferences(r.get("preferences") or {})
            pp = pref.get("push") or {}
            if r.get("is_active") is False or not pp.get("enabled"):
                continue
            skey_u = str(pp.get("serverchan_key") or "").strip()
            if not skey_u:
                continue
            out.append({"id": str(r.get("id") or ""), "name": r.get("name") or "我的档案", "pref": pref, "key": skey_u})
        return out
    except Exception as e:
        print("cloud subscribers fetch failed (skip personal push):", type(e).__name__, str(e)[:200])
        return []


def _match_opp(o, pref):
    return rr.match_item_pref({
        "bclass": o.get("bclass") or rr.bedroom_class(o.get("layout")),
        "district_hay": "%s %s" % (o.get("district") or "", o.get("project") or ""),
        "area_low": o.get("area_low"), "area_high": o.get("area_high"),
        "rent_low": o.get("rent_low"), "rent_high": o.get("rent_high"),
    }, pref)["ok"]


def compute_personal_digest(cand, st, pref, now_s):
    """纯函数：根据个人偏好和该用户历史已读状态 st 计算待推内容（不修改传入 st）。"""
    pp = pref.get("push") or {}
    n_pool = cand.get("notices") or []
    new_not, chg_not = [], []
    if pp.get("notices", True):
        for n in n_pool:
            if not rr.match_notice_pref(n, pref):
                continue
            k = str(n.get("key") or "")
            if not k or k in st["seen_n"]:
                continue
            if n.get("change"):
                chg_not.append(n)
            else:
                new_not.append(n)
        new_not.sort(key=lambda x: x.get("first_seen") or "", reverse=True)
        chg_not.sort(key=lambda x: x.get("first_seen") or "", reverse=True)

    opps = []
    # 机会列表是否可用由调用方通过 cand["opps_allowed"] 控制（Cookie 失效/降级时强制 False）
    if pp.get("opps", True) and cand.get("opps_allowed", False):
        cutoff_ms = (time.time() - 3600.0 * float(pp.get("opp_cooldown_hours", 24))) * 1000.0
        for o in cand.get("opps") or []:
            if str(o.get("key")) in st["seen_opp"] or not _match_opp(o, pref):
                continue
            pid = str(o.get("pid") or "")
            last_ts = float(st["opp_proj_last"].get(pid) or 0)
            if last_ts and last_ts * 1000.0 > cutoff_ms:
                continue
            opps.append(o)
        opps.sort(key=lambda x: -(x.get("avail") or 0))

    gov_items = []
    if pp.get("gov_web", True):
        for g in cand.get("gov_web") or []:
            k = str(g.get("key") or "")
            if not k or k in st["seen_gov"]:
                continue
            if rr.match_gov_lead_pref(g, pref):
                gov_items.append(g)
        gov_items.sort(key=lambda x: x.get("publish_date") or "", reverse=True)

    return {
        "new_not": new_not, "chg_not": chg_not, "opps": opps, "gov": gov_items,
        "n_new": len(new_not), "n_chg": len(chg_not), "n_opp": len(opps), "n_gov": len(gov_items),
    }


def build_digest_message(d, pref, first_welcome=False):
    n_new, n_chg, n_opp, n_gov = d["n_new"], d["n_chg"], d["n_opp"], d["n_gov"]
    summary = rr.pref_summary_text(pref)
    if first_welcome:
        title = "保租房偏好推送已开通"
        body = "✅ 已按你在「设置」页保存的偏好开通个人推送。\n\n当前偏好：%s\n\n当前库内符合你偏好的存量（已记入基线、不作为新增重推）：在架/新发预告参考 %d 条、符合偏好可租机会约 %d 个、官网线索 %d 条。\n之后只推新增匹配项，22:00–08:00 夜间不推（次日 8 点后合并补推），每 SendKey 每日最多 5 条。\n可在「设置」页随时修改偏好或关闭个人推送。" % (
            summary, n_new, n_opp, n_gov)
        return title, body
    parts, tparts = [], []
    t_title = ""
    if n_new or n_chg:
        tparts.append("上新/变更%d" % (n_new + n_chg))
    if n_opp:
        tparts.append("捡漏%d" % n_opp)
    if n_gov:
        tparts.append("官网线索%d" % n_gov)
    title = "｜".join(tparts) if tparts else "保租房提醒"
    title += "（按你的偏好）"
    show_n = (d["new_not"] + d["chg_not"])[:MAX_PUSH_ITEMS]
    if show_n:
        body_parts = []
        for n in show_n:
            if n.get("change"):
                body_parts.append("【%s】%s（%s，变更：%s）" % (n.get("source") or "供应", n.get("name") or "", n.get("plan") or "时间待定", n.get("change") or ""))
            else:
                body_parts.append("【%s】%s（%s，%s）" % (n.get("source") or "供应", n.get("name") or "", n.get("plan") or "时间待定", (n.get("addr") or "")[:40]))
        parts.append("### 新增/变更供应预告\n" + "\n".join(body_parts) + ("\n（另有 %d 条未展开，详见作战台）" % max(0, n_new + n_chg - len(show_n)) if n_new + n_chg > len(show_n) else ""))
    show_o = d["opps"][:MAX_GO_ITEMS]
    if show_o:
        olines = []
        for o in show_o:
            lay = str(o.get("layout") or "")[:14]
            al, ah = o.get("area_low"), o.get("area_high")
            a_txt = (("%.0f" % al) if al is not None else "?") + ("–%.0f" % ah if (ah and ah != al) else "")
            rl = o.get("rent_low")
            qnote = "；带青年安居标签" if o.get("qnaj") else ""
            olines.append("- %s｜%s（%s，%s㎡）起租约 ¥%s/月｜可租 %s 套、轮候 %s 人%s（电话 %s）\n  [去随申办详情](%s)" % (
                o.get("project") or "未标注", lay, o.get("district") or "", a_txt, rl or "?", o.get("avail"), o.get("turn"), qnote, o.get("tel") or "页面查", o.get("url") or ""))
        parts.append("### 捡漏机会（%s）\n%s" % (summary, "\n".join(olines)))
    show_g = d["gov"][:4]
    if show_g:
        glines = []
        for g in show_g:
            a_txt = ""
            if g.get("area_low") is not None:
                a_txt = "二房面积 %s㎡，" % (("%s" % int(g["area_low"])) if g.get("area_high") == g.get("area_low") else ("%s–%s" % (g.get("area_low"), g.get("area_high"))))
            r_txt = ("月租约 %s 元" % g.get("rent_low")) if g.get("rent_low") is not None else ""
            glines.append("- %s（%s 发布，%s）：%s%s [官网原文](%s) 电话：%s" % (
                g.get("name") or g.get("title"), g.get("publish_date") or "", g.get("district") or "", a_txt, r_txt, g.get("url") or "", " / ".join(g.get("tels") or []) or "原文查"))
        parts.append("### 政府官网新线索（附原文核实）\n" + "\n".join(glines))
    body = ("当前偏好：%s\n\n" % summary) + "\n\n".join(parts) + "\n\n点击详情需随申办登录态；数据以官方页面与电话核实为准。"
    return title, body


def apply_digest_to_state(d, st, now_s):
    for n in d["new_not"] + d["chg_not"]:
        k = str(n.get("key") or "")
        if k:
            st["seen_n"].add(k)
        if n.get("change"):
            st["seen_chg"].add(k)
    for o in d["opps"]:
        k = str(o.get("key") or "")
        if k:
            st["seen_opp"].add(k)
        pid = str(o.get("pid") or "")
        if pid:
            st["opp_proj_last"][pid] = int(time.time())
    for g in d["gov"]:
        k = str(g.get("key") or "")
        if k:
            st["seen_gov"].add(k)
    st["seen_n"] = set(sorted(st["seen_n"])[-3000:])
    st["seen_chg"] = set(sorted(st["seen_chg"])[-2000:])
    st["seen_opp"] = set(sorted(st["seen_opp"])[-5000:])
    st["seen_gov"] = set(sorted(st["seen_gov"])[-2000:])
    st["opp_proj_last"] = dict(sorted(st["opp_proj_last"].items(), key=lambda kv: kv[1])[-3000:])
    st["last_push_at"] = now_s
    st["last_items"] = [x.get("name") for x in (d["new_not"][:3] + d["chg_not"][:3])]


def main():
    now = time.localtime()
    now_s = time.strftime("%Y-%m-%d %H:%M")
    cand = load_json(CAND_PATH, None)
    if not isinstance(cand, dict):
        print("no notify_candidates.json, skip")
        return
    # Cookie 失效或降级：绝不推捡漏机会（机会仍可能在页面上看历史缓存，但推送严格禁发）
    cand_for_match = dict(cand)
    cand_for_match["opps_allowed"] = os.environ.get("RADAR_DEGRADED") != "1" and bool(cand.get("opps"))

    st = load_json(STATE_PATH, None)
    if not isinstance(st, dict):
        st = {}
    st.setdefault("seen_n", [])
    st.setdefault("seen_chg", [])
    st.setdefault("seen_opp", [])
    st.setdefault("seen_gov", [])
    st.setdefault("opp_proj_last", {})
    st.setdefault("gov_seeded", False)
    st["seen_n"] = set(st["seen_n"])
    st["seen_chg"] = set(st["seen_chg"])
    st["seen_opp"] = set(st["seen_opp"])
    st["seen_gov"] = set(st["seen_gov"])
    save_state_needed = False

    # ---------- 1) 云端个人订阅推送（按各自偏好、各自 SendKey） ----------
    subs = fetch_cloud_subscribers()
    if subs:
        subs_state = st.get("subs") if isinstance(st.get("subs"), dict) else {}
        for sub in subs:
            sid = "sub_" + hashlib.sha256(sub["id"].encode("utf-8")).hexdigest()[:16]
            ss = subs_state.get(sid) if isinstance(subs_state.get(sid), dict) else None
            if ss is None:
                # 首次开通：建基线不推历史存量，只发 1 条开通确认（失败也不反复重发欢迎语）
                seed_st = {"seen_n": set(), "seen_chg": set(), "seen_opp": set(), "seen_gov": set(), "opp_proj_last": {}}
                d0 = compute_personal_digest(cand_for_match, seed_st, sub["pref"], now_s)
                apply_digest_to_state(d0, seed_st, now_s)
                new_ss = {
                    "seen_n": sorted(seed_st["seen_n"]), "seen_chg": sorted(seed_st["seen_chg"]),
                    "seen_opp": sorted(seed_st["seen_opp"]), "seen_gov": sorted(seed_st["seen_gov"]),
                    "opp_proj_last": seed_st["opp_proj_last"], "last_push_at": now_s, "welcomed": False,
                }
                ok = False
                if in_quiet_hours(now):
                    print("personal welcome held by quiet hours:", sid)
                elif key_quota_used_today(load_quota_state(), sub["key"]) >= SERVERCHAN_DAILY_LIMIT:
                    print("personal welcome held by daily quota:", sid)
                else:
                    ok, _ = send_serverchan(*build_digest_message(d0, sub["pref"], first_welcome=True), send_key=sub["key"])
                    print("personal welcome", sid, "ok=", ok)
                    if ok:
                        record_quota_sent(1, sub["key"])
                        new_ss["welcomed"] = True
                        new_ss["last_push_at"] = now_s
                subs_state[sid] = new_ss
                save_state_needed = True
                continue

            # 已开通订阅：夜间静默与配额耗尽时不推进已读
            work_st = {
                "seen_n": set(ss.get("seen_n") or []), "seen_chg": set(ss.get("seen_chg") or []),
                "seen_opp": set(ss.get("seen_opp") or []), "seen_gov": set(ss.get("seen_gov") or []),
                "opp_proj_last": dict(ss.get("opp_proj_last") or {}),
                "last_push_at": ss.get("last_push_at") or "", "last_items": [],
            }
            d = compute_personal_digest(cand_for_match, work_st, sub["pref"], now_s)
            total_new = d["n_new"] + d["n_chg"] + d["n_opp"] + d["n_gov"]
            if total_new == 0:
                continue
            if in_quiet_hours(now):
                print("personal digest held by quiet hours:", sid, total_new)
                continue
            if key_quota_used_today(load_quota_state(), sub["key"]) >= SERVERCHAN_DAILY_LIMIT:
                print("personal digest held by quota:", sid, total_new)
                continue
            title, body = build_digest_message(d, sub["pref"])
            ok, info = send_serverchan(title, body, send_key=sub["key"])
            print("personal digest", sid, "items=", total_new, "ok=", ok, info[:80])
            if ok:
                record_quota_sent(1, sub["key"])
                apply_digest_to_state(d, work_st, now_s)
                subs_state[sid] = {
                    "seen_n": sorted(work_st["seen_n"]), "seen_chg": sorted(work_st["seen_chg"]),
                    "seen_opp": sorted(work_st["seen_opp"]), "seen_gov": sorted(work_st["seen_gov"]),
                    "opp_proj_last": work_st["opp_proj_last"], "last_push_at": work_st["last_push_at"],
                    "welcomed": True,
                }
                save_state_needed = True
            else:
                print("personal push failed, state NOT advanced:", sid)
        st["subs"] = subs_state

    # ---------- 2) 维护者全局 SERVERCHAN_KEY 兜底推送（偏好读取 push_preferences.json） ----------
    pref = load_maintainer_pref()
    pp = pref.get("push") or {}
    new_not, chg_not = [], []
    if pp.get("notices", True):
        for n in cand.get("notices") or []:
            if not rr.match_notice_pref(n, pref):
                continue
            k = str(n.get("key") or "")
            if not k or k in st["seen_n"]:
                continue
            if n.get("change"):
                chg_not.append(n)
            else:
                new_not.append(n)
        new_not.sort(key=lambda x: x.get("first_seen") or "", reverse=True)
        chg_not.sort(key=lambda x: x.get("first_seen") or "", reverse=True)

    # 首次运行初始化：把当前存量预告标为已读，不轰炸历史存量
    if not st.get("initialized"):
        for n in cand.get("notices") or []:
            if n.get("key"):
                st["seen_n"].add(str(n.get("key")))
        new_not, chg_not = [], []
        st["initialized"] = True
        save_state_needed = True

    opps = []
    if pp.get("opps", True) and cand_for_match["opps_allowed"]:
        cutoff_ms = (time.time() - 3600.0 * float(pp.get("opp_cooldown_hours", 24))) * 1000.0
        for o in cand.get("opps") or []:
            if str(o.get("key")) in st["seen_opp"] or not _match_opp(o, pref):
                continue
            pid = str(o.get("pid") or "")
            last_ts = float(st["opp_proj_last"].get(pid) or 0)
            if last_ts and last_ts * 1000.0 > cutoff_ms:
                continue
            opps.append(o)
        opps.sort(key=lambda x: -(x.get("avail") or 0))

    gov_items = []
    if pp.get("gov_web", True):
        for g in cand.get("gov_web") or []:
            k = str(g.get("key") or "")
            if not k or k in st["seen_gov"]:
                continue
            if rr.match_gov_lead_pref(g, pref):
                gov_items.append(g)
        gov_items.sort(key=lambda x: x.get("publish_date") or "", reverse=True)

    # 首次 gov_web 基线：存量只入已读不推送
    if not st.get("gov_seeded"):
        for g in cand.get("gov_web") or []:
            if g.get("key"):
                st["seen_gov"].add(str(g.get("key")))
        gov_items = []
        st["gov_seeded"] = True
        save_state_needed = True

    total_new = len(new_not) + len(chg_not) + len(opps) + len(gov_items)
    if total_new == 0:
        if save_state_needed:
            st["seen_n"] = sorted(st["seen_n"])[-3000:]
            st["seen_gov"] = sorted(st["seen_gov"])[-2000:]
            st["seen_opp"] = sorted(st["seen_opp"])[-5000:]
            st["seen_chg"] = sorted(st["seen_chg"])[-2000:]
            save_json(STATE_PATH, st)
            print("notify state saved (no push)")
        else:
            print("notify_update: nothing new to push")
        return

    if in_quiet_hours(now):
        print("in quiet hours, hold %d items without advancing seen state" % total_new)
        if save_state_needed:
            st["seen_n"] = sorted(st["seen_n"])[-3000:]
            st["seen_gov"] = sorted(st["seen_gov"])[-2000:]
            save_json(STATE_PATH, st)
        return

    quota_used = key_quota_used_today(load_quota_state(), None)
    if quota_used >= SERVERCHAN_DAILY_LIMIT:
        print("serverchan daily quota used up (%d/%d), hold %d items" % (quota_used, SERVERCHAN_DAILY_LIMIT, total_new))
        if save_state_needed:
            st["seen_n"] = sorted(st["seen_n"])[-3000:]
            st["seen_gov"] = sorted(st["seen_gov"])[-2000:]
            save_json(STATE_PATH, st)
        return

    d_maint = {"new_not": new_not, "chg_not": chg_not, "opps": opps, "gov": gov_items,
               "n_new": len(new_not), "n_chg": len(chg_not), "n_opp": len(opps), "n_gov": len(gov_items)}
    title, body = build_digest_message(d_maint, pref)
    res = broadcast(title, body)
    any_ok = any(ok for ok, _ in res.values())
    for ch, (ok, info) in res.items():
        print("channel", ch, "ok=", ok, info[:120])
    if any_ok:
        record_quota_sent(1, None)
        apply_digest_to_state(d_maint, st, now_s)
    else:
        print("all channels failed, seen_* NOT advanced")

    st["seen_n"] = sorted(st["seen_n"])[-3000:]
    st["seen_gov"] = sorted(st["seen_gov"])[-2000:]
    st["seen_opp"] = sorted(st["seen_opp"])[-5000:]
    st["seen_chg"] = sorted(st["seen_chg"])[-2000:]
    st["opp_proj_last"] = dict(sorted(st["opp_proj_last"].items(), key=lambda kv: kv[1])[-3000:])
    save_json(STATE_PATH, st)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(0)
