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
