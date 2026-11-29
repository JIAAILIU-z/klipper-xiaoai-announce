# klipper-xiaoai-announce

**打印完成 / 报错 / 断料 → 小爱音箱说话。**

走小米云 MIoT 接口，主机不需要声卡、不需要蓝牙、不需要装任何音频软件。跑在 Moonraker 旁边，一个 Python 进程 + 一个 systemd 服务就能用。

```
Moonraker(print_stats) ──┐
                         ├─> announce.py ──> 小米云 MIoT ──> 小爱音箱
ACE(runout_watch)  ──────┘        （HTTP 轮询，2 秒一次）
```

---

## 为什么不是现成的那些方案

| 方案 | 做法 | 不适合的场景 |
|---|---|---|
| `klipper_voice` 等插件 | 在主机上播 mp3（mpg123/aplay） | 主机没有声卡、打印在别的房间 |
| edge-tts + `gcode_shell_command` | 主机调 TTS 再用本机音箱放 | 同上；且要 root 权限跑 shell |
| `pushraker` / `klipper-notify` / Moonraker apprise | 推送手机通知 | 想要"声音"，不是通知栏 |
| `xvhuan/xiaoi` | 通用小爱 TTS 工具（node，CLI/MCP/Webhook） | 不含打印状态判定，要自己拼 Moonraker 事件 |

小爱音箱是 **WiFi 音箱**，控制走小米云，所以完全可以反过来：让打印机去控制一台放在客厅的音箱。这个仓库就是把这条路走通的最小实现。

## 功能

- 打印完成播报，可带耗时（`1 小时 23 分钟`）
- 打印报错播报
- **断料播报**（需要 Anycubic ACE + 本仓库的驱动补丁，见下文；也可只用前两项）
- 重要事件（断料 / 报错）重复 N 遍，默认 3 遍
- 跟随打印机端的「播报开关」变量，可随时静音
- 音量自动校正：已经等于目标值就不动（避免每次播报前"叮"一声）

---

## 快速开始

### 1. 装依赖

```bash
sudo apt install -y python3-venv
python3 -m venv ~/xiaoai-venv
~/xiaoai-venv/bin/pip install micloud requests
```

### 2. 拿凭据

```bash
git clone https://github.com/JiaAiLiuzkj/klipper-xiaoai-announce.git ~/klipper-xiaoai-announce
cd ~/klipper-xiaoai-announce

XM_USER=你的小米账号 XM_PASS=你的密码 ~/xiaoai-venv/bin/python login.py url
```

如果提示需要短信验证，浏览器打开它给的链接完成验证，然后：

```bash
XM_USER=你的小米账号 XM_PASS=你的密码 ~/xiaoai-venv/bin/python login.py wait
```

成功后会生成 `creds.json`（权限 600），里面四个值等于账号登录态，**不要提交、不要截图**。

### 3. 查设备 DID

```bash
~/xiaoai-venv/bin/python - <<'EOF'
import json, os
from micloud import MiCloud
d = json.load(open(os.path.expanduser("~/klipper-xiaoai-announce/creds.json")))
mc = MiCloud()
mc.user_id, mc.ssecurity, mc.service_token = d["userId"], d["ssecurity"], d["serviceToken"]
mc.default_server = "cn"
for dev in mc.get_devices():
    print(dev.get("did"), dev.get("name"), dev.get("model"))
EOF
```

把音箱那一行的 `did` 记下来（纯数字）。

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

`ace` 对象是 [Anycubic ACE Pro 驱动](https://github.com/) 暴露的。如果你没有 ACE，这段逻辑不会触发，配置里的 `runout` 一行留着无妨。

实测中还有一个细节：断料后 `current_index` 可能已经被切走（面板换槽、驱动重设都会），所以槽号不要读 `current_index`，要从 `runout_watch.last` 的文字里取 `T数字`——代码里已经这么处理。

---

## 排障

| 现象 | 原因 / 处理 |
|---|---|
| 日志显示"播报：xxx"，音箱没声音 | 99% 是 TTS 参数格式。`in` 必须是裸字符串数组 `["文本"]`，写成 `[{"value": "文本"}]` 云端照样返回 `code 0` 但设备不出声 |
| `code=-6 invalid request` | 请求体没套 `{"params": ...}` |
| `code=-4 / 4` | 凭据过期，重跑 `login.py refresh` |
| `code=70016` | 账号密码错（注意是小米账号密码，不是验证码） |
| 登录一直要短信、提示风控 `20024` | 短时间重试太多会被限制（约 39 分钟）。等一会儿再试，别连续刷 |
| 静音状态改不掉 | `siid2.piid2` 是云端缓存，写入不生效。**不要写"播报前解除静音"**，它只会骗你自己 |
| 4 秒的测试打印没触发 | 轮询间隔太大，`interval` 改 2 秒 |
| 播报完音乐自己响了 | 音箱自身行为：TTS 结束后会续播之前的音乐，与本程序无关 |
| 想听但怕吵 | 把 `repeat` 改 1，或把 `volume` 调低 |

## 安全与隐私

- `creds.json`（userId/ssecurity/serviceToken/cUserId）等于小米账号登录态，能控制账号下所有设备。权限设 600，别进 git（`.gitignore` 已排除）
- `login.py` 不会把密码写盘；`wait` 阶段需要密码时重新询问
- 本程序只调 `miotspec` 的四个接口（读/写属性、执行动作），不拉取任何对话记录、不上传任何打印数据

## 已知限制

- 依赖小米云，断网即失效；云端对部分指令"收下不回执"，只能靠听
- 音箱换型号后 `siid/aiid` 可能不同，`play-text` 不一定是 `5/1`，需按 <https://miot-spec.org/miot-spec-v2/instance?type=型号urn> 查
- 不支持播放指定歌单 / URL（这台设备就没开放）
- 只有一台音箱；多台需要自己扩 `did` 列表

## License

MIT
