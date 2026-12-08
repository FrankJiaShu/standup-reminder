# -*- coding: utf-8 -*-
"""久坐提醒器 —— Windows 托盘小工具 + Web 控制台

行为：
  * 多提醒类型（config.json 可自由增删，控制台“⚙️ 设置”在线改），各自按周期弹系统通知。
  * 到点前 CFG["prepare_ahead_min"] 分钟先预告一次；到点时若处于“开会模式”，或键鼠空闲超过
    CFG["idle_threshold_min"] 分钟（离开/开会），则静默顺延，并按指数间隔
    （first_retry_min → ×retry_factor → 封顶 max_retry_min）重新安排；
    仅在 cron 时段内提醒（默认工作日），时段外静默、开启后立即补提；回到电脑前也立刻补提一次。
  * 提醒未被确认时按指数间隔重提，直到确认。
  * Web 控制台（默认 :8765）：每类倒计时、状态、今日统计、事件流；
    可远程“完成”、开关“开会模式”。局域网 / Tailscale 内其他设备可直接打开。

用法：
  py reminder.py            正常启动（托盘 + 控制台；用 start.vbs 可隐藏控制台窗口）
  py reminder.py --test     自检：调度两条路径 + Web API 端到端 + 一条真实系统通知

依赖：py -m pip install -r requirements.txt
"""
import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONSOLE_WINDOW_TITLE = "久坐提醒控制台"  # 页面 <title>，也是 Edge/Chrome --app 窗口标题
_last_open_ts = 0.0  # 上次开控制台窗口的时间（3 秒节流，防托盘单击+双击连发双窗口）

TEST = "--test" in sys.argv

# ====================== 配置（config.json 为准，控制台“⚙️ 设置”在线改） ======================
DEFAULT_CONFIG = {
    "types": [
        {"key": "water", "name": "喝水",     "emoji": "💧", "interval_min": 45, "msg": ""},
        {"key": "stand", "name": "起身走动", "emoji": "🚶", "interval_min": 60,
         "msg": "久坐压迫前列腺与精索静脉，长期易诱发前列腺炎、精索静脉曲张，腰椎颈椎也一起遭殃——立刻站起来走动 2 分钟！"},
    ],
    "cron": "* * * * 1-5",      # 提醒时段：分 时 日 月 周（0/7=周日）；"* 9-19 * * 1-5"=工作日白天
    "prepare_ahead_min": 5,     # 到点前预告
    "idle_threshold_min": 6,    # 键鼠空闲视为离开/开会
    "first_retry_min": 2,       # 首次重提/顺延间隔
    "retry_factor": 2,          # 指数底数 2→4→8→…封顶
    "max_retry_min": 30,
    "wecom_webhook": {          # 企微群机器人推送（手机上靠微信/企微收到提醒）
        "enabled": False,       # 填了 webhook url 后在面板勾选启用
        "url": "",              # 群设置→群机器人→添加→复制的 webhook 地址
        "push_fire": True,      # 正式提醒（到点/指数重提）推送
        "push_prepare": False,  # 提前预告也推送
    },
    "tailscale_dns": "",        # 你的 MagicDNS 域名（如 xxx.ts.net），用于推送消息里拼看板链接；留空则不带链接
}

# 各类型“留空时的默认文案”：用户没自定义就用它（起身走动默认走健康警示路线）
BUILTIN_MSGS = {
    "stand": "久坐压迫前列腺与精索静脉，长期易诱发前列腺炎、精索静脉曲张，腰椎颈椎也一起遭殃——立刻站起来走动 2 分钟！",
}


# exe(PyInstaller) 模式下 __file__ 指向临时解压目录，程序目录须取 exe 所在目录
if getattr(sys, "frozen", False):
    _app_dir = os.path.dirname(os.path.abspath(sys.executable))
else:
    _app_dir = os.path.dirname(os.path.abspath(__file__))


def _config_dir() -> str:
    """配置统一放 Windows 规范位置 %APPDATA%\\StandupReminder，与程序所在目录解耦。"""
    base = os.environ.get("APPDATA") or _app_dir
    d = os.path.join(base, "StandupReminder")
    os.makedirs(d, exist_ok=True)
    return d


CONFIG_PATH = os.path.join(_config_dir(), "config.json")
LEGACY_CONFIG_PATH = os.path.join(_app_dir, "config.json")  # 旧版放在程序旁，启动时自动迁移
WEB_HOST = "0.0.0.0"
WEB_PORT = 8767   # 8765 被 wecom-bridge 占用
BASE_PATH          = "/remind"          # Tailscale Serve 子路径（见 配置Tailscale访问.bat）
GITHUB_URL         = "https://github.com/FrankJiaShu/standup-reminder"
APP_NAME = "久坐提醒"


# ====================== 空闲检测（Windows） ======================
class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


if sys.platform == "win32":
    ctypes.windll.kernel32.GetTickCount.restype = ctypes.c_uint32


def _get_idle_seconds() -> float:
    """键鼠无输入的秒数（GetLastInputInfo）。"""
    lii = _LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    now_tick = ctypes.windll.kernel32.GetTickCount()
    return ((now_tick - lii.dwTime) & 0xFFFFFFFF) / 1000.0


# ====================== 状态与调度 ======================
LOCK = threading.RLock()
MEETING = False                      # 手动开会模式（全局）
HISTORY = deque(maxlen=50)           # 最近事件


def now_str() -> str:
    return time.strftime("%H:%M:%S")


def log(text: str) -> None:
    with LOCK:
        HISTORY.append({"t": now_str(), "text": text})


class TypeState:
    """一种提醒类型的全部运行状态。"""

    def __init__(self, key: str, name: str, emoji: str, interval_min: int,
                 start_at: float | None = None, msg: str = "") -> None:
        self.key, self.name, self.emoji = key, name, emoji
        # msg 留空 = 用该类型的内置默认文案（BUILTIN_MSGS），再没有才退回通用文案
        self.msg = msg or BUILTIN_MSGS.get(key, "")
        # 自检模式用秒级周期，便于快速跑通调度逻辑
        self.interval_s    = 3 if TEST else interval_min * 60
        self.first_retry_s = 2 if TEST else CFG["first_retry_min"] * 60
        self.max_retry_s   = 8 if TEST else CFG["max_retry_min"] * 60
        self.retry_s       = self.first_retry_s   # 当前指数间隔
        self.pre_s         = min(2 if TEST else CFG["prepare_ahead_min"] * 60,
                                 self.interval_s - 1)   # 预告窗口
        self.pre_notified  = False                # 本轮是否已预告
        self.retry_count   = 0                    # 本轮已提醒次数
        self.pending       = False                # 存在未确认的提醒
        self.due_origin    = 0.0                  # 本轮提醒最初应触发的时间
        # start_at 供自检用模拟时钟；正常运行从 now + interval 起算
        self.next_fire     = start_at if start_at is not None else time.time() + self.interval_s
        self.last_fire: float | None = None
        self.fires_today = 0
        self.acks_today  = 0
        self.day = time.strftime("%Y-%m-%d")

    def _roll_day(self) -> None:
        d = time.strftime("%Y-%m-%d")
        if d != self.day:
            self.day = d
            self.fires_today = 0
            self.acks_today = 0


def make_states(start_at: float | None = None) -> list[TypeState]:
    return [TypeState(t["key"], t["name"], t["emoji"], t["interval_min"], start_at,
                      t.get("msg", ""))
            for t in CFG["types"]]


# ====================== 提醒时段（cron 匹配） ======================
CRON_BYPASS = TEST  # 自检默认无视时段；场景5 单独验证 cron 匹配


def _cron_field(spec: str, lo: int, hi: int) -> set[int]:
    """解析单个 cron 字段：支持 * 数字 - 区间 , 列表 / 步进。"""
    vals: set[int] = set()
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        if "/" in p:
            base, step_s = p.split("/", 1)
            step = int(step_s)
        else:
            base, step = p, 1
        if base == "*":
            rng: range = range(lo, hi + 1)
        elif "-" in base:
            a, b = base.split("-")
            rng = range(int(a), int(b) + 1)
        else:
            rng = range(int(base), int(base) + 1)
        vals.update(rng[::step])
    return vals


def cron_active(ts_epoch: float | None = None) -> bool:
    """给定时间是否在提醒时段（CFG["cron"]）内。配置非法时视为始终允许。"""
    if CRON_BYPASS:
        return True
    fields = CFG["cron"].split()
    if len(fields) != 5:
        return True
    t = time.localtime(ts_epoch)
    try:
        minute = _cron_field(fields[0], 0, 59)
        hour = _cron_field(fields[1], 0, 23)
        dom = _cron_field(fields[2], 1, 31)
        mon = _cron_field(fields[3], 1, 12)
        dow = _cron_field(fields[4], 0, 7)
    except ValueError:
        return True
    d = t.tm_wday + 1  # Mon=1 ... Sun=7（cron 中 0 和 7 都表示周日）
    return (t.tm_min in minute and t.tm_hour in hour and t.tm_mday in dom
            and t.tm_mon in mon and (d in dow or (d == 7 and 0 in dow)))


def valid_cron(spec: str) -> bool:
    f = spec.split()
    if len(f) != 5:
        return False
    try:
        _cron_field(f[0], 0, 59); _cron_field(f[1], 0, 23); _cron_field(f[2], 1, 31)
        _cron_field(f[3], 1, 12); _cron_field(f[4], 0, 7)
        return True
    except ValueError:
        return False


def validate_config(cfg):
    """校验并规范化配置。返回 (规范配置 | None, 错误信息 | None)。"""
    if not isinstance(cfg, dict):
        return None, "配置必须是 JSON 对象"
    types = cfg.get("types")
    if not isinstance(types, list) or not (1 <= len(types) <= 8):
        return None, "types 需为 1~8 个提醒类型的数组"
    seen: set[str] = set()
    norm_types = []
    for i, t in enumerate(types):
        if not isinstance(t, dict):
            return None, f"types[{i}] 需为对象"
        key = str(t.get("key") or "").strip()
        if not re.fullmatch(r"[\w-]{1,20}", key) or key in seen:
            n = 1
            while f"t{n}" in seen:
                n += 1
            key = f"t{n}"
        name = str(t.get("name") or "").strip()
        if not name or len(name) > 12:
            return None, f"types[{i}] 名称需为 1~12 字"
        emoji = str(t.get("emoji") or "⏰").strip()[:4] or "⏰"
        iv = t.get("interval_min")
        if not isinstance(iv, int) or isinstance(iv, bool) or not (1 <= iv <= 1440):
            return None, f"“{name}” interval_min 需为 1~1440 的整数分钟"
        msg = str(t.get("msg") or "").strip()[:120]  # 可选：自定义提醒文案（如健康警示）
        seen.add(key)
        norm_types.append({"key": key, "name": name, "emoji": emoji, "interval_min": iv, "msg": msg})
    cron = str(cfg.get("cron") or "").strip()
    if not valid_cron(cron):
        return None, f"cron 表达式非法：{cron!r}（应为五段：分 时 日 月 周）"
    out: dict = {"types": norm_types, "cron": cron}
    for f, default in (("prepare_ahead_min", 5), ("idle_threshold_min", 6),
                       ("first_retry_min", 2), ("max_retry_min", 30)):
        v = cfg.get(f, default)
        if not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 120):
            return None, f"{f} 需为 1~120 的整数"
        out[f] = v
    rf = cfg.get("retry_factor", 2)
    if not isinstance(rf, int) or isinstance(rf, bool) or not (2 <= rf <= 6):
        return None, "retry_factor 需为 2~6 的整数"
    out["retry_factor"] = rf
    wc = cfg.get("wecom_webhook") or {}
    if not isinstance(wc, dict):
        return None, "wecom_webhook 需为对象"
    wurl = str(wc.get("url") or "").strip()
    if wurl and not wurl.startswith("http"):
        return None, "wecom_webhook.url 需为 http(s) 地址"
    out["wecom_webhook"] = {
        "enabled": bool(wc.get("enabled", False)),
        "url": wurl,
        "push_fire": bool(wc.get("push_fire", True)),
        "push_prepare": bool(wc.get("push_prepare", False)),
    }
    out["tailscale_dns"] = str(cfg.get("tailscale_dns") or "").strip()
    return out, None


def _read_cfg_file(path: str):
    """读取并校验指定位置的 config.json。返回 (规范配置|None, 错误|None)；文件缺失 → (None, None)。"""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return None, None
    except Exception as e:
        return None, f"{path} 解析失败：{e}"
    norm, err = validate_config(raw)
    if err:
        return None, f"{path} 校验失败：{err}"
    return norm, None


def _write_cfg_file(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def _cfg_mtime() -> float | None:
    try:
        return os.path.getmtime(CONFIG_PATH)
    except OSError:
        return None


CFG: dict = {}
STARTUP_CFG_WARN: str | None = None
_cfg, STARTUP_CFG_WARN = _read_cfg_file(CONFIG_PATH)
_cfg_migrated = False
if _cfg is None and STARTUP_CFG_WARN is None:  # 规范位置没有 → 尝试旧位置（程序旁）迁移
    _cfg, warn2 = _read_cfg_file(LEGACY_CONFIG_PATH)
    _cfg_migrated = _cfg is not None
    if warn2:
        STARTUP_CFG_WARN = warn2
if _cfg is None:
    _cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        _write_cfg_file(_cfg)  # 首次运行生成 config.json，方便 DIY
    except OSError:
        pass
CFG.update(_cfg)
if _cfg_migrated:
    try:
        _write_cfg_file(_cfg)  # 迁移内容落到规范位置：热加载/设置面板以这里为准
        print(f"[{now_str()}] 已从旧位置迁移配置 → {CONFIG_PATH}", flush=True)
    except OSError:
        pass
if _cfg_migrated:
    STARTUP_CFG_WARN = f"已从旧位置迁移配置：{LEGACY_CONFIG_PATH} → {CONFIG_PATH}"

STATES: list[TypeState] = make_states()


def deferred_now() -> bool:
    """是否应静默顺延：手动开会模式，或键鼠空闲超阈值。自检模式只看开关。"""
    if TEST:
        return MEETING
    return MEETING or _get_idle_seconds() >= CFG["idle_threshold_min"] * 60


def tick(ts: TypeState, now: float) -> str:
    """调度推进一步。返回 'none' | 'defer' | 'fire'。"""
    with LOCK:
        active = cron_active(now)
        if now < ts.next_fire:
            # 到点前预告窗口：提前 CFG["prepare_ahead_min"] 分钟提示准备
            if (active and not ts.pending and not ts.pre_notified
                    and (ts.next_fire - now) <= ts.pre_s):
                ts.pre_notified = True
                if deferred_now():
                    return "none"  # 开会/离开中不预告，也不补发
                mins = max(1, round((ts.next_fire - now) / 60))
                if ts.msg:
                    prepare_body = f"{ts.msg}（{mins} 分钟后正式提醒）"
                else:
                    prepare_body = "先准备一下：接杯水、站起来活动活动"
                notify(f"{ts.emoji} 还有 {mins} 分钟该{ts.name}", prepare_body)
                notify_wecom(f"{ts.emoji} 预告：还有 {mins} 分钟该{ts.name}，{prepare_body}（久坐提醒器）", "prepare")
                log(f"{ts.emoji} 预告 {ts.name}（提前 {mins} 分钟）")
                return "pre"
            return "none"
        if not active:
            return "quiet"  # 不在提醒时段（周末/夜间）：静默等待窗口开启
        ts._roll_day()
        if not ts.pending:
            ts.pending = True
            ts.retry_count = 0
            ts.due_origin = ts.next_fire
        if deferred_now():
            ts.next_fire = now + ts.retry_s
            ts.retry_s = min(ts.retry_s * CFG["retry_factor"], ts.max_retry_s)
            return "defer"
        ts.retry_count += 1
        overdue = int((now - ts.due_origin) // 60)
        if overdue >= int(ts.interval_s // 60):  # 跨越了关闭时段（如周末）：视为新一轮提醒
            extra = ""
        else:
            extra = f"，已为你顺延 {overdue} 分钟" if overdue >= 1 else ""
        base = ts.msg or "离开屏幕 2 分钟，身体会感谢你"
        notify(f"{ts.emoji} 该{ts.name}啦", f"{base}{extra}")
        board = ""
        ts_dns = str(CFG.get("tailscale_dns") or "").strip()
        if ts_dns:
            board = f"\n手机确认/看板：https://{socket.gethostname().lower()}.{ts_dns}{BASE_PATH}/"
        notify_wecom(f"{ts.emoji} 久坐提醒：该{ts.name}啦——{base}{extra}{board}", "fire")
        ts.last_fire = now
        ts.fires_today += 1
        ts.next_fire = now + ts.retry_s
        ts.retry_s = min(ts.retry_s * CFG["retry_factor"], ts.max_retry_s)
        log(f"{ts.emoji} 提醒 {ts.name}（第 {ts.retry_count} 次）")
        return "fire"


def ack_type(ts: TypeState) -> None:
    with LOCK:
        ts._roll_day()
        was = ts.pending
        ts.pending = False
        ts.retry_count = 0
        ts.retry_s = ts.first_retry_s
        ts.pre_notified = False
        ts.next_fire = time.time() + ts.interval_s
        if was:
            ts.acks_today += 1
            log(f"✓ 完成 {ts.name}")


def ack(key: str = "all") -> None:
    for ts in STATES:
        if key == "all" or ts.key == key:
            ack_type(ts)


def apply_config(cfg: dict) -> str | None:
    """应用新配置：重建类型状态（保留未确认提醒与今日统计），周期变更按新周期重新计时。"""
    with LOCK:
        old_by_key = {ts.key: ts for ts in STATES}
        now = time.time()
        new_states = []
        for t in cfg["types"]:
            ts = TypeState(t["key"], t["name"], t["emoji"], t["interval_min"],
                           msg=t.get("msg", ""))
            old = old_by_key.get(ts.key)
            if old:
                ts.pending = old.pending
                ts.retry_count = old.retry_count
                ts.retry_s = old.retry_s
                ts.fires_today = old.fires_today
                ts.acks_today = old.acks_today
                ts.day = old.day
                if old.interval_s == ts.interval_s:
                    ts.next_fire = old.next_fire
                    ts.pre_notified = old.pre_notified
                    ts.due_origin = old.due_origin
                else:  # 周期变了：按新周期重新计时
                    ts.next_fire = now + ts.interval_s
            new_states.append(ts)
        STATES[:] = new_states
        CFG.clear()
        CFG.update(cfg)
        log("⚙️ 配置更新：" + "、".join(f"{t['emoji']}{t['name']}每{t['interval_min']}分钟"
                                         for t in cfg["types"]) + f"；cron={cfg['cron']}")
    if TEST:  # 自检不落盘，避免污染真实配置
        return None
    try:
        _write_cfg_file(cfg)
    except OSError as e:
        return f"配置已生效，但写入 config.json 失败：{e}"
    return None


def set_meeting(on: bool) -> None:
    global MEETING
    with LOCK:
        MEETING = on
    log("开会模式 " + ("开启（静默顺延）" if on else "关闭"))
    print(f"[{now_str()}] 开会模式：{'开' if on else '关'}", flush=True)


def snapshot() -> dict:
    with LOCK:
        now = time.time()
        idle = 0.0 if TEST else _get_idle_seconds()
        deferred = deferred_now()
        types = [{
            "key": ts.key, "name": ts.name, "emoji": ts.emoji,
            "interval_s": ts.interval_s,
            "next_fire": ts.next_fire,
            "remaining_s": max(0.0, ts.next_fire - now),
            "pending": ts.pending,
            "deferred": ts.pending and deferred,
            "retry_s": ts.retry_s, "retry_count": ts.retry_count,
            "pre_s": ts.pre_s, "pre_notified": ts.pre_notified,
            "fires_today": ts.fires_today, "acks_today": ts.acks_today,
        } for ts in STATES]
        return {
            "now": now, "meeting": MEETING,
            "active": cron_active(now), "cron": CFG["cron"],
            "idle_s": round(idle, 1),
            "idle_threshold_s": 0 if TEST else CFG["idle_threshold_min"] * 60,
            "types": types,
            "history": list(HISTORY),
        }


def scheduler_loop() -> None:
    was_quiet: dict[str, bool] = {}
    last_mtime = _cfg_mtime()
    ticks = 0
    while True:
        time.sleep(1)
        now = time.time()
        ticks += 1
        # 托盘悬停文本每 10 秒同步一次 szTip：Windows 的 tooltip 是“进入时快照”，
        # 悬停期间不会滚动更新，移开再放上去才能看到新数字
        if ticks % 10 == 0:
            refresh_tooltip()
        if ticks % 5 == 0:  # config.json 手工修改热加载（每 5 秒探测一次）
            m = _cfg_mtime()
            if m is not None and m != last_mtime:
                last_mtime = m
                cfg, err = _read_cfg_file(CONFIG_PATH)
                if err:
                    print(f"[{now_str()}] ⚠ {err}", flush=True)
                elif cfg is not None:
                    e2 = apply_config(cfg)
                    last_mtime = _cfg_mtime() or m  # 以回写后的 mtime 为准，避免自己写文件触发循环
                    print(f"[{now_str()}] config.json 变更已应用" + (f"（{e2}）" if e2 else ""), flush=True)
        for ts in list(STATES):
            act = tick(ts, now)
            q = act == "quiet"
            if q != was_quiet.get(ts.key, False):  # 仅状态翻转时打印，避免刷屏
                print(f"[{now_str()}] [{ts.name}] " + ("不在提醒时段（cron），静默挂起"
                      if q else "进入提醒时段，恢复调度"), flush=True)
            was_quiet[ts.key] = q
            if act == "pre":
                print(f"[{now_str()}] [{ts.name}] 预告：距提醒还有 {ts.pre_s // 60} 分钟", flush=True)
            elif act == "defer":
                print(f"[{now_str()}] [{ts.name}] 到点但你在开会/离开，静默顺延，"
                      f"{ts.retry_s // 60} 分钟后再看", flush=True)
            elif act == "fire":
                print(f"[{now_str()}] [{ts.name}] 已提醒（第{ts.retry_count}次），"
                      f"未确认则 {ts.retry_s // 60} 分钟后重提", flush=True)


# ====================== 通知 ======================
ICON_PATH = os.path.join(tempfile.gettempdir(), "standup_reminder_icon.png")


def ensure_icon_file() -> None:
    """生成托盘/通知用的水滴图标 PNG（winotify 通知图标需要文件路径）。"""
    try:
        _make_icon_image().save(ICON_PATH)
    except Exception:
        pass


def toast(title: str, msg: str) -> None:
    from winotify import Notification, audio
    icon = ICON_PATH if os.path.exists(ICON_PATH) else ""
    n = Notification(app_id=APP_NAME, title=title, msg=msg, duration="short", icon=icon)
    n.set_audio(audio.Default, loop=False)
    n.show()


def notify(title: str, msg: str) -> None:
    print(f"[{now_str()}] 提醒 → {title} | {msg}", flush=True)
    if TEST:
        return
    try:
        toast(title, msg)
    except Exception as exc:  # 通知失败不应中断调度
        print(f"[{now_str()}] 系统通知发送失败：{exc}", flush=True)


def notify_wecom(text: str, event: str) -> None:
    """推送到企微群机器人 webhook。event: 'fire' | 'prepare'；异步发送，失败只记日志。"""
    wc = CFG.get("wecom_webhook") or {}
    if TEST or not wc.get("enabled") or not wc.get("url"):
        return
    if event == "fire" and not wc.get("push_fire", True):
        return
    if event == "prepare" and not wc.get("push_prepare"):
        return

    def _post() -> None:
        try:
            req = urllib.request.Request(
                wc["url"],
                data=json.dumps({"msgtype": "text", "text": {"content": text[:2000]}}).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=6) as r:
                body = json.loads(r.read().decode("utf-8"))
            if body.get("errcode") != 0:
                print(f"[{now_str()}] 企微webhook返回异常：{body}", flush=True)
            else:
                print(f"[{now_str()}] 企微推送成功：{text[:30]}", flush=True)
        except Exception as exc:
            print(f"[{now_str()}] 企微webhook发送失败：{exc}", flush=True)

    threading.Thread(target=_post, daemon=True).start()


# ====================== Web 控制台 ======================
PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>久坐提醒控制台</title>
<meta name="theme-color" content="#0b101b">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cpath d='M32 3 C22 16 12 25 12 38 A20 20 0 0 0 52 38 C52 25 42 16 32 3 Z' fill='%233d8bff'/%3E%3Ccircle cx='25' cy='44' r='5' fill='%23ffffff' opacity='.5'/%3E%3C/svg%3E">
<style>
:root{--bg:#0b101b;--card:rgba(255,255,255,.045);--line:rgba(255,255,255,.08);--fg:#eaf1fb;--mut:#8b96ac;--acc:#3d8bff;--cyan:#41d7ff;--ok:#3ecf8e;--warn:#ffb454;--bad:#ff6b6b;--pre:#b48bff}
*{box-sizing:border-box}
body{margin:0;color:var(--fg);font:15px/1.55 system-ui,"Segoe UI","Microsoft YaHei";min-height:100vh;
 background:radial-gradient(1100px 560px at 18% -8%,#182a4e 0%,transparent 58%),
            radial-gradient(900px 480px at 108% 6%,#0e3140 0%,transparent 55%),var(--bg)}
.wrap{max-width:780px;margin:0 auto;padding:26px 18px 48px}
.brand{display:flex;align-items:center;gap:14px}
.gh{margin-left:auto;color:var(--mut);transition:.15s;display:grid;place-items:center;padding:6px;border-radius:10px}
.gh:hover{color:var(--fg);background:rgba(255,255,255,.06);transform:scale(1.08)}
.gh svg{width:22px;height:22px}
.logo{width:46px;height:46px;border-radius:14px;display:grid;place-items:center;flex:none;
 background:linear-gradient(135deg,#41d7ff,#1e6fff);box-shadow:0 6px 20px rgba(45,140,255,.35)}
.logo svg{width:24px;height:24px}
h1{font-size:21px;margin:0;letter-spacing:.5px}
.hint{color:var(--mut);font-size:12.5px;margin:8px 0 0 60px}
.sub{color:var(--mut);font-size:13px;margin:14px 0 16px}
.chips{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:20px}
button{border:0;border-radius:999px;padding:9px 16px;font-size:13px;cursor:pointer;color:#eaf1fb;
 background:linear-gradient(180deg,#2b3856,#232e48);transition:.15s;font-family:inherit}
button:hover{transform:translateY(-1px);filter:brightness(1.15)}
button.ok{background:linear-gradient(180deg,#1f7a4e,#155a39)}
button.warnb{background:linear-gradient(180deg,#8a5a1c,#6d4514)}
button.mini{padding:6px 12px;font-size:12px}
.badge{padding:4px 12px;border-radius:999px;font-size:12px;border:1px solid var(--line)}
.b-run{background:rgba(62,207,142,.12);color:var(--ok);border-color:rgba(62,207,142,.35)}
.b-wait{background:rgba(255,180,84,.12);color:var(--warn);border-color:rgba(255,180,84,.35)}
.b-def{background:rgba(255,107,107,.12);color:var(--bad);border-color:rgba(255,107,107,.35)}
.b-pre{background:rgba(180,139,255,.13);color:var(--pre);border-color:rgba(180,139,255,.35)}
.cards{display:grid;gap:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:18px 20px;
 backdrop-filter:blur(8px);transition:.2s}
.card:hover{border-color:rgba(120,180,255,.35)}
.top{display:flex;justify-content:space-between;align-items:center;gap:10px}
.tname{font-size:16.5px;font-weight:650;display:flex;align-items:center;gap:9px}
.tico{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;font-size:18px;
 background:rgba(61,139,255,.14);border:1px solid rgba(61,139,255,.3)}
.every{color:var(--mut);font-size:12px;font-weight:400;margin-left:2px}
.cd{font-size:54px;font-weight:800;font-variant-numeric:tabular-nums;margin:8px 0 2px;letter-spacing:1px;
 background:linear-gradient(92deg,#f2f8ff,#a9cdff);-webkit-background-clip:text;background-clip:text;color:transparent}
.cd.pre{background:linear-gradient(92deg,#ffe3b0,#ffb454);-webkit-background-clip:text;background-clip:text}
.cd.hot{background:linear-gradient(92deg,#ffd2d2,#ff6b6b);-webkit-background-clip:text;background-clip:text;animation:pulse 1s infinite}
@keyframes pulse{50%{opacity:.55}}
.next{color:var(--mut);font-size:12px;margin-bottom:10px}
.pbar{height:7px;background:rgba(255,255,255,.06);border-radius:4px;overflow:hidden;margin:6px 0 12px}
.pbar i{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,#3d8bff,#41d7ff);
 box-shadow:0 0 10px rgba(65,215,255,.35);transition:width .4s}
.pbar.hot i{background:linear-gradient(90deg,#ff9d5c,#ff6b6b);box-shadow:0 0 10px rgba(255,107,107,.4)}
.meta{color:var(--mut);font-size:12.5px;margin-bottom:14px}
h2{font-size:14.5px;margin:28px 0 10px;color:#c7d3e8}
ul.hist{list-style:none;margin:0;padding:0;font-size:13px}
ul.hist li{padding:6px 0 6px 18px;color:var(--mut);position:relative;border-bottom:1px dashed rgba(255,255,255,.06)}
ul.hist li::before{content:"";position:absolute;left:2px;top:13px;width:7px;height:7px;border-radius:50%;background:#3d8bff;opacity:.7}
ul.hist li b{color:#dbe6f5;font-weight:550;font-family:ui-monospace,Consolas,monospace;font-size:12px;margin-right:6px}
.foot{color:var(--mut);font-size:12px;text-align:center;margin-top:26px}
.foot a{color:var(--acc);text-decoration:none}
.foot a:hover{text-decoration:underline}
.histmore{text-align:center;margin-top:8px}
dialog{background:#141b2b;color:var(--fg);border:1px solid var(--line);border-radius:16px;padding:20px;width:min(560px,92vw)}
dialog::backdrop{background:rgba(4,8,16,.6)}
dialog h3{margin:0 0 14px;font-size:16px}
.trow{display:grid;grid-template-columns:56px 1fr 110px 44px;gap:8px;margin-bottom:8px;align-items:center}
.trow button{padding:6px 0;border-radius:8px}
.trowwrap{margin-bottom:12px}
.msgrow{width:100%;margin-top:6px}
input{background:#0d1420;border:1px solid var(--line);border-radius:8px;color:var(--fg);padding:7px 9px;font-size:13px;font-family:inherit;width:100%}
input:focus{outline:none;border-color:var(--acc)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:14px 0}
.grid2 label{font-size:12px;color:var(--mut);display:flex;flex-direction:column;gap:4px}
.err{color:var(--bad);font-size:12.5px;min-height:18px;margin:6px 0}
.ck{display:flex;gap:6px;align-items:center;font-size:12.5px;color:var(--mut);cursor:pointer}
.ck input{width:auto}
.row{display:flex;gap:10px;justify-content:flex-end}
.smallmut{color:var(--mut);font-size:11.5px;margin-top:10px}
</style></head><body><div class="wrap">
<div class="brand">
  <div class="logo"><svg viewBox="0 0 64 64"><path d="M32 6 C23 18 14 26 14 38 a18 18 0 0 0 36 0 C50 26 41 18 32 6 Z" fill="#fff"/><circle cx="26" cy="43" r="4.5" fill="#1e6fff" opacity=".45"/></svg></div>
  <h1>久坐提醒控制台</h1>
  <a class="gh" href="__GITHUB_URL__" target="_blank" rel="noopener" title="GitHub 开源仓库">
    <svg viewBox="0 0 16 16" fill="currentColor"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>
  </a>
</div>
<p class="hint">🔔 到点前 5 分钟先预告（接水/起身准备）· 开会/离开静默顺延并指数重提 · 一切在 ⚙️ 设置 里 DIY，与 config.json 等效</p>
<div class="sub" id="sub">连接中…</div>
<div class="chips">
  <button id="meet" onclick="toggleMeet()">开会模式</button>
  <button class="ok" onclick="ack('all')">全部完成 ✓</button>
  <button onclick="openCfg()">⚙️ 设置</button>
  <span class="badge" id="sched">…</span>
  <span class="badge" id="idle"></span>
</div>
<div class="cards" id="cards"></div>
<h2>最近事件</h2><ul class="hist" id="hist"></ul><div class="histmore" id="histMore"></div>
<p class="foot">💧 StandupReminder · 开源免费 · <a href="__GITHUB_URL__" target="_blank" rel="noopener">GitHub 仓库</a> · 觉得好用点个 ⭐</p>
<dialog id="cfgDlg">
  <h3>⚙️ 提醒设置（保存立即生效）</h3>
  <div id="typeRows"></div>
  <button class="mini" onclick="addTypeRow()">＋ 添加提醒类型</button>
  <div class="grid2">
    <label>提醒时段 cron（分 时 日 月 周，0/7=周日）<input id="c_cron" placeholder="* * * * 1-5"></label>
    <label>提前预告（分钟）<input id="c_pre" type="number" min="1" max="120"></label>
    <label>空闲判定（分钟）<input id="c_idle" type="number" min="1" max="120"></label>
    <label>首次重提（分钟）<input id="c_fr" type="number" min="1" max="120"></label>
    <label>指数底数（2~6）<input id="c_rf" type="number" min="2" max="6"></label>
    <label>重提上限（分钟）<input id="c_mr" type="number" min="1" max="120"></label>
  </div>
  <p class="err" id="cfgErr"></p>
  <div class="grid2">
    <label style="grid-column:1/-1">企微群机器人 webhook（群设置→群机器人→添加→复制地址；留空不推送）<input id="c_wurl" placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..."></label>
  </div>
  <div class="chips" style="margin:2px 0 10px">
    <label class="ck"><input type="checkbox" id="c_wen"> 启用企微推送</label>
    <label class="ck"><input type="checkbox" id="c_wfire"> 推正式提醒</label>
    <label class="ck"><input type="checkbox" id="c_wpre"> 推预告</label>
  </div>
  <div class="row"><button onclick="cfgDlg.close()">取消</button><button class="ok" onclick="saveCfg()">保存并生效</button></div>
  <p class="smallmut">周期改动后按新周期重新计时（未确认的提醒保留）；本面板与 config.json 等效，文件改动 5 秒内热加载</p>
</dialog>
<script>
let snap=null,skew=0,histLimit=10;
const $=id=>document.getElementById(id);
function fmt(s){s=Math.max(0,Math.floor(s));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')}
async function refresh(){try{const r=await fetch('api/state');snap=await r.json();skew=snap.now-Date.now()/1000;render()}catch(e){$('sub').textContent='无法连接后端（程序未运行？）'}}
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function render(){if(!snap)return;
 const now=Date.now()/1000+skew;
 $('sub').textContent='后端运行中 · 服务器时间 '+new Date(snap.now*1000).toLocaleTimeString();
 const m=$('meet');m.textContent=snap.meeting?'开会模式：开（点击关闭）':'开会模式：关';m.className=snap.meeting?'warnb':'';
 const s=$('sched');
 s.textContent=(snap.active?'✔ 时段内 ':'✖ 时段外 ')+snap.cron+(snap.active?'':' · 静默挂起');
 s.className='badge '+(snap.active?'b-run':'b-def');
 const away=snap.idle_s>=snap.idle_threshold_s;
 $('idle').textContent=away?('键鼠空闲 '+fmt(snap.idle_s)+' · 自动顺延中'):'检测到你在电脑前';
 $('idle').className='badge '+(away?'b-def':'b-run');
 $('cards').innerHTML=snap.types.map(t=>{
   const rem=t.next_fire-now,total=t.interval_s;
   const pct=total>0?Math.min(100,Math.max(0,(1-rem/total)*100)):0;
   const pre=!t.pending&&rem<=t.pre_s&&rem>0;
   const hot=t.pending?false:rem<=60;
   const stTxt=t.pending?(t.deferred?'开会/离开 · 静默顺延中':'待确认 · 第'+t.retry_count+'次提醒'):(pre?'准备期 · 快到点了':'运行中');
   const cls=(t.pending&&t.deferred)?'b-def':(t.pending?'b-wait':(pre?'b-pre':'b-run'));
   const cdCls=hot?'hot':(pre?'pre':'');
   const meta='今日提醒 '+t.fires_today+' 次 · 完成 '+t.acks_today+' 次 · 下次 '+
     new Date(t.next_fire*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})+
     (t.pending?' · 重提间隔 '+Math.round(t.retry_s/60)+' 分钟':' · 预告窗口 '+Math.round(t.pre_s/60)+' 分钟');
   return '<div class="card"><div class="top"><span class="tname"><span class="tico">'+esc(t.emoji)+'</span>'+esc(t.name)+
     '<span class="every">每 '+Math.round(total/60)+' 分钟</span></span><span class="badge '+cls+'">'+stTxt+'</span></div>'+
     '<div class="cd '+cdCls+'">'+fmt(rem)+'</div>'+
     '<div class="next">'+(t.pending?'等待你确认，确认后重新计时':'距下次提醒')+'</div>'+
     '<div class="pbar '+cdCls+'"><i style="width:'+pct+'%"></i></div>'+
     '<div class="meta">'+meta+'</div>'+
     '<button class="ok" onclick="ack(\\''+t.key+'\\')">我做到了 ✓</button></div>';
 }).join('');
 $('hist').innerHTML=snap.history.length?snap.history.slice(-histLimit).reverse().map(h=>'<li><b>'+h.t+'</b>'+esc(h.text)+'</li>').join(''):'<li>暂无事件</li>';
 const total=snap.history.length;
 $('histMore').innerHTML= total>histLimit ? '<button class="mini" onclick="histLimit+=15;render()">⬇ 显示更早（共 '+total+' 条）</button>' : (histLimit>10 ? '<button class="mini" onclick="histLimit=10;render()">⬆ 收起</button>' : '');
}
setInterval(()=>{if(snap)render()},500);
setInterval(refresh,2000);refresh();
async function ack(k){await fetch('api/ack',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:k})});refresh()}
async function toggleMeet(){await fetch('api/meeting',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({on:!(snap&&snap.meeting)})});refresh()}
const gv=(i,f)=>{const el=document.querySelector('input[data-i="'+i+'"][data-f="'+f+'"]');return el?el.value:''};
let CFGUI=null;
async function openCfg(){try{const r=await fetch('api/config');CFGUI=await r.json();$('cfgErr').textContent='';renderCfg();cfgDlg.showModal()}catch(e){$('cfgErr').textContent='读取配置失败'}}
function renderCfg(){$('c_cron').value=CFGUI.cron;$('c_pre').value=CFGUI.prepare_ahead_min;$('c_idle').value=CFGUI.idle_threshold_min;$('c_fr').value=CFGUI.first_retry_min;$('c_rf').value=CFGUI.retry_factor;$('c_mr').value=CFGUI.max_retry_min;
 const w=CFGUI.wecom_webhook||{};$('c_wurl').value=w.url||'';$('c_wen').checked=!!w.enabled;$('c_wfire').checked=w.push_fire!==false;$('c_wpre').checked=!!w.push_prepare;
 $('typeRows').innerHTML=CFGUI.types.map((t,i)=>'<div class="trowwrap"><div class="trow"><input data-i="'+i+'" data-f="emoji" value="'+esc(t.emoji)+'" maxlength="4" title="emoji"><input data-i="'+i+'" data-f="name" value="'+esc(t.name)+'" maxlength="12" placeholder="名称"><input data-i="'+i+'" data-f="interval_min" type="number" min="1" max="1440" value="'+t.interval_min+'" title="间隔分钟"><button class="mini" onclick="delRow('+i+')">✕</button></div><input class="msgrow" data-i="'+i+'" data-f="msg" value="'+esc(t.msg||'')+'" maxlength="120" placeholder="可选：自定义提醒文案；留空 = 内置默认（起身走动为健康警示）"></div>').join('')}
function addTypeRow(){CFGUI.types.push({key:'',name:'新提醒',emoji:'⏰',interval_min:30});renderCfg()}
function delRow(i){CFGUI.types.splice(i,1);renderCfg()}
async function saveCfg(){
 const types=CFGUI.types.map((t,i)=>({key:t.key||'',emoji:gv(i,'emoji')||'⏰',name:gv(i,'name'),interval_min:+gv(i,'interval_min')||0,msg:gv(i,'msg')}));
 const body={types,cron:$('c_cron').value.trim(),prepare_ahead_min:+$('c_pre').value||0,idle_threshold_min:+$('c_idle').value||0,first_retry_min:+$('c_fr').value||0,retry_factor:+$('c_rf').value||0,max_retry_min:+$('c_mr').value||0,
  wecom_webhook:{enabled:$('c_wen').checked,url:$('c_wurl').value.trim(),push_fire:$('c_wfire').checked,push_prepare:$('c_wpre').checked}};
 try{const r=await fetch('api/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const j=await r.json();
  if(j.ok){cfgDlg.close();refresh()}else{$('cfgErr').textContent=j.error||'保存失败'}}catch(e){$('cfgErr').textContent='保存失败'}
}
</script></div></body></html>"""
PAGE = PAGE.replace("__GITHUB_URL__", GITHUB_URL)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:  # 访问日志不刷屏
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _strip(self, p: str) -> str:
        """去掉 Tailscale Serve 挂载前缀，根路径与 /remind 子路径均可访问。"""
        if p.startswith(BASE_PATH + "/"):
            p = p[len(BASE_PATH):]
        return p or "/"

    def _route(self) -> str:
        p = self.path.split("?", 1)[0]
        if p == BASE_PATH:  # 无尾斜杠 → 重定向，保证页面内相对路径正确
            self.send_response(301)
            self.send_header("Location", BASE_PATH + "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return ""
        return self._strip(p)

    def do_GET(self) -> None:
        p = self._route()
        if not p:
            return
        if p in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif p == "/api/state":
            self._send(200, json.dumps(snapshot(), ensure_ascii=False).encode("utf-8"))
        elif p == "/api/config":
            self._send(200, json.dumps(CFG, ensure_ascii=False).encode("utf-8"))
        else:
            self._send(404, b'{"error":"not found"}')

    def do_POST(self) -> None:
        p = self._strip(self.path.split("?", 1)[0])
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            data = {}
        if p == "/api/ack":
            ack(str(data.get("type", "all")))
            self._send(200, b'{"ok":true}')
        elif p == "/api/meeting":
            set_meeting(bool(data.get("on")))
            self._send(200, b'{"ok":true}')
        elif p == "/api/config":
            norm, err = validate_config(data)
            if err:
                self._send(400, json.dumps({"ok": False, "error": err},
                                           ensure_ascii=False).encode("utf-8"))
                return
            e2 = apply_config(norm)
            if e2:
                self._send(500, json.dumps({"ok": False, "error": e2},
                                           ensure_ascii=False).encode("utf-8"))
            else:
                self._send(200, b'{"ok":true}')
        else:
            self._send(404, b'{"error":"not found"}')


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # Windows 上 SO_REUSEADDR 会允许双绑，回环流量被抢；宁可启动报错

    def handle_error(self, request, client_address) -> None:  # 手机休眠断连等噪音
        pass


def local_ips() -> list[str]:
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))  # 不发包，只取路由源地址
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def print_urls() -> None:
    print(f"[{now_str()}] 控制台已启动：", flush=True)
    print(f"    本机:  http://localhost:{WEB_PORT}", flush=True)
    ts_dns = str(CFG.get("tailscale_dns") or "").strip()
    if ts_dns:
        host = socket.gethostname().lower()
        print(f"    Tailscale: https://{host}.{ts_dns}{BASE_PATH}/", flush=True)
    for ip in local_ips():
        tag = "   ← 局域网/Tailscale 直连" if ip.startswith("100.") else ""
        print(f"    远程:  http://{ip}:{WEB_PORT}{tag}", flush=True)
    print(f"    ts.net 地址需在 config.json 填 tailscale_dns 并运行一次 配置Tailscale访问.bat；"
          f"首次被访问如弹 Windows 防火墙，选“允许”。", flush=True)


def run_web() -> None:
    Server((WEB_HOST, WEB_PORT), Handler).serve_forever()


# ====================== 托盘 ======================
ICON: "pystray.Icon | None" = None  # type: ignore[assignment]


def tooltip_text() -> str:
    """托盘悬停文本：前三个任务与倒计时（Windows tooltip 上限 128 字符）。"""
    with LOCK:
        now = time.time()
        lines = []
        for ts in STATES[:3]:
            rem = max(0, int(ts.next_fire - now))
            mark = " ·待确认" if ts.pending else ""
            lines.append(f"{ts.emoji}{ts.name} {rem // 60:02d}:{rem % 60:02d}{mark}")
        hidden = len(STATES) - 3
        if hidden > 0:
            lines.append(f"(+{hidden} 项)")
        return f"{APP_NAME}\n" + "\n".join(lines)


def refresh_tooltip() -> None:
    if ICON is None:
        return
    text = tooltip_text()
    if text != ICON.title:
        ICON.title = text
        try:
            ICON._update_title()  # NIM_MODIFY 立即刷新悬停提示
        except Exception:
            pass


def _make_icon_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.polygon([(32, 2), (12, 34), (52, 34)], fill=(30, 144, 255, 255))
    d.ellipse((12, 22, 52, 62), fill=(30, 144, 255, 255))
    d.ellipse((24, 36, 34, 46), fill=(255, 255, 255, 170))
    return img


def on_done(icon, item) -> None:
    ack("all")
    try:
        toast("已完成 ✓", "干得漂亮，各类提醒按各自周期重新计时")
    except Exception:
        pass


def find_desktop_browser() -> str | None:
    """找 Edge/Chrome 的可执行文件（Edge 是 Windows 自带，几乎必有）。"""
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def focus_existing_console() -> bool:
    """已有控制台窗口则聚焦（最小化则还原），返回是否找到。"""
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.strip() == CONSOLE_WINDOW_TITLE:
                found.append(hwnd)
        return True

    user32.EnumWindows(_cb, 0)
    if not found:
        return False
    hwnd = found[0]
    if user32.IsIconic(hwnd):  # 最小化则还原
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def open_app_window() -> bool:
    """用 Edge/Chrome --app 模式打开独立应用窗口；全局只允许一个，已有则聚焦。"""
    if focus_existing_console():
        return True
    global _last_open_ts
    if time.time() - _last_open_ts < 3:  # 托盘单击+双击会连发两次，3 秒内只开一次
        return True
    url = f"http://localhost:{WEB_PORT}{BASE_PATH}/"
    exe = find_desktop_browser()
    if exe:
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=840,1000"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _last_open_ts = time.time()
            return True
        except OSError:
            pass
    webbrowser.open(url)
    _last_open_ts = time.time()
    return False


def on_open_console(icon, item) -> None:
    open_app_window()


def on_test_now(icon, item) -> None:
    notify("手动测试", "能看到这条通知，说明提醒通道正常 ✓")


def on_toggle_meeting(icon, item) -> None:
    set_meeting(not MEETING)
    icon.update_menu()


def on_quit(icon, item) -> None:
    icon.stop()


def run_tray() -> None:
    global ICON
    import pystray
    menu = pystray.Menu(
        pystray.MenuItem("打开控制台", on_open_console, default=True),  # 双击托盘 = 打开浏览器
        pystray.MenuItem("我做到了 ✓（全部）", on_done),
        pystray.MenuItem("立即提醒（测试通知）", on_test_now),
        pystray.MenuItem("开会模式（静默顺延）", on_toggle_meeting, checked=lambda item: MEETING),
        pystray.MenuItem("退出", on_quit),
    )
    icon = pystray.Icon("standup_reminder", _make_icon_image(),
                        tooltip_text(), menu)
    ICON = icon
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=run_web, daemon=True).start()
    icon.run()


def ensure_single_instance() -> None:
    ctypes.windll.kernel32.CreateMutexW(None, False, "StandupReminderSingleInstance")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        print("提醒器已在运行，退出本次启动。", flush=True)
        sys.exit(0)


# ====================== 自检 ======================
def run_test() -> None:
    global STATES, MEETING, CRON_BYPASS
    print("== 自检模式（不启动托盘；最后起临时 Web 服务验证 API）==")
    print("场景1：到点 → 弹提醒 → 未确认 → 指数重提（模拟周期 3s，重试 2→4→8s）")
    STATES = make_states(start_at=3.0)
    events, fires, t = [], 0, 0.0
    while fires < 2:
        t += 0.5
        act = tick(STATES[0], t)
        if act != "none":
            events.append(f"  t={t:>5.1f}s  {act}")
            fires += act == "fire"
    print("\n".join(events))

    print("场景2：开会模式 → 静默指数顺延 → 关闭后立刻补提")
    stand = make_states(start_at=3.0)[1]
    MEETING = True
    t2, defers = 0.0, 0
    while t2 < 40:
        t2 += 0.5
        act = tick(stand, t2)
        if act == "fire":
            raise AssertionError("开会模式下不应弹出提醒")
        defers += act == "defer"
    MEETING = False
    fired_at = None
    while t2 < 120:
        t2 += 0.5
        act = tick(stand, t2)
        if act == "fire":
            fired_at = t2
            break
        if act == "defer":
            raise AssertionError("关闭开会模式后不应再顺延")
    if fired_at is None:
        raise AssertionError("关闭开会模式后未补提提醒")
    print(f"  开会 40s 内静默顺延 {defers} 次（间隔 2→4→8→8…s）；关闭后 t={fired_at:.1f}s 补提一次")

    print("场景3：Web 控制台 API（127.0.0.1 临时端口）")
    STATES = make_states(start_at=time.time() + 1)
    for ts in STATES:
        tick(ts, time.time() + 2)  # 全部触发 → pending
    srv = Server(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import urllib.request
    import urllib.error
    base = f"http://127.0.0.1:{port}"
    assert "控制台" in urllib.request.urlopen(base + "/").read().decode("utf-8")
    st = json.loads(urllib.request.urlopen(base + "/api/state").read().decode("utf-8"))
    assert len(st["types"]) == len(CFG["types"]) and all(x["pending"] for x in st["types"])
    req = urllib.request.Request(base + "/api/ack", data=b'{"type":"all"}',
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req)
    st2 = json.loads(urllib.request.urlopen(base + "/api/state").read().decode("utf-8"))
    assert not any(x["pending"] for x in st2["types"])
    req2 = urllib.request.Request(base + "/api/meeting", data=b'{"on":true}',
                                  headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req2)
    assert json.loads(urllib.request.urlopen(base + "/api/state").read().decode("utf-8"))["meeting"] is True
    set_meeting(False)
    assert "控制台" in urllib.request.urlopen(base + BASE_PATH).read().decode("utf-8")  # /remind → 301 → 页面
    stp = json.loads(urllib.request.urlopen(base + BASE_PATH + "/api/state").read().decode("utf-8"))
    assert len(stp["types"]) == len(CFG["types"])
    srv.shutdown()
    print(f"  GET / ✓  GET /api/state ✓  POST /api/ack ✓  POST /api/meeting ✓  子路径{BASE_PATH}挂载 ✓（端口 {port}）")

    print("场景4：提前预告（预告窗口 2s）")
    S4 = make_states(start_at=9.0)[0]
    acts = [tick(S4, 7.0), tick(S4, 7.5), tick(S4, 8.0)]
    assert acts == ["pre", "none", "none"], acts  # 只预告一次
    MEETING = True
    S5 = make_states(start_at=9.0)[1]
    assert tick(S5, 7.0) == "none"  # 开会中不预告
    assert S5.pre_notified          # 静默标记，回也不补发
    MEETING = False
    assert tick(S5, 7.5) == "none"
    assert tick(S5, 9.0) == "fire"
    print("  正常预告 1 次 ✓ 开会中静默跳过 ✓ 到点正常提醒 ✓")

    print("场景5：cron 时段（* 9-18 * * 1-5 = 工作日 9:00-18:59）")
    old_cron, CFG["cron"] = CFG["cron"], "* 9-18 * * 1-5"
    CRON_BYPASS = False
    mon = time.mktime((2026, 1, 5, 12, 30, 0, 0, 0, -1))    # 周一午间
    mon_early = time.mktime((2026, 1, 5, 8, 59, 0, 0, 0, -1))
    mon_nine = time.mktime((2026, 1, 5, 9, 0, 0, 0, 0, -1))
    sat = time.mktime((2026, 1, 3, 12, 30, 0, 0, 0, -1))    # 周六
    sun = time.mktime((2026, 1, 4, 12, 30, 0, 0, 0, -1))    # 周日
    assert cron_active(mon) and cron_active(mon_nine)
    assert not cron_active(mon_early) and not cron_active(sat) and not cron_active(sun)
    S6 = make_states(start_at=float(sat))[0]
    assert tick(S6, float(sat) + 2) == "quiet"   # 周六到点：静默挂起
    assert not S6.pending
    assert tick(S6, float(mon) + 2) == "fire"    # 周一时段内：立即补提
    assert S6.pending
    CFG["cron"] = old_cron
    CRON_BYPASS = True
    print("  周末/时段外静默 ✓ 进入时段立即补提 ✓ cron 匹配（含边界 9:00/8:59）✓")

    print("场景6：配置在线修改（DIY 端到端，走 /api/config）")
    srv6 = Server(("127.0.0.1", 0), Handler)
    port6 = srv6.server_address[1]
    threading.Thread(target=srv6.serve_forever, daemon=True).start()
    base6 = f"http://127.0.0.1:{port6}"
    cfg_now = json.loads(urllib.request.urlopen(base6 + "/api/config").read().decode("utf-8"))
    assert cfg_now == CFG
    new_cfg = json.loads(json.dumps(CFG))
    new_cfg["types"][0]["interval_min"] = 5
    new_cfg["prepare_ahead_min"] = 3
    req3 = urllib.request.Request(base6 + "/api/config", data=json.dumps(new_cfg).encode("utf-8"),
                                  headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req3)
    assert CFG["types"][0]["interval_min"] == 5 and CFG["prepare_ahead_min"] == 3
    assert len(STATES) == len(CFG["types"])
    st3 = json.loads(urllib.request.urlopen(base6 + "/api/state").read().decode("utf-8"))
    assert st3["cron"] == CFG["cron"] and len(st3["types"]) == len(STATES)
    try:
        bad = urllib.request.Request(base6 + "/api/config", data=b'{"types":[]}',
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(bad)
        raise AssertionError("非法配置应被 400 拒绝")
    except urllib.error.HTTPError as e:
        assert e.code == 400
    srv6.shutdown()
    print("  GET /api/config ✓ POST 即时生效（interval/预告）✓ 非法配置 400 拒绝 ✓")

    print("最后发一条真实系统通知（你的屏幕右下角应能看到）...")
    ensure_icon_file()
    try:
        toast("✅ 提醒器自检通过", "喝水/起身各自倒计时，提前 5 分钟预告；控制台 /remind/")
    except Exception as exc:
        print(f"真实通知发送失败：{exc}")
        sys.exit(1)
    print("自检通过 ✓")


def main() -> None:
    if TEST:
        run_test()
        return
    ensure_single_instance()
    ensure_icon_file()
    if STARTUP_CFG_WARN:
        print(f"[{now_str()}] ⚠ {STARTUP_CFG_WARN}", flush=True)
    print(f"[{now_str()}] {APP_NAME}已启动："
          f"{'、'.join(f'{t['name']}每{t['interval_min']}分钟' for t in CFG['types'])}；"
          f"开会模式或键鼠空闲 ≥{CFG['idle_threshold_min']} 分钟时静默顺延并指数重提；"
          f"双击托盘=打开控制台；配置在 config.json / 控制台“⚙️设置”。", flush=True)
    print_urls()
    run_tray()


if __name__ == "__main__":
    main()
