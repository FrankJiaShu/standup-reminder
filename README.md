# 久坐提醒器（Windows 托盘 + Web 控制台）

多类型定时提醒（喝水 / 起身走动），开会/离开时静默顺延并按**指数间隔**重提。附带 Web 控制台：实时倒计时、状态、今日统计、事件流，支持远程操作。

## 下载安装

**普通用户（推荐）**：到 [Releases](https://github.com/FrankJiaShu/standup-reminder/releases) 下载 `StandupReminder.exe`，双击即用——无需 Python，托盘图标 + 控制台 + 企微推送全功能。首次运行 Windows 可能弹 SmartScreen（未签名的开源程序），点"仍要运行"；个别杀软误报属 PyInstaller 打包通病，添加信任即可（源码全在这里，可自行审查/自行编译）。

**开发者 / 愿意装 Python 的**：

前提：**Windows 10/11 + Python 3.10+**（[python.org](https://www.python.org/downloads/) 安装时勾选 "Add python.exe to PATH" 和 "py launcher"）。仅此而已——无数据库、无公网服务、纯本地运行。

```bat
py -m pip install -r requirements.txt   :: 三个纯 Python 依赖：托盘/图标/Win通知
py reminder.py --test                    :: 自检 + 弹一条真实通知
start.vbs                                :: 无窗口启动（托盘 + 控制台）
安装开机自启.bat                          :: 可选：开机自动运行
```

首次运行自动生成 `config.json`（默认喝水 45 分钟 / 起身 60 分钟，仅工作日提醒），定制走 ⚙️ 设置面板或直接改该文件。手机看板/企微推送见下文对应章节。`config.example.json` 是带注释的配置模板（真实 `config.json` 含 webhook key，已 gitignore 勿提交）。

## 运行

```bat
py -m pip install -r requirements.txt
py reminder.py --test     :: 自检：调度逻辑 + Web API + 一条真实通知
start.vbs                 :: 双击启动（托盘图标 + 控制台，无黑窗口）
安装开机自启.bat           :: 跑一次，开机自动运行
```

启动后控制台地址见日志输出（本机 `http://localhost:8767`），托盘右键也有"打开控制台"。

## 控制台能看到什么

- 每类提醒的大字**倒计时**（剩多久提醒）+ 进度条 + 状态徽章（运行中 / 准备期 / 待确认 / 静默顺延中）
- **提醒时段状态**：cron 表达式 + 时段内/外一目了然
- **今日统计**：每类提醒触发次数、完成次数
- **最近事件**流（提醒、完成、开会模式开关）
- 远程操作：单类/全部"我做到了"、开关"开会模式"
- 顶部显示当前键鼠空闲检测状态

## 通过 Tailscale 从手机/其他设备看（与 fundManager 相同方式）

1. 电脑与手机登录**同一 Tailscale 账号**（同一 tailnet）。
2. 电脑端执行一次 **`配置Tailscale访问.bat`**（等价于
   `tailscale serve --bg --set-path=/remind http://127.0.0.1:8767`），映射持久生效，重启无需再配。
3. 手机浏览器访问 **https://<机器名>.<你的tailnet>.ts.net/remind/**（见下方"在新电脑上跑起来"），任何网络可达、端到端加密、不经公网。
   基金面板挂 `/fund/`，提醒器挂 `/remind/`；根路径 `https://…ts.net/` 保留为基金面板兼容入口（旧书签不失效）。

防火墙：443 入站由 tailscaled 系统服务承接，fundManager 当年已放行（`FundCockpit-Tailscale-HTTPS` 规则），无需新增；
如需直连地址 `http://100.x.x.x:8767`，参考 fundManager README 放行 8767（`remoteip=100.64.0.0/10`）。

注意：网页是**看板 + 远程操作**；弹窗提醒由这台电脑发出（手机网页后台收不到推送，浏览器限制）。

### 手机打不开 ts.net 地址？
照 fundManager 的 FAQ 三查：① 手机 Tailscale App 是否 Connected；② Safari 自动 http→https 升级（直接用上面的 https 地址可避开）；③ 第三方安全软件入站拦截。

## 提醒行为

- 每类独立计时：喝水每 45 分钟、起身走动每 60 分钟（⚙️ 可改，可加任意类型）
- 到点前 **5 分钟**先预告一次（"该接水/起身了"），到点再正式提醒（⚙️ 可改时长）
- **提醒时段 cron**：默认 `* * * * 1-5` 仅工作日提醒；标准五段表达式（分 时 日 月 周，0/7=周日），时段外完全静默、错过的提醒在时段开启后立即补提（⚙️ 可改，例 `* 9-19 * * 1-5` = 工作日 9:00–19:59）
- 开会模式（托盘勾选或控制台点击）或键鼠空闲 ≥6 分钟：到点不弹窗，按 2→4→8→16→30 分钟（封顶）**指数顺延**；恢复后立刻补提
- 弹了没确认：同样指数重提，直到点"我做到了"（托盘右键菜单或控制台按钮；**双击托盘 = 打开控制台**）

## DIY 配置（不改代码）

两种等效方式，改动**立即生效**（无需重启）：

1. 控制台右上 **⚙️ 设置**：增删提醒类型（emoji / 名称 / 间隔分钟）、改 cron 时段、预告/空闲/指数参数；
2. 直接编辑 `config.json`（首次运行自动生成默认值，保存后 5 秒内热加载）：

```json
{
  "types": [
    {"key": "water", "name": "喝水", "emoji": "💧", "interval_min": 45},
    {"key": "stand", "name": "起身走动", "emoji": "🚶", "interval_min": 60}
  ],
  "cron": "* * * * 1-5",
  "prepare_ahead_min": 5,
  "idle_threshold_min": 6,
  "first_retry_min": 2,
  "retry_factor": 2,
  "max_retry_min": 30
}
```

- 周期改动按新周期重新计时，未确认的提醒与今日统计保留
- `WEB_PORT / BASE_PATH` 仍在 reminder.py 顶部（改后需重启）
- 自动开会检测（读日历 / 会议进程 / 摄像头占用）：改 `deferred_now()` 一个函数即可

## 发版（维护者）

打包由 GitHub Actions 自动完成：`git tag v1.2.3 && git push origin v1.2.3` → 自动打包 zip 并创建 Release（含自动变更日志）。重建某个版本：Actions 页面手动运行 Release 工作流填 tag 即可。runner 上从仓库文件打包，`config.json` 不在仓库，天然不会泄漏。

## 手机上收到提醒（企微群机器人推送）

人不在电脑前时，提醒通过**企微群机器人 webhook** 推到手机（企微 App 弹通知）。配置在 `config.json` 的 `wecom_webhook` 段，⚙️ 设置面板同款可改：

| 字段 | 说明 | 当前值 |
|---|---|---|
| `enabled` | 推送开关 | `true` |
| `url` | 群设置→群机器人→添加→复制的 webhook 地址 | 已配置 |
| `push_fire` | 正式提醒（到点/指数重提）推群 | `true` |
| `push_prepare` | 提前 5 分钟预告也推群（默认关，避免刷群） | `false` |

- 消息末尾带 Tailscale 看板链接，手机点开可直接点"我做到了"
- 推送异步发送，webhook 挂了不影响本地弹窗调度
- ⚠️ webhook 地址含 key＝往群里发消息的权限，勿外传、勿提交到公共仓库
