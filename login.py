#!/usr/bin/env python3
"""小米账号登录助手：取 ssecurity / serviceToken 存成 creds.json。

用法：
  python3 login.py url       尝试登录；需要短信验证时会给出链接
  python3 login.py wait      浏览器验证完成后运行，反复重试直到放行
  python3 login.py refresh   只刷新 serviceToken

账号密码从环境变量读，避免进命令行历史：
  XM_USER=你的小米账号  XM_PASS=密码 python3 login.py url
不设置就会交互式询问。

安全说明：密码不会被写盘。wait 阶段需要密码时会重新询问。
"""
import getpass
import hashlib
import json
import os
import sys
import time

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE_DIR, ".login_state.json")
CREDS = os.path.join(BASE_DIR, "creds.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def ask_user():
    user = os.environ.get("XM_USER") or input("小米账号: ").strip()
    return user


def ask_pass():
    pwd = os.environ.get("XM_PASS")
    if not pwd:
        pwd = getpass.getpass("小米密码: ")
    return pwd


def session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    return s


def auth2(s, user, pwd):
    r1 = s.get("https://account.xiaomi.com/pass/serviceLogin?sid=xiaomiio&_json=true", timeout=25)
    sign = json.loads(r1.text.replace("&&&START&&&", "")).get("_sign", "")
    data = {
        "sid": "xiaomiio",
        "hash": hashlib.md5(pwd.encode()).hexdigest().upper(),
        "callback": "https://sts.api.io.mi.com/sts",
        "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
        "user": user,
        "_json": "true",
    }
    if sign:
        data["_sign"] = sign
    r2 = s.post("https://account.xiaomi.com/pass/serviceLoginAuth2", data=data, timeout=25)
    return json.loads(r2.text.replace("&&&START&&&", ""))


def save(s, j):
    loc = j.get("location")
    if loc:
        s.get(loc, timeout=25, allow_redirects=True)
    token = s.cookies.get("serviceToken")
    if not token:
        raise SystemExit("没拿到 serviceToken，登录未完成")
    data = {
        "userId": j.get("userId") or s.cookies.get("userId"),
        "ssecurity": j.get("ssecurity"),
        "serviceToken": token,
        "cUserId": j.get("cUserId"),
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(CREDS, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.chmod(CREDS, 0o600)
    print("已保存凭据到 %s（userId=%s）" % (CREDS, data["userId"]))


def remember_user(user):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump({"user": user}, f)
    os.chmod(STATE, 0o600)


def cmd_url():
    user, pwd = ask_user(), ask_pass()
    s = session()
    s.cookies.set("userId", user)
    j = auth2(s, user, pwd)
    if j.get("result") == "ok" and j.get("ssecurity"):
        save(s, j)
        return 0
    nurl = j.get("notificationUrl")
    if not nurl:
        print("登录失败：code=%s %s" % (j.get("code"), j.get("desc")))
        return 1
    remember_user(user)
    print("请在浏览器打开下面链接完成短信验证：")
    print(nurl)
    print("\n验证完成后执行：python3 login.py wait")
    return 0


def cmd_wait():
    if not os.path.exists(STATE):
        raise SystemExit("先运行 python3 login.py url")
    with open(STATE, encoding="utf-8") as f:
        user = json.load(f)["user"]
    pwd = ask_pass()
    for i in range(1, 31):
        s = session()
        s.cookies.set("userId", user)
        try:
            j = auth2(s, user, pwd)
        except Exception as exc:
            print("第 %d 次网络异常：%s" % (i, exc), flush=True)
            time.sleep(10)
            continue
        if j.get("captchaUrl"):
            print("出现图形验证码，换个网络或稍后再试")
            return 2
        if j.get("result") == "ok" and j.get("ssecurity"):
            print("第 %d 次尝试已放行" % i)
            save(s, j)
            os.remove(STATE)
            return 0
        print("第 %d 次：仍在验证中（code=%s）" % (i, j.get("code")), flush=True)
        time.sleep(10)
    print("超时：30 次都没放行")
    return 1


def cmd_refresh():
    user, pwd = ask_user(), ask_pass()
    s = session()
    s.cookies.set("userId", user)
    j = auth2(s, user, pwd)
    if j.get("result") == "ok" and j.get("ssecurity"):
        save(s, j)
        return 0
    print("需要短信验证：")
    print(j.get("notificationUrl") or ("code=%s %s" % (j.get("code"), j.get("desc"))))
    remember_user(user)
    return 1


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "url"
    if cmd == "url":
        return cmd_url()
    if cmd == "wait":
        return cmd_wait()
    if cmd == "refresh":
        return cmd_refresh()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
