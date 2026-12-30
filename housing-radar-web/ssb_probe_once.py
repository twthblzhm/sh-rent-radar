import datetime
import json
import os
import re
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
sys.path.insert(0, BASE)

import lease_collector as lc  # noqa: E402
import ssb_collector as ssb  # noqa: E402


def redact(s, cookie):
    s = str(s)
    if cookie:
        s = s.replace(cookie, "***REDACTED_COOKIE***")
    s = re.sub(r"(SESSION=)[^;\s]+", r"\1***", s)
    s = re.sub(r"(shspace_auth_token=)[^;\s]+", r"\1***", s)
    return s[:400]


def dedup_cookie(cookie, keep_last=True):
    items = []
    for part in cookie.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            items.append((k.strip(), v.strip()))
    order = []
    kv = {}
    for k, v in items:
        if k not in kv:
            order.append(k)
        if k not in kv or keep_last:
            kv[k] = v
    if keep_last:
        last_pos = {}
        for idx, (k, v) in enumerate(items):
            last_pos[k] = idx
        keys_sorted = sorted(last_pos.keys(), key=lambda x: last_pos[x])
        return "; ".join(f"{k}={kv[k]}" for k in keys_sorted)
    return "; ".join(f"{k}={kv[k]}" for k in order)


def raw_probe_get_notice(cookie):
    boundary = "----probeBoundary" + str(int(time.time() * 1000))
    fields = {"params": json.dumps({"pageNo": 1, "pageSize": 10, "param": {"noticeId": ""}}, ensure_ascii=False)}
    chunks = []
    for k, v in fields.items():
        chunks.append("--" + boundary + "\r\n")
        chunks.append('Content-Disposition: form-data; name="' + k + '"\r\n\r\n')
        chunks.append(str(v) + "\r\n")
    chunks.append("--" + boundary + "--\r\n")
    body = "".join(chunks).encode("utf-8")
    referer = ssb.HOST + "/smzy/sh_zf_onething_mobile/rent-house/assurance-find"
    req = urllib.request.Request(ssb.NOTICE_API, data=body, headers={
        "Content-Type": "multipart/form-data; boundary=" + boundary,
        "Origin": ssb.HOST, "Referer": referer, "User-Agent": ssb.UA, "Cookie": cookie,
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            txt = resp.read().decode("utf-8", errors="replace")
            info = {"http_status": resp.status}
            try:
                j = json.loads(txt)
                info["code"] = j.get("code")
                info["has_data"] = "data" in j
                info["message"] = str(j.get("message") or j.get("url") or "")[:120]
                if "data" in j:
                    inner = j["data"]
                    obj = json.loads(inner) if isinstance(inner, str) else inner
                    res = (obj or {}).get("results") or []
                    info["notice_results_count"] = len(res)
            except Exception:
                info["body_head"] = redact(txt[:300], cookie)
            return info
    except Exception as e:
        return {"exception": type(e).__name__ + ": " + redact(e, cookie)}


def main():
    raw_cookie = os.environ.get("SSB_COOKIE", "") or ""
    cookie = lc.clean_cookie(raw_cookie)
    variants = {
        "keep_last": dedup_cookie(cookie, True),
        "keep_first": dedup_cookie(cookie, False),
    }
    res = {
        "checked_at_bj": (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
        "variants": {},
        "pushplus_secret_present": bool((os.environ.get("PUSHPLUS_TOKEN") or "").strip()),
    }
    for name, ck in variants.items():
        r = raw_probe_get_notice(ck)
        if r.get("has_data"):
            try:
                rows = lc.fetch_ssb_list(ck)
                r["fetch_list_count"] = len(rows)
            except Exception as e:
                r["fetch_list_error"] = redact(e, ck)
        res["variants"][name] = r
        time.sleep(1)
    os.makedirs(os.path.join(ROOT, "status", "ssb_probe.json"), "w", encoding="utf-8") if False else None
    os.makedirs(os.path.join(ROOT, "status"), exist_ok=True)
    with open(os.path.join(ROOT, "status", "ssb_probe.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("PROBE V3 DONE", json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
