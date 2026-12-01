#!/usr/bin/env python3
"""小爱音箱控制（基于 mijiaAPI）。

登录态由 mijiaAPI 自己管理，默认放在 ~/.config/mijia-api/auth.json：

  mijiaAPI login        扫码登录（终端里会画出二维码）
  mijiaAPI -l           列出账号下的设备，用来查 did

token 快到期时 mijiaAPI 会带 deviceId / pass_o / 米家 APP UA 自动续期，
续不动才会抛 LoginError，这时重新扫码再重启服务即可。
"""
import os

AUTH_DEFAULT = os.environ.get(
    "MIJIA_AUTH", os.path.expanduser("~/.config/mijia-api/auth.json"))

SIID_SPEAKER = 2      # 音箱：piid1 音量、piid2 静音
SIID_PLAY = 3         # 播放控制
SIID_AI = 5           # 语音助手：aiid1 play-text

# 云端偶发 code=1：网关已收下指令，但不确定是否执行，当成功处理
OK_CODES = (0, 1)


class XiaoaiError(Exception):
    pass


class Xiaoai(object):
    def __init__(self, did=None, auth_path=None):
        self.auth_path = auth_path or AUTH_DEFAULT
        self.did = str(did or os.environ.get("XIAOAI_DID") or "").strip()
        if not self.did:
            raise XiaoaiError("缺少设备 DID：在 config.ini 的 [xiaoai] did 填上，"
                              "不知道填什么就先执行 mijiaAPI -l 看设备列表")
        self._api = None

    # ---------------------------------------------------------------- 底层
    def _client(self):
        if self._api is None:
            if not os.path.exists(self.auth_path):
                raise XiaoaiError("找不到登录态 %s，先执行 mijiaAPI login 扫码"
                                  % self.auth_path)
            try:
                from mijiaAPI import mijiaAPI
            except ImportError:
                raise XiaoaiError("没装 mijiaAPI：pip install mijiaAPI")
            api = mijiaAPI(self.auth_path)
            if not api.auth_data:
                raise XiaoaiError("登录态文件是空的，重新执行 mijiaAPI login")
            self._api = api
        return self._api

    def _wrap(self, func, *args):
        from mijiaAPI import APIError, LoginError
        try:
            return func(*args)
        except LoginError:
            self._api = None
            raise XiaoaiError("登录态失效，重新执行 mijiaAPI login 扫码，再重启服务")
        except APIError as exc:
            raise XiaoaiError("米家接口报错：%s" % exc)
        except XiaoaiError:
            raise
        except Exception as exc:
            self._api = None
            raise XiaoaiError("请求异常：%s" % exc)

    # ---------------------------------------------------------------- 动作
    def action(self, siid, aiid, args=None):
        item = {"did": self.did, "siid": siid, "aiid": aiid}
        if args is not None:
            # 动作入参的键是 "in"（MIoT 原生叫法）。
            # 写成 "value" 云端会回 -704220025「Action参数个数不匹配」。
            item["in"] = args
        res = self._wrap(self._client().run_action, item)
        code = res.get("code")
        if code not in OK_CODES:
            raise XiaoaiError("动作执行失败 code=%s %s"
                              % (code, res.get("message", "")))
        return res

    def play_text(self, text):
        # 关键：入参必须是裸字符串数组 ["文本"]。
        # 写成 [{"value": "文本"}] 云端同样返回 code 0，但设备不出声（踩过坑）。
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
    def _prop_get(self, piid):
        item = {"did": self.did, "siid": SIID_SPEAKER, "piid": piid}
        res = self._wrap(self._client().get_devices_prop, item)
        if res.get("code") not in OK_CODES:
            raise XiaoaiError("读属性失败 code=%s" % res.get("code"))
        return res.get("value")

    def _prop_set(self, piid, value):
        item = {"did": self.did, "siid": SIID_SPEAKER, "piid": piid, "value": value}
        res = self._wrap(self._client().set_devices_prop, item)
        if res.get("code") not in OK_CODES:
            raise XiaoaiError("写属性失败 code=%s" % res.get("code"))
        return True

    def set_volume(self, value):
        return self._prop_set(1, int(value))

    def get_volume(self):
        return self._prop_get(1)

    def get_mute(self):
        """True = 已静音。静音时 play-text 无声，只有按键音会响。"""
        return bool(self._prop_get(2))

    def set_mute(self, muted):
        return self._prop_set(2, bool(muted))


if __name__ == "__main__":
    import sys

    x = Xiaoai()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "vol"
    if cmd == "vol":
        print("音量", x.get_volume(), "静音", x.get_mute())
    elif cmd == "text":
        x.play_text(sys.argv[2] if len(sys.argv) > 2 else "测试")
        print("已播报")
    else:
        print("用法: xiaoai.py [vol|text 文本]")
