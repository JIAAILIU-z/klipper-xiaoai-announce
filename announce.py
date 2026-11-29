#!/usr/bin/env python3
"""打印事件 → 小爱音箱语音播报（走小米云，不需要主机有声卡）。

监听本机 Moonraker，三种情况播报：
  - 打印完成（complete）
  - 打印出错（error）
  - 断料导致暂停（printing -> paused，且 ACE 报告槽位为空 / 刚记录断料）

用法：
  python3 announce.py                常驻
  python3 announce.py --test         立刻播一句完成文案
  python3 announce.py --test-runout  立刻播一句断料文案
  python3 announce.py --once         只查一次状态
"""
import configparser
import os
import re
import sys
import time
from datetime import datetime

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from xiaoai import Xiaoai, XiaoaiError  # noqa: E402

CONF_PATH = os.path.join(BASE_DIR, "config.ini")
PRINTING = ("printing", "paused")


def log(msg):
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def load_conf():
    c = configparser.ConfigParser()
    if not c.read(CONF_PATH, encoding="utf-8"):
        raise SystemExit("找不到 %s（从 config.example.ini 复制一份）" % CONF_PATH)
    return c


def fmt_duration(seconds):
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    if h and m:
        return "%d 小时 %d 分钟" % (h, m)
    if h:
        return "%d 小时" % h
    if m:
        return "%d 分钟" % m
    return "不到 1 分钟"


class Notifier(object):
    def __init__(self):
        self.conf = load_conf()
        self.mr = self.conf.get("moonraker", "url", fallback="http://127.0.0.1:7125").rstrip("/")
        self.interval = self.conf.getint("moonraker", "interval", fallback=2)
        self.volume = self.conf.getint("xiaoai", "volume", fallback=0)
        did = self.conf.get("xiaoai", "did", fallback="").strip()
        self.announce_on = self.conf.getboolean("announce", "enabled", fallback=True)
        self.text_done = self.conf.get("announce", "complete",
                                       fallback="打印完成啦，可以去取件了。")
        self.text_err = self.conf.get("announce", "error",
                                      fallback="打印出问题啦，请去看看打印机。")
        self.text_runout = self.conf.get(
            "announce", "runout",
            fallback="断料了，{slot} 槽的料用完了，打印已经暂停，请换料后继续。")
        self.repeat = self.conf.getint("announce", "repeat", fallback=3)
        self.repeat_interval = self.conf.getint("announce", "repeat_interval", fallback=8)
        self.x = Xiaoai(did=did or None)

    # ------------------------------------------------------------ Moonraker
    def query(self):
        # save_variables 和 ace 都是可选对象：没配 [save_variables]、没有 ACE 盒子时，
        # Moonraker 一般返回空字典（实测 200 + "ace": {}），旧版本则可能直接报错，
        # 所以这里留一次降级，只查 print_stats 也能继续工作。
        names = "print_stats&save_variables&ace"
        r = requests.get("%s/printer/objects/query?%s" % (self.mr, names), timeout=6)
        if r.status_code >= 400:
            r = requests.get("%s/printer/objects/query?print_stats" % self.mr, timeout=6)
        r.raise_for_status()
        return r.json()["result"]["status"]

    @staticmethod
    def switch_on(status):
        """打印机端播报开关（save_variables 的 announce_enabled），读不到当开着。"""
        variables = (status.get("save_variables") or {}).get("variables") or {}
        raw = variables.get("announce_enabled")
        if raw is None:
            return True
        if isinstance(raw, bool):
            return raw
        try:
            return int(raw) != 0
        except (TypeError, ValueError):
            return str(raw).strip().lower() not in ("0", "false", "off", "no", "")

    # ------------------------------------------------------------ 播报
    def run_announce(self, text, repeat=1):
        if self.volume:
            try:
                cur = self.x.get_volume()
                # 音量已经对就不动，避免每播一次都响一声音量提示音
                if cur is None or int(cur) != int(self.volume):
                    self.x.set_volume(self.volume)
                    log("音量 %s -> %s" % (cur, self.volume))
            except XiaoaiError as exc:
                log("设置音量失败：%s" % exc)
        if not (self.announce_on and text):
            log("播报已关闭，跳过")
            return
        repeat = max(1, int(repeat or 1))
        for i in range(repeat):
            tag = "播报 %d/%d" % (i + 1, repeat) if repeat > 1 else "播报"
            log("%s：%s" % (tag, text))
            try:
                self.x.play_text(text)
            except XiaoaiError as exc:
                log("播报失败：%s" % exc)
                return
            if i + 1 < repeat:
                # 等这一遍念完，间隔太短会把上一句截断
                time.sleep(max(self.repeat_interval, 0))

    def on_complete(self, st):
        text = self.text_done.format(
            duration=fmt_duration(st.get("print_duration")),
            file=st.get("filename") or "",
            date=datetime.now().strftime("%H:%M"))
        self.run_announce(text, repeat=1)

    def on_error(self, st):
        text = self.text_err.format(
            file=st.get("filename") or "",
            date=datetime.now().strftime("%H:%M"))
        self.run_announce(text, repeat=self.repeat)

    def on_runout(self, st, ace, reason):
        # 槽号优先从原因里取：断料后 current_index 可能已被切走
        m = re.search(r"T(\d+)", reason or "")
        if m:
            slot = "T%s" % m.group(1)
        else:
            idx = ace.get("current_index")
            slot = "T%d" % int(idx) if isinstance(idx, (int, float)) else "当前"
        text = self.text_runout.format(
            slot=slot,
            file=st.get("filename") or "",
            reason=reason,
            date=datetime.now().strftime("%H:%M"))
        log("断料原因：%s" % reason)
        self.run_announce(text, repeat=self.repeat)

    # ------------------------------------------------------------ 判定
    @staticmethod
    def runout_hit(ace, reason_now, reason_prev):
        """这次暂停是不是断料引起的。

        两个信号，命中任一即可：
          - 当前槽被 ACE 判为 empty（换料后会变回 ready）
          - runout_watch.last 相对上一次轮询发生变化（覆盖"槽不报空但推不动"）
        """
        idx = ace.get("current_index")
        slots = ace.get("slots") or []
        slot_status = ""
        if isinstance(idx, int) and 0 <= idx < len(slots):
            slot_status = slots[idx].get("status", "")
        if slot_status == "empty":
            return True
        return bool(reason_now) and reason_now != reason_prev

    # ------------------------------------------------------------ 主循环
    def loop(self):
        log("启动：Moonraker=%s 间隔=%ds 音量=%s 播报=%s" % (
            self.mr, self.interval, self.volume or "不改", self.announce_on))
        prev = None
        prev_reason = ""
        last_fire = 0.0
        last_pause_fire = 0.0
        while True:
            try:
                st = self.query()
            except Exception as exc:
                log("查询 Moonraker 失败：%s" % exc)
                time.sleep(self.interval)
                continue
            ps = st.get("print_stats", {})
            ace = st.get("ace") or {}
            state = ps.get("state")
            reason = str((ace.get("runout_watch") or {}).get("last") or "").strip()

            if prev is None:
                # 启动时只记录状态，不补播历史任务
                log("当前状态 %s（不触发）" % state)
                log("打印机端播报开关：%s" % ("开" if self.switch_on(st) else "关"))
                log("断料播报：%s" % ("可用（检测到 ace）" if ace else "关闭（没有 ace 对象）"))
                if reason:
                    log("ACE 上次断料记录：%s" % reason)
                prev, prev_reason = state, reason
                time.sleep(self.interval)
                continue

            if state != prev:
                log("状态变化 %s -> %s" % (prev, state))
                if state in ("complete", "error"):
                    now = time.time()
                    if prev in PRINTING and now - last_fire >= 30:
                        last_fire = now
                        if not self.switch_on(st):
                            log("打印机端播报开关是关的，跳过")
                        elif state == "complete":
                            self.on_complete(ps)
                        else:
                            self.on_error(ps)
                    else:
                        log("重复或异常跃迁，跳过播报")
                elif state == "paused" and prev == "printing":
                    if self.runout_hit(ace, reason, prev_reason):
                        now = time.time()
                        if now - last_pause_fire >= 30:
                            last_pause_fire = now
                            if not self.switch_on(st):
                                log("打印机端播报开关是关的，跳过")
                            else:
                                self.on_runout(ps, ace, reason or "缓冲器推不动")
                        else:
                            log("断料播报防抖，跳过")
                    else:
                        log("打印暂停（不是断料），不播报")
                prev = state

            prev_reason = reason
            time.sleep(self.interval)


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    n = Notifier()
    if arg == "--test":
        log("测试：播报完成文案")
        n.on_complete({"print_duration": 5400, "filename": "test.gcode"})
        return 0
    if arg == "--test-runout":
        st = n.query()
        ace = st.get("ace") or {}
        reason = ((ace.get("runout_watch") or {}).get("last") or "").strip() or "（测试）模拟断料"
        log("测试：播报断料文案")
        n.on_runout(st.get("print_stats") or {}, ace, reason)
        return 0
    if arg == "--once":
        st = n.query()
        print(st.get("print_stats"))
        print("打印机端播报开关：", "开" if n.switch_on(st) else "关")
        print("音箱音量：", n.x.get_volume())
        return 0
    try:
        n.loop()
    except KeyboardInterrupt:
        log("收到中断，退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
