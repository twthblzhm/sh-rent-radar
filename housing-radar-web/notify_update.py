#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上新 / 预告更新推送（纯标准库，CI 中采集并部署成功后运行）。
支持 GitHub Secrets（配置任意一个或多个即生效，全部未配置则静默跳过）：
  - FEISHU_WEBHOOK (+ 可选 FEISHU_SECRET)      飞书群自定义机器人
  - WECOM_WEBHOOK                              企业微信群自定义机器人（markdown）
  - PUSHPLUS_TOKEN (+ 可选 PUSHPLUS_TOPIC)      PushPlus 微信服务通知
  - WXPUSHER_TOKEN + WXPUSHER_UID              WxPusher 微信推送（UID 可逗号分隔多个）
  - SERVERCHAN_KEY                             Server酱 Turbo 的 SCT SendKey（微信服务号，免费额度）

去重与防轰炸：
  - 首次运行只发一条「通知已接通」测试消息（若配置了渠道）并建立已读基线，不推送存量预告。
  - 后续仅推送【新发现预告】【已通知预告的计划供应/状态变更】以及【0→有房/新上架可租>0 代表机会】。
  - 全部机会推送失败（网络异常或返回非 2xx）时不更新已读状态，下轮重试。
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import radar_rules as rr  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
STATUS = os.environ.get("RADAR_STATUS_DIR") or os.path.join(ROOT, "status")
STATE_PATH = os.path.join(STATUS, "notify_state.json")
SITE_URL = "https://twthblzhm.github.io/sh-rent-radar/"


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
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def http_post_json(url, payload, timeout=15):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "ignore")
        code = resp.getcode()
        return code, raw


def configured_channels():
    chans = []
    # 个人找房通知默认只走 Server酱；飞书/企微/WxPusher/PushPlus 保留代码但需显式开环境变量才启用
    legacy_on = os.environ.get("ENABLE_LEGACY_PUSH_CHANNELS", "").strip() == "1"
    if legacy_on:
        fw = os.environ.get("FEISHU_WEBHOOK", "").strip()
        if fw:
            chans.append("feishu")
        ww = os.environ.get("WECOM_WEBHOOK", "").strip()
        if ww:
            chans.append("wecom")
        pt = os.environ.get("PUSHPLUS_TOKEN", "").strip()
        if pt:
            chans.append("pushplus")
        wt = os.environ.get("WXPUSHER_TOKEN", "").strip()
        wu = os.environ.get("WXPUSHER_UID", "").strip()
        if wt and wu:
            chans.append("wxpusher")
    sk = os.environ.get("SERVERCHAN_KEY", "").strip()
    if sk:
        chans.append("serverchan")
    return chans


def send_to_channel(ch, title, text):
    """返回 (ok, detail)。不同渠道按各自官方 webhook 格式封装。"""
    if ch == "feishu":
        url = os.environ["FEISHU_WEBHOOK"].strip()
        payload = {"msg_type": "text", "content": {"text": title + "\n" + text}}
        secret = os.environ.get("FEISHU_SECRET", "").strip()
        if secret:
            ts = str(int(time.time()))
            string_to_sign = ts + "\n" + secret
            sign = base64.b64encode(hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()).decode("utf-8")
            payload["timestamp"] = ts
            payload["sign"] = sign
        code, raw = http_post_json(url, payload)
        ok = 200 <= code < 300 and ('"StatusCode":0' in raw.replace(" ", "") or '"code":0' in raw.replace(" ", "") or "success" in raw.lower())
        return ok, raw[:200]

    if ch == "wecom":
        url = os.environ["WECOM_WEBHOOK"].strip()
        md = "### " + title + "\n" + text
        # 企业微信 markdown 上限 4096 字节，留余量截断
        while len(md.encode("utf-8")) > 3900:
            text = text[: int(len(text) * 0.85)]
            md = "### " + title + "\n" + text + "\n…（内容过长已截断，完整请点链接进页面看）"
        code, raw = http_post_json(url, {"msgtype": "markdown", "markdown": {"content": md}})
        ok = 200 <= code < 300 and ('"errcode":0' in raw.replace(" ", ""))
        return ok, raw[:200]

    if ch == "pushplus":
        payload = {
            "token": os.environ["PUSHPLUS_TOKEN"].strip(),
            "title": title,
            "content": text.replace("\n", "  \n"),
            "template": "markdown",
        }
        topic = os.environ.get("PUSHPLUS_TOPIC", "").strip()
        if topic:
            payload["topic"] = topic
        code, raw = http_post_json("https://www.pushplus.plus/send", payload)
        ok = 200 <= code < 300 and ('"code":200' in raw.replace(" ", "") or '"code":200' in raw)
        return ok, raw[:200]

    if ch == "wxpusher":
        uids = [u.strip() for u in os.environ["WXPUSHER_UID"].split(",") if u.strip()]
        payload = {
            "appToken": os.environ["WXPUSHER_TOKEN"].strip(),
            "content": title + "\n" + text,
            "summary": title,
            "contentType": 1,
            "uids": uids,
            "url": SITE_URL,
        }
        code, raw = http_post_json("https://wxpusher.zjiecode.com/api/send/message", payload)
        ok = 200 <= code < 300 and ('"code":1000' in raw.replace(" ", ""))
        return ok, raw[:200]

    if ch == "serverchan":
        # Server酱 Turbo：POST 表单到 https://sctapi.ftqq.com/<SCT_KEY>.send
        # 成功响应为 JSON 且业务码 code == 0（注意与 PushPlus 的 200 不同）。
        key = os.environ["SERVERCHAN_KEY"].strip()
        form = urllib.parse.urlencode({
            "title": title[:32],
            "desp": text.replace("\n", "  \n"),
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://sctapi.ftqq.com/%s.send" % key,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            code = resp.getcode()
            raw = resp.read().decode("utf-8", "ignore")
        try:
            biz_ok = json.loads(raw).get("code") == 0
        except ValueError:
            biz_ok = '"code":0' in raw.replace(" ", "")
        ok = 200 <= code < 300 and biz_ok
        return ok, raw[:200]

    return False, "unknown channel"


def broadcast(title, text):
    chans = configured_channels()
    results = {}
    for ch in chans:
        try:
            ok, detail = send_to_channel(ch, title, text)
        except Exception as e:
            ok, detail = False, "%s: %s" % (type(e).__name__, e)
        results[ch] = (ok, detail)
        print("[notify:%s] ok=%s detail=%s" % (ch, ok, detail))
    return results


def main():
    if rr.in_quiet_hours():
        print("quiet hours (22:00-08:00): hold all new-notice/opp pushes without advancing seen state until 08:00 merge")
        return 0
    cand = load_json(os.path.join(STATUS, "notify_candidates.json"), {}) or {}
    state = load_json(STATE_PATH, None)
    seen_n = set((state or {}).get("seen_n") or [])
    seen_chg = set((state or {}).get("seen_chg") or [])
    seen_opp = set((state or {}).get("seen_opp") or [])
    chans = configured_channels()
    snap_at = cand.get("snap_at") or ""

    if not state or not state.get("initialized"):
        # 首次运行：建立基线，仅在有渠道配置时发一条接通测试消息
        st = {
            "initialized": True,
            "initialized_at": snap_at or time.strftime("%Y-%m-%d %H:%M"),
            "seen_n": sorted(n.get("key") for n in (cand.get("notices") or []) if n.get("key")),
            "seen_chg": [],
            "seen_opp": sorted(o.get("key") for o in (cand.get("opps") or []) if o.get("key")),
            "seen_gov": sorted(g.get("key") for g in (cand.get("gov_web") or []) if g.get("key"))[-2000:],
            "gov_seeded": True,
        }
        if not chans:
            print("no push channels configured yet; skip initialization so first configured run sends test message")
            return 0
        txt = ("监控快照：%s\n"
               "后续只在出现以下信号时推送：\n"
               "1）新发现的供应预告 / 在建转待供应预告\n"
               "2）已关注预告的计划供应日期或状态变更\n"
               "3）代表性可租机会（0→有房、新上架放出）\n"
               "存量预告不轰炸，点击看实时页面：%s" % (snap_at, SITE_URL))
        res = broadcast("✅ 换房雷达上新提醒已接通", txt)
        if any(ok for ok, _ in res.values()):
            save_json(STATE_PATH, st)
            print("notify initialized after successful test push; channels=%s" % chans)
        else:
            print("test push failed on all channels; state NOT saved, will retry next run")
        return 0

    notices = cand.get("notices") or []
    opps = cand.get("opps") or []
    gov_cands = list(cand.get("gov_web") or [])
    seen_gov = set(state.get("seen_gov") or [])
    if not state.get("gov_seeded"):
        # 政府官网线索功能首次上线：只把当批存量建为已读基线（不推送历史旧闻），下轮起只推新出现的
        seen_gov.update(g.get("key") for g in gov_cands if g.get("key"))
        state = dict(state)
        state["seen_gov"] = sorted(seen_gov)[-2000:]
        state["gov_seeded"] = True
        save_json(STATE_PATH, state)
        print("gov_web baseline seeded (%d existing items marked seen, not pushed)" % len(gov_cands))
        new_gov = []
    else:
        new_gov = [g for g in gov_cands if g.get("key") and g["key"] not in seen_gov]

    new_notices = []
    chg_notices = []
    for n in notices:
        k = n.get("key") or ""
        if not k:
            continue
        chg = n.get("change") or ""
        chg_id = k + "|" + chg
        if k not in seen_n:
            new_notices.append(n)
        elif chg and chg_id not in seen_chg:
            chg_notices.append(n)

    # 可租机会按项目聚合（每个项目一行），再按 24h 项目级冷却抑制同盘多户型拆条重复推送
    now_ts = time.time()
    opp_proj_last = (state or {}).get("opp_proj_last") if isinstance((state or {}).get("opp_proj_last"), dict) else {}
    # 清理 7 天前的项目冷却记录
    opp_proj_last = {k: v for k, v in opp_proj_last.items() if isinstance(v, (int, float)) and now_ts - v < 7 * 86400}
    proj_agg = {}
    cooldown_skip_keys = set()
    for o in opps:
        if not o.get("key") or o["key"] in seen_opp:
            continue
        rl = o.get("rent_low")
        if isinstance(rl, (int, float)) and rl > 7000 and not (o.get("area_low") or 0) >= 100 and o.get("layout", "").find("三") < 0:
            continue
        pk = str(o.get("pid") or o.get("project"))
        last_p = opp_proj_last.get(pk, 0)
        if now_ts - last_p < 24 * 3600:
            # 24h 内同项目已推过，不再堆积重复机会；直接并入已读集合防反复触发
            cooldown_skip_keys.add(o["key"])
            continue
        item = proj_agg.setdefault(pk, {
            "pid": pk, "project": o.get("project") or "未标注", "district": o.get("district") or "",
            "url": o.get("url") or SITE_URL, "kinds": set(), "items": [],
            "qnaj": bool(o.get("qnaj")), "tel": o.get("tel") or "",
        })
        item["kinds"].add(o.get("kind") or "机会")
        al, ah = o.get("area_low"), o.get("area_high")
        rh = o.get("rent_high")
        item["items"].append((o.get("layout") or "", o.get("avail") or 0, rl, al, ah, rh, o.get("turn")))
        item.setdefault("keys", []).append(o["key"])
        opp_proj_last[pk] = now_ts
    agg_list = list(proj_agg.values())
    agg_list.sort(key=lambda x: -sum(a for _, a, _, _, _, _, _ in x["items"]))

    if cooldown_skip_keys and not (new_notices or chg_notices or agg_list or new_gov):
        seen_opp.update(cooldown_skip_keys)
        new_state = dict(state or {})
        new_state["seen_opp"] = sorted(seen_opp)[-6000:]
        new_state["opp_proj_last"] = opp_proj_last
        save_json(STATE_PATH, new_state)
        print("merged %d same-project opp items within 24h cooldown" % len(cooldown_skip_keys))
        return 0

    if not new_notices and not chg_notices and not agg_list and not new_gov:
        print("no new alerts to push")
        # 仍保留已读集合的上限裁剪，不改动 initialized 状态
        return 0

    title_parts = []
    if new_notices:
        title_parts.append("新线索 %d" % len(new_notices))
    if chg_notices:
        title_parts.append("变更 %d" % len(chg_notices))
    if agg_list:
        title_parts.append("二房捡漏 %d 项目" % len(agg_list))
    if new_gov:
        title_parts.append("官网线索 %d" % len(new_gov))
    title = "【换房雷达】" + " · ".join(title_parts) if title_parts else "【换房雷达】上新提醒"

    ssb_ns = [n for n in new_notices if n.get("source") == "ssb_notice"]
    pd_ns = [n for n in new_notices if n.get("source") != "ssb_notice"]

    lines = ["数据快照：%s" % snap_at]
    if agg_list:
        lines.append("\n🏠 可行动·二/三房捡漏（已筛面积≥60㎡、二房≤7000）：")
        for item in agg_list[:8]:
            sample = item["items"][:3]
            def fmt_rng(lo, hi, unit):
                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                    return ("%g–%g" % (lo, hi)) + unit
                if isinstance(lo, (int, float)):
                    return ("%g起" % lo) + unit
                return "未标"
            stxt = "；".join(
                "%s 余%d套%s｜%s｜¥%s" % (
                    lay or "户型", av,
                    (" 轮候%d" % int(trn)) if trn else "",
                    fmt_rng(al, ahh, "㎡"),
                    fmt_rng(rl, rhh, "") if isinstance(rl, (int, float)) else "未标",
                )
                for lay, av, rl, al, ahh, rhh, trn in sample
            )
            qn = "【含青年安居标签·核实普通房源】" if item.get("qnaj") else ""
            lines.append("· %s（%s）%s：%s" % (item["project"], item["district"] or "上海", qn, stxt))
            tel_line = (" 电话：" + item["tel"]) if item.get("tel") else ""
            lines.append("  详情：%s%s" % (item["url"], tel_line))
    if chg_notices:
        lines.append("\n🔔 预告变更：")
        for n in chg_notices[:6]:
            lines.append("· %s：%s\n  %s" % (n.get("name"), n.get("change"), n.get("url") or SITE_URL))
    if ssb_ns:
        lines.append("\n📢 随申办供应公告上新（官方通道）：")
        for n in ssb_ns[:8]:
            tel_s = (" 电话：" + n["tel"]) if n.get("tel") else ""
            lines.append("· %s（%s）计划供应 %s %s%s\n  %s" % (
                n.get("name"), n.get("status") or "预告", n.get("plan") or "待定", n.get("addr") or "", tel_s, n.get("url") or SITE_URL))
    if pd_ns:
        lines.append("\n🧭 未上随申办·预供应线索（明珠/人才安居口径，非随申办正式轮候）：")
        for n in pd_ns[:10]:
            bed2_s = (" 二房约%d套" % n["bed2"]) if n.get("bed2") else ""
            if n.get("ladder"):
                price_s = "【⚠️首年阶梯补贴参考价非普通备案价，你无浦东青年公寓补贴，仅作线索】"
            else:
                pr = str(n.get("rent_raw") or "").strip()
                price_s = (" 参考租金：" + pr[:60]) if pr and pr != "—" else " 价格待电话核实"
            tel_s = (" 电话：" + n["tel"]) if n.get("tel") else ""
            lines.append("· %s（%s）%s%s%s%s\n  %s" % (
                n.get("name"), n.get("status") or "预供应", bed2_s, price_s, tel_s,
                ("\n  地址：" + n["addr"]) if n.get("addr") else "", n.get("url") or SITE_URL))
    if new_gov:
        def _fmt_rng(lo, hi, unit):
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                return ("%g–%g" % (lo, hi)) + unit if lo != hi else ("%g" % lo) + unit
            if isinstance(lo, (int, float)):
                return ("%g起" % lo) + unit
            return "未标"
        lines.append("\n🌐 政府官网保租房新线索（非随申办网页源·原文二房达门槛，待电话核实是否仍开放）：")
        for g in new_gov[:4]:
            tel_s = (" 电话：" + "/".join(g.get("tels") or [])[:40]) if g.get("tels") else ""
            lines.append("· %s（%s，%s发布）\n  原文面积 %s｜原文租金 ¥%s/月%s\n  %s" % (
                g.get("name") or g.get("title") or "官网线索", g.get("district") or "上海",
                (g.get("publish_date") or "")[5:], _fmt_rng(g.get("area_low"), g.get("area_high"), "㎡"),
                _fmt_rng(g.get("rent_low"), g.get("rent_high"), ""), tel_s, g.get("url") or SITE_URL))
    lines.append("\n完整筛选与通勤口径：%s" % SITE_URL)
    text = "\n".join(lines)

    if not chans:
        print("no push channels configured; skip send, state unchanged")
        return 0
    if chans == ["serverchan"] and rr.quota_left(STATUS) <= 0:
        print("serverchan daily quota exhausted; hold items and state unchanged")
        return 0

    results = broadcast(title, text)
    any_ok = any(ok for ok, _ in results.values())
    if any_ok:
        if results.get("serverchan") and results["serverchan"][0]:
            rr.record_quota_sent(STATUS, 1)
        # 本轮聚合批次整体标记已读（正文只展示前若干条，尾批不在后续小时反复补发骚扰）
        for n in new_notices:
            seen_n.add(n["key"])
        for n in chg_notices:
            seen_chg.add(n["key"] + "|" + (n.get("change") or ""))
        for item in agg_list:
            seen_opp.update(item.get("keys") or [])
        seen_opp.update(cooldown_skip_keys)
        for g in new_gov:
            seen_gov.add(g["key"])
        new_state = dict(state or {})
        new_state["seen_n"] = sorted(seen_n)[-4000:]
        new_state["seen_chg"] = sorted(seen_chg)[-2000:]
        new_state["seen_opp"] = sorted(seen_opp)[-6000:]
        new_state["seen_gov"] = sorted(seen_gov)[-2000:]
        new_state["gov_seeded"] = True
        new_state["opp_proj_last"] = opp_proj_last
        new_state["last_push_at"] = time.strftime("%Y-%m-%d %H:%M")
        save_json(STATE_PATH, new_state)
        print("notify state updated after successful push")
    else:
        print("all configured push channels failed; state NOT advanced so next run retries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
