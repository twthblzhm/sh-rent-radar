import datetime
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
sys.path.insert(0, BASE)

import lease_collector as lc  # noqa: E402


def redact(s, cookie):
    s = str(s)
    if cookie:
        s = s.replace(cookie, "***REDACTED_COOKIE***")
    s = re.sub(r"(SESSION=)[^;\s]+", r"\1***", s)
    s = re.sub(r"(shspace_auth_token=)[^;\s]+", r"\1***", s)
    return s[:400]


def main():
    raw_cookie = os.environ.get("SSB_COOKIE", "") or ""
    cookie = lc.clean_cookie(raw_cookie)
    res = {
        "checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cookie_len": len(cookie),
        "cookie_has_session": "SESSION=" in cookie,
        "cookie_has_auth_token": "shspace_auth_token" in cookie,
        "pushplus_secret_present": bool((os.environ.get("PUSHPLUS_TOKEN") or "").strip()),
    }
    try:
        rows = lc.fetch_ssb_list(cookie)
        res["list_ok"] = True
        res["list_count"] = len(rows)
        res["list_status"] = "ok" if len(rows) >= lc.MIN_SSB_HOME_COUNT else "partial_list"
    except Exception as e:
        res["list_ok"] = False
        res["list_error"] = type(e).__name__ + ": " + redact(e, cookie)
    try:
        notices = lc.fetch_ssb_notices(cookie)
        res["notices_ok"] = True
        res["notice_count"] = len(notices)
        res["sample_notices"] = [
            {
                "noticeId": n.get("noticeId"),
                "projectName": n.get("projectName"),
                "planSupplyDate": str(n.get("planSupplyDate") or "")[:10],
            }
            for n in notices[:3]
        ]
    except Exception as e:
        res["notices_ok"] = False
        res["notice_error"] = type(e).__name__ + ": " + redact(e, cookie)
    os.makedirs(os.path.join(ROOT, "status"), exist_ok=True)
    with open(os.path.join(ROOT, "status", "ssb_probe.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("PROBE RESULT:", json.dumps({k: v for k, v in res.items() if k != "sample_notices"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
