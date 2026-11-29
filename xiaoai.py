#!/usr/bin/env python3
"""小爱音箱控制库（小米云 MIoT 接口）。

凭据文件（JSON）放在以下任一位置：
  1. 环境变量 XIAOAI_CREDS 指定的路径
  2. ~/.config/klipper-xiaoai/creds.json

字段：
  {"userId": 数字, "ssecurity": "...", "serviceToken": "...", "cUserId": "..."}

设备 DID 可在实例化时传入，或用环境变量 XIAOAI_DID，或从配置读取。
"""
import json
import os

from micloud import MiCloud

BASE = "https://api.io.mi.com/app"
CREDS_DEFAULT = os.path.expanduser("~/.config/klipper-xiaoai/creds.json")

SIID_SPEAKER = 2
SIID_PLAY = 3
SIID_AI = 5


class XiaoaiError(Exception):
    pass


class Xiaoai(object):
    def __init__(self, did=None, creds_path=None):
        self.creds_path = creds_path or os.environ.get("XIAOAI_CREDS") or CREDS_DEFAULT
        self.did = str(did or os.environ.get("XIAOAI_DID") or "").strip()
        self._mc = None
        if not self.did:
            raise XiaoaiError("缺少设备 DID：请在 config.ini 的 [xiaoai] did 里填写")

    # ---------------------------------------------------------------- 底层
    def _client(self):
        if self._mc is None:
            if not os.path.exists(self.creds_path):
                raise XiaoaiError("找不到凭据文件 %s（先跑 login.py）" % self.creds_path)
            with open(self.creds_path, encoding="utf-8") as f:
                d = json.load(f)
            token = d.get("serviceToken") or (d.get("cookies") or {}).get("serviceToken")
            if not d.get("ssecurity") or not token:
                raise XiaoaiError("凭据不完整（缺 ssecurity 或 serviceToken）")
            mc = MiCloud()
            mc.user_id = d["userId"]
            mc.ssecurity = d["ssecurity"]
            mc.service_token = token
            mc.default_server = "cn"
            self._mc = mc
        return self._mc

    def _post(self, path, body):
        try:
            raw = self._client().request(BASE + path, {"data": json.dumps(body)})
        except XiaoaiError:
            raise
        except Exception as exc:
            self._mc = None
            raise XiaoaiError("请求异常: %s" % exc)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        try:
            j = json.loads(raw)
        except Exception:
            raise XiaoaiError("返回无法解析: %s" % str(raw)[:100])
        if j.get("code") != 0:
            # -4 / 4 通常代表凭据失效
            if j.get("code") in (-4, 4):
                self._mc = None
            raise XiaoaiError("接口返回 code=%s %s" % (j.get("code"), j.get("message")))
        return j

    # ---------------------------------------------------------------- 动作
    def action(self, siid, aiid, args=None):
        item = {"did": self.did, "siid": siid, "aiid": aiid}
        if args is not None:
            item["in"] = args
        j = self._post("/miotspec/action", {"params": item})
        res = j.get("result") or {}
        code = res.get("code")
        if code not in (0, None):
            raise XiaoaiError("动作执行失败 code=%s" % code)
        return res

    def play_text(self, text):
        # 关键：in 必须是裸字符串数组 ["文本"]。
        # 写成 [{"value": "文本"}] 云端同样返回 code 0，但设备不出声。
        return self.action(SIID_AI, 1, [text])

    def play_music(self):
        return self.action(SIID_AI, 2)

    def play_radio(self):
        return self.action(SIID_AI, 4)

    def pause(self):
        return self.action(SIID_PLAY, 2)

    def next(self):
        return self.action(SIID_PLAY, 3)

    # ---------------------------------------------------------------- 属性
    def set_volume(self, value):
        item = {"did": self.did, "siid": SIID_SPEAKER, "piid": 1, "value": int(value)}
        j = self._post("/miotspec/prop/set", {"params": [item]})
        for r in j.get("result") or []:
            if r.get("code") not in (0, None):
                raise XiaoaiError("设置音量失败 code=%s" % r.get("code"))
        return True

    def get_volume(self):
        item = {"did": self.did, "siid": SIID_SPEAKER, "piid": 1}
        j = self._post("/miotspec/prop/get", {"params": [item]})
        res = j.get("result") or []
        if not res:
            raise XiaoaiError("读不到音量")
        return res[0].get("value")

    def get_mute(self):
        """注意：这个值经常是云端缓存，写入也不生效，判断"能不能出声"不要依赖它。"""
        item = {"did": self.did, "siid": SIID_SPEAKER, "piid": 2}
        j = self._post("/miotspec/prop/get", {"params": [item]})
        res = j.get("result") or []
        if not res:
            raise XiaoaiError("读不到静音状态")
        return bool(res[0].get("value"))


def _main():
    import sys

    x = Xiaoai()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "vol"
    arg = sys.argv[2] if len(sys.argv) > 2 else ""
    if cmd == "vol":
        print("当前音量", x.get_volume())
    elif cmd == "setvol":
        x.set_volume(int(arg))
        print("已设置音量", arg)
    elif cmd == "text":
        x.play_text(arg or "测试")
        print("已播报")
    elif cmd == "music":
        x.play_music()
        print("已开始播放音乐")
    else:
        print("用法: xiaoai.py [vol|setvol N|text 文本|music]")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
