<div align="center">

# 💧 久坐提醒器 StandupReminder

**久坐党专属**：到点提醒喝水、起身走动；开会自动让路，按指数间隔温柔催促；手机也能收到。

[![Release](https://img.shields.io/github/v/release/FrankJiaShu/standup-reminder?label=%E6%9C%80%E6%96%B0%E7%89%88)](https://github.com/FrankJiaShu/standup-reminder/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)](https://github.com/FrankJiaShu/standup-reminder/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B-yellow)](https://www.python.org/downloads/)

![控制台预览](docs/screenshot.png)

[下载 exe](https://github.com/FrankJiaShu/standup-reminder/releases) · [配置 DIY](#️-配置全部可-diy) · [手机提醒](#-手机上收到提醒) · [常见问题](#-常见问题)

</div>

---

## ✨ 特性

| | 功能 | 说明 |
|---|---|---|
| 🖥 | **系统托盘** | 水滴图标；双击打开控制台，悬停看前三个任务倒计时 |
| 🌐 | **Web 控制台** | 大字倒计时、状态徽章、今日统计、事件流，远程"我做到了" |
| ⏰ | **多类型 DIY** | 喝水/起身/任意自定义，间隔随便改，⚙️ 面板或 config.json 即改即生效 |
| 📅 | **cron 时段** | 默认仅工作日提醒；时段外完全静默，开启后立即补提 |
| 🔔 | **提前预告** | 到点前 5 分钟先说"该准备了"（时长可配） |
| 📈 | **指数重提** | 没确认就按 2→4→8→…→30 分钟温柔催促，绝不放弃 |
| 🤫 | **开会让路** | 手动开会模式，或键鼠空闲 ≥6 分钟自动判定；静默顺延，回来补提 |
| 📱 | **手机提醒** | 企微群机器人 webhook 推送 + Tailscale 看板，人不在电脑也能收 |
| 🪶 | **零负担** | 纯标准库 HTTP 服务，3 个纯 Python 依赖，无数据库无公网依赖 |

### 🧰 方式一：安装器（推荐，含向导/卸载/开机自启）

到 [**Releases**](https://github.com/FrankJiaShu/standup-reminder/releases) 下载 `StandupReminder-Setup-x.x.x-win.exe`，向导里可选安装目录、桌面快捷方式（程序 + 独立窗口控制台）与开机自启，带卸载程序。默认安装到 `%LOCALAPPDATA%\Programs\StandupReminder`，**无需管理员**。

### 🚀 方式二：便携 exe，双击即用

下载 `StandupReminder.exe`，放到任意目录双击运行——无需 Python，功能与安装版完全一致。

> 首次运行 Windows 可能弹 SmartScreen（未签名的开源程序），点"仍要运行"；个别杀软误报属 PyInstaller 打包通病，添加信任即可。源码全在这里，欢迎自行审查与编译。

### 🧑‍💻 方式三：开发者，源码运行

前提：**Windows 10/11 + Python 3.10+**（安装时勾选 *"Add python.exe to PATH"* 与 *py launcher*），仅此而已。

```bat
py -m pip install -r requirements.txt   :: 3 个纯 Python 依赖：托盘/图标/Win 通知
py reminder.py --test                    :: 自检：调度 + Web API + 一条真实通知
start.vbs                                :: 无窗口启动（托盘 + 控制台）
安装开机自启.bat                          :: 可选：开机自动运行
```

### 📄 配置文件在哪？

统一在 **`%APPDATA%\StandupReminder\config.json`**（资源管理器地址栏粘贴 `%APPDATA%\StandupReminder` 即达），与程序安装位置无关。首次运行自动生成；旧版放在程序旁的 `config.json` 启动时会自动迁移到新位置。

### 🎮 使用

| 操作 | 效果 |
|---|---|
| **双击托盘图标** / 桌面"控制台"快捷方式 | 打开**独立应用窗口**（Edge/Chrome --app 模式，无地址栏无标签栏，不像浏览器页面） |
| 托盘右键菜单 | 我做到了 ✓（全部） / 立即提醒 / 开会模式 / 打开控制台 / 退出 |
| 控制台卡片按钮 | 单类"我做到了" / 全部完成 / 开会模式开关 |
| 弹提醒后不处理 | 按指数间隔重提，直到你确认 |

## ⏰ 提醒逻辑

```
正常运行（每类独立计时，默认喝水 45min / 起身 60min）
   │
   ├─ 到点前 5 分钟 ──→ 🔔 预告："该准备了"
   │
   ├─ 到点 ─┬─ 开会模式 或 键鼠空闲≥6min ──→ 🤫 静默顺延（2→4→8→…→30 分钟封顶）
   │        │                                  └─ 恢复后立刻补提
   │        └─ 正常 ──→ 💬 弹窗 + 企微推送
   │                       └─ 未确认 → 指数重提，直到"我做到了"
   │
   └─ cron 时段外（周末/夜间）──→ 完全静默，时段开启后立即补提
```

## ⚙️ 配置（全部可 DIY）

两种等效方式，改动**立即生效**（无需重启）：

1. 控制台右上 **⚙️ 设置**：增删提醒类型（emoji/名称/间隔）、cron 时段、预告/空闲/指数参数、企微推送；
2. 直接编辑 `config.json`（首次运行自动生成默认值，保存后 5 秒内热加载）：

```json
{
  "types": [
    { "key": "water", "name": "喝水",     "emoji": "💧", "interval_min": 45 },
    { "key": "stand", "name": "起身走动", "emoji": "🚶", "interval_min": 60 }
  ],
  "cron": "* * * * 1-5",
  "prepare_ahead_min": 5,
  "idle_threshold_min": 6,
  "first_retry_min": 2,
  "retry_factor": 2,
  "max_retry_min": 30,
  "wecom_webhook": { "enabled": false, "url": "", "push_fire": true, "push_prepare": false },
  "tailscale_dns": ""
}
```

**cron 常用示例**（标准五段：分 时 日 月 周，0/7=周日，支持 `* , - /`）：

| 表达式 | 含义 |
|---|---|
| `* * * * 1-5` | 周一至周五全天（默认） |
| `* 9-19 * * 1-5` | 工作日 9:00–19:59 |
| `0/30 9-18 * * *` | 工作日 9:00–18:59，每半小时检查一次 |

- 周期改动按新周期重新计时，未确认的提醒与今日统计保留
- 每类可写自定义提醒文案 `msg`（如健康警示）；**留空用内置默认**——"起身走动"默认就是前列腺炎/精索静脉曲张警示文案，"喝水"默认温和提示
- `WEB_PORT / BASE_PATH` 在 `reminder.py` 顶部（改后需重启）
- 想接日历/会议软件自动判开会：扩展 `deferred_now()` 一个函数即可

## 📱 手机上收到提醒

### 企微群机器人（推送通道）

1. 群设置 → 群机器人 → 添加 → 复制 webhook 地址；
2. 填入 ⚙️ 设置（或 `config.json` 的 `wecom_webhook` 段）并启用。

| 字段 | 说明 |
|---|---|
| `enabled` | 推送开关 |
| `url` | 群机器人 webhook 地址 |
| `push_fire` | 正式提醒（到点/指数重提）推群 |
| `push_prepare` | 预告也推群（默认关，避免刷群） |

消息末尾自带看板链接，手机点开即可"我做到了"；推送异步发送，webhook 挂了不影响本地调度。

> ⚠️ webhook 地址含 key ＝ 往群里发消息的权限，勿外传、勿提交到公共仓库。

### Tailscale 看板（网页通道）

1. 电脑与手机登录**同一 Tailscale 账号**；
2. 电脑端跑一次 **`配置Tailscale访问.bat`**（等价 `tailscale serve --bg --set-path=/remind http://127.0.0.1:8767`，持久生效）；
3. 手机浏览器打开 `https://<机器名>.<你的tailnet>.ts.net/remind/`——任何网络可达、端到端加密、不经公网。

> 网页是看板 + 远程操作；手机网页后台收不到推送（浏览器限制），可靠到达请走上面的企微推送。

### 单实例与配置位置

所有安装方式（安装器/便携 exe/源码）共用同一份配置与单实例锁，同时只能运行一个；`config.json` 统一在 `%APPDATA%\StandupReminder\`，升级/换目录不用重配。

## ❓ 常见问题

<details>
<summary><b>SmartScreen / 杀软报毒？</b></summary>

未签名开源程序的常见现象。SmartScreen 点"仍要运行"；杀软添加信任即可，介意可从源码自行编译（README 有完整步骤），或给 Release 提交 issue 反馈。
</details>

<details>
<summary><b>手机打不开 ts.net 地址？</b></summary>

三查：① 手机 Tailscale App 是否 Connected；② Safari 自动 http→https 升级（直接用 https 地址可避开）；③ 第三方安全软件的入站拦截。
</details>

<details>
<summary><b>8767 端口被占了？</b></summary>

改 `reminder.py` 顶部的 `WEB_PORT`（重启生效）。若与其他服务冲突，程序启动时会直接报错而不是静默抢端口。
</details>

<details>
<summary><b>企微消息没收到？</b></summary>

看启动日志里"企微webhook返回异常/发送失败"行；确认 `wecom_webhook.enabled=true` 且 `url` 完整（含 `key=`）；webhook 地址复制时别带上多余空格。
</details>

## 🛠 开发与发版

- 自检：`py reminder.py --test`（调度 6 场景 + Web API 端到端 + 真实通知）
- 打包由 GitHub Actions 自动完成：`git tag v1.2.3 && git push origin v1.2.3` → 自动出安装器 + exe + zip 三资产 Release；重建某版本：Actions 手动运行 Release 工作流填 tag
- 完整发版流程（版本号规则、验收清单、撤版方法）：**[docs/RELEASE.md](docs/RELEASE.md)**
- runner 从仓库文件打包，`config.json` 不在仓库，天然不会泄漏

## 📄 License

[MIT](LICENSE) © 2026 FrankJiaShu
