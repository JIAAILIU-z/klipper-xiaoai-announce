# Klipper 小米音箱播报

> `klipper-xiaoai-announce` · 打印完成 / 报错 / 断料，让小爱音箱说话

小爱音箱是 WiFi 音箱，走米家云端接口控制（登录与调用交给 [mijiaAPI](https://github.com/Do1e/mijia-api)）。程序在 Moonraker 旁边跑一个 Python 进程，主机不需要声卡、蓝牙，也不用装音频软件。

```
Moonraker(print_stats) ──┐
                         ├─> announce.py ──> 小米云 MIoT ──> 小爱音箱
ACE(runout_watch)  ──────┘        （HTTP 轮询，2 秒一次）
```

---

## 功能

- 打印完成播报，可带耗时（`1 小时 23 分钟`）
- 打印报错播报
- **断料播报**（需要 Anycubic ACE + 驱动补丁，见下文）
- 重要事件（断料 / 报错）重复 N 遍，默认 3 遍
- 跟随打印机端的「播报开关」变量，可随时静音
- 音量自动校正：已经等于目标值就不动（避免每次播报前"叮"一声）

没有 ACE 盒子、也没配 `[save_variables]` 的机器可以直接用，完成和报错播报照常，
断料那一条只是不会触发。程序启动时会打印一行 `断料播报：关闭（没有 ace 对象）`。

---

## 快速开始

### 1. 装依赖

```bash
sudo apt install -y python3-venv
python3 -m venv ~/xiaoai-venv
~/xiaoai-venv/bin/pip install mijiaAPI
```

### 2. 登录米家账号

```bash
git clone https://github.com/JIAAILIU-z/klipper-xiaoai-announce.git ~/klipper-xiaoai-announce
cd ~/klipper-xiaoai-announce

~/xiaoai-venv/bin/mijiaAPI login
```

终端里会直接画出二维码，后面还会给一条二维码图片的链接，用手机扫哪个都行。拿到**米家 APP → 扫一扫**里扫，手机上点一下确认。

登录态存在 `~/.config/mijia-api/auth.json`（权限 600），由 [mijiaAPI](https://github.com/Do1e/mijia-api) 维护：之后的请求会自动带 `deviceId` / `pass_o` / 米家 APP UA 续期，正常情况下不用再扫。只有报 `LoginError: 刷新Token失败` 时才需要重新扫一次。

二维码 5 分钟有效，超时就重跑一遍命令。

### 3. 查设备 DID

```bash
~/xiaoai-venv/bin/mijiaAPI -l
```

找到音箱那一行，把 `did`（纯数字）记下来。

### 4. 配置

```bash
cp config.example.ini config.ini
vi config.ini     # 填 did，按需改文案
```

### 5. 试一句

```bash
cd ~/klipper-xiaoai-announce
~/xiaoai-venv/bin/python announce.py --test
```

音箱开口了就说明通了。

### 6. 常驻

```bash
sudo cp systemd/xiaoai-announce.service /etc/systemd/system/
sudo vi /etc/systemd/system/xiaoai-announce.service   # 改 User 和路径
sudo systemctl daemon-reload
sudo systemctl enable --now xiaoai-announce
journalctl -u xiaoai-announce -f
```

`ExecStart` 里的 python 要指向 venv（`~/xiaoai-venv/bin/python`），系统自带的 python3 里没有 mijiaAPI。

---

## 配置项

```ini
[xiaoai]
did = 123456789        # 必填
volume = 45            # 填 0 表示不改音量

[announce]
enabled = true
complete = 打印完成啦，这次耗时{duration}，可以去取件了。
error = 打印出问题啦，请去看看打印机。
runout = 断料了，{slot} 槽的料用完了，打印已经暂停，请换料后继续。
repeat = 3             # 断料/报错重复遍数
repeat_interval = 8    # 两遍之间间隔（秒），要大于一句朗读时长

[moonraker]
url = http://127.0.0.1:7125
interval = 2
```

占位符：`{duration}` `{file}` `{date}` `{slot}` `{reason}`。

## 播报开关（可选）

想在 Fluidd 里一键静音，就在 Klipper 配置里加一个变量和一个宏：

```ini
[gcode_macro 播报开关]
gcode:
    {% set v = printer.save_variables.variables.announce_enabled|default(1)|int %}
    {% set v = 0 if v else 1 %}
    SAVE_VARIABLE VARIABLE=announce_enabled VALUE={v}
    RESPOND TYPE=echo MSG="播报已{'开启' if v else '关闭'}"

[gcode_macro 播报开]
gcode: SAVE_VARIABLE VARIABLE=announce_enabled VALUE=1

[gcode_macro 播报关]
gcode: SAVE_VARIABLE VARIABLE=announce_enabled VALUE=0
```

`announce.py` 每次触发前都会读这个变量；读不到就当作"开"。

## 断料播报（可选，需 ACE）

断料时驱动通常调 `PAUSE`，状态变成 `paused` 而不是 `error`，只监听终态的播报器会漏掉。本仓库的判断条件是：

```
状态 printing -> paused
  且（当前槽 ACE 报 empty  或  runout_watch.last 刚发生变化）
  => 判定为断料，播报
```

`ace` 对象是 [Anycubic ACE Pro 驱动](https://github.com/) 暴露的。没有 ACE 时这段不会触发，`runout` 那行留着没影响。

断料后 `current_index` 可能已经被切走（面板换槽、驱动重设都会），槽号别读它，从 `runout_watch.last` 的文字里取 `T数字`，代码里已经这么处理。

---

## 排障

| 现象 | 原因 / 处理 |
|---|---|
| 日志显示"播报：xxx"，音箱没声音 | 99% 是 TTS 参数格式。动作入参必须是裸字符串数组 `["文本"]`，写成 `[{"value": "文本"}]` 云端照样返回 `code 0` 但设备不出声 |
| `-704220025 Action参数个数不匹配` | 执行动作时入参的键名是 `in`，不是 `value`（属性读写才用 `value`） |
| `LoginError: 刷新Token失败，请重新登录` | 登录态彻底过期，重跑 `mijiaAPI login` 扫码，然后重启服务 |
| `piid` 读写报 `code=-704042011` | 设备不支持该属性，或 `siid/piid` 与型号不符，按 <https://miot-spec.org/miot-spec-v2/instance> 查 |
| 静音状态改不掉 | `siid2.piid2` 是云端缓存，写入不生效，读回来还是旧值。写"播报前解除静音"没用 |
| 4 秒的测试打印没触发 | 轮询间隔太大，`interval` 改 2 秒 |
| 播报完音乐自己响了 | 音箱行为：TTS 结束后续播之前的内容，与程序无关 |
| 想听但怕吵 | 把 `repeat` 改 1，或把 `volume` 调低 |

## 安全与隐私

- `~/.config/mijia-api/auth.json` 是米家账号的登录态，等于账号密码，能控制账号下所有设备。权限保持 600，别提交、别截图
- 扫码过程不经过本程序，密码也不用交给它；登录态由 mijiaAPI 维护，它只做搬运
- 本程序只调 `miotspec` 的属性读写和 `play-text`，不拉取对话记录、不上传打印数据

## 已知限制

- 依赖小米云，断网即失效；云端对部分指令只回 `code 0` 不给执行结果，以音箱是否出声为准
- 音箱换型号后 `siid/aiid` 可能不同，`play-text` 不一定是 `5/1`，需按 <https://miot-spec.org/miot-spec-v2/instance?type=型号urn> 查
- 不支持播放指定歌单 / URL（这台设备就没开放）
- 只有一台音箱；多台需要自己扩 `did` 列表

## License

MIT
