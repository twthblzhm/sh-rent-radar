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
    return s[:500]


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
            return {"http_status": resp.status, "final_url": resp.geturl(), "body_head": redact(txt[:600], cookie)}
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", errors="replace")[:400]
        return {"http_status": e.code, "body_head": redact(txt, cookie)}
    except Exception as e:
        return {"exception": type(e).__name__ + ": " + redact(e, cookie)}


def main():
    raw_cookie = os.environ.get("SSB_COOKIE", "") or ""
    cookie = lc.clean_cookie(raw_cookie)
    names = []
    for part in cookie.split(";"):
        part = part.strip()
        if "=" in part:
            names.append(part.split("=", 1)[0].strip()[:40])
    res = {
        "checked_at_bj": (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
        "cookie_len": len(cookie),
        "cookie_names": names,
        "pushplus_secret_present": bool((os.environ.get("PUSHPLUS_TOKEN") or "").strip()),
        "raw_getNotice": raw_probe_get_notice(cookie),
    }
    try:
        rows = lc.fetch_ssb_list(cookie)
        res["list_ok"] = True
        res["list_count"] = len(rows)
    except Exception as e:
        res["list_ok"] = False
        res["list_error"] = type(e).__name__ + ": " + redact(e, cookie)
    os.makedirs(os.path.join(ROOT, "status"), exist_ok=True)
    with open(os.path.join(ROOT, "status", "ssb_probe.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("PROBE V2 DONE", res["checked_at_bj"])


if __name__ == "__main__":
    main()
