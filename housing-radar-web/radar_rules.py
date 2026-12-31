#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共享业务规则（纯标准库）：
- 明珠（浦东人才安居/TF works 转采）与随申办同盘归并；
- “新青年就业安居”标签与人才阶梯参考价识别；
- 二房可租 rentFlatNum / 轮候 turnPersonNum / 面积≥60 / 租金≤7000 口径汇总；
- 22:00–08:00 夜间静默判断与 Server酱 共享日配额（免费版约 5 条/天）。
"""
import datetime
import json
import os
import re

BJ_TZ = datetime.timezone(datetime.timedelta(hours=8))
QUIET_START_HOUR = int(os.environ.get("RADAR_QUIET_START", "22"))  # 22:00 起不推
QUIET_END_HOUR = int(os.environ.get("RADAR_QUIET_END", "8"))       # 08:00 恢复推送
QUOTA_FILE = "serverchan_quota.json"
SERVERCHAN_DAILY_LIMIT = int(os.environ.get("SERVERCHAN_DAILY_LIMIT", "5"))

# 明珠(pd)预告 ↔ 随申办 pid 白名单（均已按路名+门牌号及户型结构核实）
PD_SSB_MIRROR_MAP = {
    "210": "5155",  # 城方·周浦璟煦社区 ↔ 璟煦公寓
    "216": "5308",  # 浦东民邸·海华智源庭 ↔ 浦东名邸·海华智源庭
    "224": "5305",  # 浦东民邸·森兰海天名筑 ↔ 浦东名邸·森兰海天名筑
    "217": "5306",  # 浦东民邸·浦发上品 ↔ 浦东名邸·浦发上品
    "223": "5426",  # 浦东民邸·高悦华庭 ↔ 浦东名邸·高悦华庭
    "231": "5398",  # 筑寓·高行居 ↔ 筑寓 高行居
    "211": "5105",  # 鑫居·花木苗桐佳苑 ↔ 鑫居●花木苗桐佳苑
    "220": "5204",  # 筑寓·金桥居 ↔ 筑寓 金桥居
}

PHASE_RE = re.compile(r"[一二三四五六1-6]\s*期")


def now_bj():
    return datetime.datetime.now(BJ_TZ)


def in_quiet_hours(now=None):
    """22:00（含）至次日 08:00（不含）为夜间静默时段，不往外推送。"""
    dt = now or now_bj()
    h = dt.hour
    if QUIET_START_HOUR > QUIET_END_HOUR:
        return h >= QUIET_START_HOUR or h < QUIET_END_HOUR
    return QUIET_START_HOUR <= h < QUIET_END_HOUR


def read_quota(status_dir):
    today = now_bj().strftime("%Y-%m-%d")
    d = {}
    try:
        with open(os.path.join(status_dir, QUOTA_FILE), encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    if d.get("date") != today:
        d = {"date": today, "count": 0}
    return d


def quota_left(status_dir):
    q = read_quota(status_dir)
    return max(0, SERVERCHAN_DAILY_LIMIT - int(q.get("count") or 0))


def record_quota_sent(status_dir, n=1):
    """成功发出 Server酱 消息后登记用量（立即落盘供同任务下一个脚本读取）。"""
    q = read_quota(status_dir)
    q["count"] = int(q.get("count") or 0) + n
    os.makedirs(status_dir, exist_ok=True)
    path = os.path.join(status_dir, QUOTA_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(q, f, ensure_ascii=False)
    os.replace(tmp, path)
    return q


def norm_core_name(s):
    s = str(s or "").strip().replace("民邸", "名邸")
    s = re.sub(r"[（(]\s*预供应\s*[）)]", "", s)
    s = re.sub(r"^(上海市)?(浦东新区|浦东)", "", s)
    s = re.sub(r"^浦东名邸", "", s)
    s = re.sub(r"(公寓社区|租赁社区|保租房社区|保障性住房|保障性住房|公寓|社区|住宅|项目)$", "", s)
    s = re.sub(r"[\s·●•・丨|丨,，。.\-—_/\\（）()【】\[\]\"'“”‘’:：]+", "", s)
    return s


def phase_of(s):
    return tuple(sorted(set(x.replace(" ", "") for x in PHASE_RE.findall(str(s or "")))))


def extract_roads_menpai(addr):
    out = []
    re_str = r"([\u4e00-\u9fa5]{2,8}(?:路|街|大道))\s*(\d{1,5})\s*弄"
    for road, num in re.findall(re_str, str(addr or "")):
        pair = road + "|" + num
        if pair not in out:
            out.append(pair)
    return out


def is_ssb_project_key(pid, projects):
    if not pid:
        return False
    pr = projects.get(str(pid)) or {}
    return bool(pr) and pr.get("src") != "明珠在线"


def name_matches(name_a, addr_a, name_b, addr_b):
    """严格名称/路弄匹配：双方均写期数时必须一致；双方均有路弄时至少一个弄号重合，防止同路不同弄误并。"""
    pa, pb = phase_of(name_a), phase_of(name_b)
    if pa and pb and pa != pb:
        return False
    ra, rb = extract_roads_menpai(addr_a), extract_roads_menpai(addr_b)
    if ra and rb and not set(ra).intersection(rb):
        return False
    ca, cb = norm_core_name(name_a), norm_core_name(name_b)
    if not ca or not cb:
        return False
    if ca == cb and len(ca) >= 2:
        return True
    if len(ca) >= 3 and len(cb) >= 3 and (ca in cb or cb in ca):
        return True
    return False


def find_ssb_mirror(notice, projects):
    """返回该预告对应的随申办项目 pid 字符串（未匹配则空串）。"""
    projects = projects or {}
    if not notice:
        return ""
    if notice.get("source") == "ssb_notice":
        pid = str(notice.get("pid") or "")
        return pid if is_ssb_project_key(pid, projects) else ""
    if notice.get("source") != "lease_home_pd":
        return ""
    pd_pid = str(notice.get("pid") or "").replace("pd:", "")
    wl = PD_SSB_MIRROR_MAP.get(pd_pid, "")
    if wl and is_ssb_project_key(wl, projects):
        return wl
    nname = notice.get("projectName") or notice.get("name") or ""
    naddr = notice.get("projectAddress") or notice.get("addr") or ""
    exact = []
    for k, p in projects.items():
        if (p or {}).get("src") != "随申办":
            continue
        pn = p.get("projectName") or ""
        paddr = p.get("projectLocation") or p.get("projectAddress") or ""
        pa, pb = phase_of(nname), phase_of(pn)
        if pa and pb and pa != pb:
            continue
        ra, rb = extract_roads_menpai(naddr), extract_roads_menpai(paddr)
        if ra and rb and not set(ra).intersection(rb):
            continue
        cn, cp = norm_core_name(nname), norm_core_name(pn)
        if cn and cp and len(cn) >= 3 and cn == cp:
            exact.append(str(k))
    # 只接受唯一完全同名（核心名归一后全等），不做子串模糊并盘，避免把同路/同名不同期预供应藏掉
    if len(exact) == 1:
        return exact[0]
    return ""


def has_qnaj_tag(proj):
    """项目是否带“新青年就业安居”标签（tags 字符串或 badges 列表）。"""
    proj = proj or {}
    tags = proj.get("tags")
    if isinstance(tags, str) and "新青年就业安居" in tags:
        return True
    badges = proj.get("badges") or []
    if isinstance(badges, list) and any("新青年就业安居" in str(b) for b in badges):
        return True
    return "新青年就业安居" in str(proj.get("chips") or "")


def is_ladder_price(text):
    """识别明珠/人才安居“首年 0 元/502 元起、逐年递增”的补贴阶梯价，而非普通保租房备案价。"""
    s = str(text or "")
    return ("首年" in s) or ("次年" in s) or ("第二年" in s) or bool(re.search(r"(^|\s|:|：)0\s*[-~～]\s*\d+\s*元", s))


def second_bedroom_count(layout_text):
    """从“二室一厅35套、一室户102套”原文里提取二房总套数（不估算面积）。"""
    s = str(layout_text or "")
    total = 0
    for seg in re.split(r"[、,，；;]", s):
        if ("二室" not in seg) and ("两室" not in seg) and ("二房" not in seg) and ("两房" not in seg):
            continue
        m = re.search(r"(\d+)\s*套", seg)
        if m:
            total += int(m.group(1))
    return total


def num_or_none(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def summary_2br_for_pid(pid, items, project=None, min_area=60, max_rent=7000, big_min_area=100):
    """按 rentFlatNum / turnPersonNum 汇总某随申办 pid 的二房可租、轮候、面积与租金区间。"""
    pid = str(pid)
    project = project or {}
    district = project.get("projectDistrict") or ""
    rows = []
    for it in items or []:
        if str(it.get("pid")) != pid:
            continue
        bc = str(it.get("bclass") or "")
        lay = str(it.get("layout") or "")
        is2 = ("二" in bc or "二" in lay or "两" in lay) and ("三" not in bc and "三" not in lay)
        if not is2:
            continue
        d = it.get("detail_json") or {}
        if isinstance(d, str):
            import ast
            try:
                d = ast.literal_eval(d)
            except Exception:
                d = {}
        rows.append(d)
    avail2 = sum(int(num_or_none(d.get("rentFlatNum")) or 0) for d in rows)
    wait2 = sum(int(num_or_none(d.get("turnPersonNum")) or 0) for d in rows)
    live = [d for d in rows if (num_or_none(d.get("rentFlatNum")) or 0) > 0]
    scope = live if live else rows
    areas = [x for d in scope for x in (num_or_none(d.get("areaLow")), num_or_none(d.get("areaHigh"))) if x is not None]
    rents = [x for d in scope for x in (num_or_none(d.get("rentLow")), num_or_none(d.get("rentHigh"))) if x is not None]
    fit2 = 0
    excluded_dist = "闵行" in district
    for d in live:
        al, ah = num_or_none(d.get("areaLow")), num_or_none(d.get("areaHigh"))
        rl = num_or_none(d.get("rentLow"))
        area_ok = al is not None and al >= min_area and not (ah is not None and ah < min_area)
        big_ex = al is not None and al >= big_min_area
        rent_ok = (rl is not None and rl <= max_rent) or big_ex
        if area_ok and rent_ok and not excluded_dist:
            fit2 += int(num_or_none(d.get("rentFlatNum")) or 0)
    return {
        "avail2": avail2, "wait2": wait2, "fit2": fit2,
        "area_low": min(areas) if areas else None, "area_high": max(areas) if areas else None,
        "rent_low": min(rents) if rents else None, "rent_high": max(rents) if rents else None,
        "live_scope": bool(live), "district": district,
    }


# ==================== 用户偏好规则引擎（开放多用户：代码零内置个人门槛） ====================
# 与前端 app.js 的 normalizePreferences / matchRowPref 同口径：
# 默认中性开放（不限户型、不排除任何区、面积/租金/房龄/通勤门槛全关）；一切筛选来自传入的 pref。
SH_DISTRICTS = ["浦东新区", "黄浦区", "徐汇区", "长宁区", "静安区", "普陀区", "虹口区", "杨浦区",
                "闵行区", "宝山区", "嘉定区", "金山区", "松江区", "青浦区", "奉贤区", "崇明区"]
BED_TYPE_OPTIONS = ["一房", "二房", "三房", "单间", "多居室/其他"]

NEUTRAL_PREFERENCES = {
    "bedroom_types": [], "target_bedrooms": "不限",
    "min_area": 0, "max_area": 0,
    "rent_max_1br": None, "rent_max_2br": None, "rent_max_3br": None, "two_bed_max_rent": None,
    "exclude_districts": [], "max_build_age_years": 0, "commute_max_tier": 0,
    "gate_toggles": {"area": False, "rent": False, "age": False, "commute": False},
    "base_data_trust": True, "big_two_exempt": False, "big_two_min_area": 100,
    "hide_ladder_price": False, "hide_talent_only": False,
    "push": {"enabled": False, "notices": True, "opps": True, "gov_web": True,
             "gov_strict_numbers": True, "gov_no_ssb": True, "gov_max_age_days": 30, "opp_cooldown_hours": 24},
}


def _deep_merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _num_or_none(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        s = str(v).strip()
        return float(s) if s else None
    except (TypeError, ValueError):
        return None


def normalize_preferences(raw):
    r = raw if isinstance(raw, dict) else {}
    is_legacy = "rent_max_2br" not in r and ("two_bed_max_rent" in r or "min_area" in r or "target_bedrooms" in r)
    base = _deep_merge(NEUTRAL_PREFERENCES, r)
    if isinstance(r.get("bedroom_types"), list):
        beds = list(r["bedroom_types"])
    else:
        t = str(r.get("target_bedrooms") or "")
        beds = {"二房或三房": ["二房", "三房"], "二房": ["二房"], "三房": ["三房"]}.get(t, [])
    base["bedroom_types"] = [b for b in beds if b in BED_TYPE_OPTIONS]
    if "rent_max_2br" in r:
        base["rent_max_2br"] = _num_or_none(r.get("rent_max_2br"))
    else:
        base["rent_max_2br"] = _num_or_none(r.get("two_bed_max_rent"))
    if "rent_max_3br" in r:
        base["rent_max_3br"] = _num_or_none(r.get("rent_max_3br"))
    else:
        base["rent_max_3br"] = _num_or_none(r.get("two_bed_max_rent"))
    base["rent_max_1br"] = _num_or_none(r.get("rent_max_1br"))
    for k in ("min_area", "max_area", "max_build_age_years", "commute_max_tier", "big_two_min_area"):
        v = _num_or_none(base.get(k))
        base[k] = int(v) if (v is not None and v.is_integer()) else (v or 0)
    if not base["big_two_min_area"]:
        base["big_two_min_area"] = 100
    base["exclude_districts"] = list(r.get("exclude_districts") or [])
    def_g = {"area": True, "rent": True, "age": True, "commute": False} if is_legacy else NEUTRAL_PREFERENCES["gate_toggles"]
    base["gate_toggles"] = _deep_merge(def_g, r.get("gate_toggles") if isinstance(r.get("gate_toggles"), dict) else {})
    base["push"] = _deep_merge(NEUTRAL_PREFERENCES["push"], r.get("push") if isinstance(r.get("push"), dict) else {})
    return base


def rent_cap_for(bclass, pref):
    bc = bclass or "多居室/其他"
    if bc == "二房":
        cap = _num_or_none(pref.get("rent_max_2br"))
    elif bc in ("一房", "单间"):
        cap = _num_or_none(pref.get("rent_max_1br"))
    else:
        cap = _num_or_none(pref.get("rent_max_3br"))
    return cap if (cap is not None and cap > 0) else None


def district_excluded(haystack, pref):
    h = str(haystack or "")
    if not h:
        return False
    return any(x and x in h for x in (pref.get("exclude_districts") or []))


def match_item_pref(item, pref):
    """对一条候选（键：bclass/district或district_hay/area_low/area_high/rent_low/rent_high/built_year/ladder/subsidy_price/talent_only）
    按偏好做推送级判定：面积与租金按原文下限/起租口径（area_low、rent_low），与后台机会信号口径一致。"""
    pref = pref if pref and "gate_toggles" in pref and "push" in pref else normalize_preferences(pref)
    g = pref.get("gate_toggles") or {}
    bc = item.get("bclass") or "多居室/其他"
    hay = item.get("district_hay") or ("%s %s" % (item.get("district") or "", item.get("address") or ""))
    reasons = []
    target_ok = not pref["bedroom_types"] or bc in pref["bedroom_types"]
    if not target_ok:
        reasons.append("非意向户型")
    excluded = district_excluded(hay, pref)
    if excluded:
        reasons.append("排除区")
    al = _num_or_none(item.get("area_low"))
    rl = _num_or_none(item.get("rent_low"))
    area_ok = True
    if g.get("area"):
        mn, mx = pref.get("min_area") or 0, pref.get("max_area") or 0
        if mn > 0 and (al is None or al < mn):
            area_ok = False
            reasons.append("面积下限未达 %s㎡" % mn)
        if mx > 0 and (al is None or al > mx):
            area_ok = False
            reasons.append("面积超 %s㎡上限" % mx)
    cap = rent_cap_for(bc, pref)
    big_ex = (bc == "二房" and pref.get("big_two_exempt") and al is not None and al >= (pref.get("big_two_min_area") or 100))
    rent_ok = True
    if g.get("rent") and cap is not None and not big_ex:
        if rl is None or rl > cap:
            rent_ok = False
            reasons.append("起租超 %s 元上限" % cap)
    age_ok = True
    max_age = pref.get("max_build_age_years") or 0
    if g.get("age") and max_age > 0:
        by = _num_or_none(item.get("built_year"))
        if by is not None and by > 0:
            if dt.datetime.now().year - int(by) > max_age:
                age_ok = False
                reasons.append("房龄超 %s 年" % max_age)
        elif not pref.get("base_data_trust", True):
            age_ok = False
            reasons.append("房龄未核实")
    qual_ok = True
    if pref.get("hide_ladder_price") and (item.get("subsidy_price") or item.get("ladder")):
        qual_ok = False
        reasons.append("阶梯补贴价")
    if pref.get("hide_talent_only") and item.get("talent_only"):
        qual_ok = False
        reasons.append("人才公寓专属")
    ok = bool(target_ok and not excluded and area_ok and rent_ok and age_ok and qual_ok)
    return {"ok": ok, "target_ok": target_ok, "excluded": excluded, "area_ok": area_ok,
            "rent_ok": rent_ok, "age_ok": age_ok, "qual_ok": qual_ok, "reasons": reasons}


def match_notice_pref(n, pref):
    pref = pref if pref and "gate_toggles" in pref and "push" in pref else normalize_preferences(pref)
    hay = "%s %s %s" % (n.get("district") or "", n.get("address") or n.get("addr") or "", n.get("project") or n.get("name") or "")
    if district_excluded(hay, pref):
        return False
    if pref.get("hide_ladder_price") and n.get("ladder"):
        return False
    return True


def match_gov_lead_pref(g, pref):
    """官网线索按偏好筛选：另受偏好内 push.gov_strict_numbers / push.gov_no_ssb 控制。近 N 天窗口由候选导出端控制。"""
    pref = pref if pref and "gate_toggles" in pref and "push" in pref else normalize_preferences(pref)
    push_cfg = pref.get("push") or {}
    hay = "%s %s %s" % (g.get("district") or "", g.get("addr") or "", g.get("title") or "")
    if district_excluded(hay, pref):
        return False
    if pref.get("hide_ladder_price") and g.get("subsidy_price"):
        return False
    if pref.get("hide_talent_only") and g.get("talent_only"):
        return False
    if push_cfg.get("gov_no_ssb", True) and g.get("on_ssb"):
        return False
    if pref["bedroom_types"] and "二房" not in pref["bedroom_types"]:
        return False
    if push_cfg.get("gov_strict_numbers", True):
        if not g.get("bed2_mentioned") or _num_or_none(g.get("area_low")) is None or _num_or_none(g.get("rent_low")) is None:
            return False
    return match_item_pref({
        "bclass": "二房", "district_hay": hay,
        "area_low": g.get("area_low"), "area_high": g.get("area_high"),
        "rent_low": g.get("rent_low"), "rent_high": g.get("rent_high"),
    }, pref)["ok"]


def pref_summary_text(pref):
    pref = pref if pref and "gate_toggles" in pref and "push" in pref else normalize_preferences(pref)
    g = pref.get("gate_toggles") or {}
    parts = ["、".join(pref["bedroom_types"]) if pref["bedroom_types"] else "不限户型"]
    if g.get("area") and (pref.get("min_area") or pref.get("max_area")):
        seg = []
        if pref.get("min_area"):
            seg.append("面积≥%s㎡" % pref["min_area"])
        if pref.get("max_area"):
            seg.append("≤%s㎡" % pref["max_area"])
        parts.append("".join(seg))
    if g.get("rent"):
        caps = []
        for label, bc in (("一房/单间", "一房"), ("二房", "二房"), ("三房/其他", "三房")):
            c = rent_cap_for(bc, pref)
            if c:
                caps.append("%s≤%s" % (label, int(c) if c.is_integer() else c))
        if caps:
            parts.append("月租 " + "，".join(caps) + "元")
    if g.get("age") and pref.get("max_build_age_years"):
        parts.append("房龄≤%s年" % pref["max_build_age_years"])
    if pref.get("exclude_districts"):
        parts.append("排除" + "、".join(pref["exclude_districts"]))
    return "；".join(parts)


def bedroom_class(name):
    s = str(name or "")
    if "二" in s or "两" in s:
        return "二房"
    if "三" in s:
        return "三房"
    if "一" in s:
        return "一房"
    if "单" in s:
        return "单间"
    return "多居室/其他"
