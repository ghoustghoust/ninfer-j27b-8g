# -*- coding: utf-8 -*-
"""
ninfer 模型控制台 —— 实时监控台
==============================================================================
仿照参考截图实现的 Windows 桌面监控程序（tkinter），用于本机 ninfer 引擎包。

监控内容
    * GPU      : nvidia-smi（型号 / 利用率 / 显存 / 温度 / 功耗）
    * CPU/内存 : psutil（型号 / 总占用 / 每核 / 频率 / 内存 / 温度 / 功耗）
    * 引擎     : psutil + 端口探测（状态 / 进程号 / 工作集 / CPU 时间 / 运行时长 / 端口 / 实例数）
    * 实测吞吐 : 引擎 --request-log-jsonl（服务配置 / 中位数 / 前缓命中 / 请求计数 / 时间序列）
    * 其它页   : 参数 / 日志 / 一键测速 / 接入信息

依赖：标准库 + psutil（缺失时降级，不崩溃）。无需 pip 安装其它包。
运行：python ninfer-monitor.py
==============================================================================
"""

import os
import re
import sys
import json
import math
import time
import shlex
import socket
import threading
import subprocess
import statistics
from pathlib import Path
from collections import deque
from urllib import request as urlrequest
from urllib import error as urlerror

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

# ============================================================================
# 配置：内置默认值（对齐 start-pq2-dflash.bat）+ monitor-config.json 覆盖
# ============================================================================
ROOT = Path(__file__).resolve().parent
ENGINE_DIR = ROOT / "engine"
LOG_DIR = ROOT / "logs"
CONFIG_DIR = ROOT / "configs"                       # 每个模型一个 <name>.json
LEGACY_CONFIG_FILE = ROOT / "monitor-config.json"   # 旧版单文件，启动时自动迁移
MODEL_LIB = ROOT / "models" / "models"              # 本机唯一模型库（.ninfer 件）

def resolve_model_path(model_value):
    """模型路径解析：绝对路径原样；相对路径先相对 3.8_27b 根、再相对模型库找。
    只给文件名时自动在模型库中匹配（唯一件直取，多个则取含 qwen3.8/27b 的那个）。"""
    p = Path(str(model_value).strip().strip('"'))
    if p.is_absolute():
        return p
    cand = ROOT / p
    if cand.exists():
        return cand
    cand = MODEL_LIB / p
    if cand.exists():
        return cand
    # 只给了一个模糊名：在模型库里找
    if MODEL_LIB.exists():
        hits = list(MODEL_LIB.glob("*.ninfer"))
        if len(hits) == 1:
            return hits[0]
        lower = str(model_value).lower()
        for h in hits:
            n = h.name.lower()
            if ("27b" in lower or "qwen3.8" in lower) and "27b" in n:
                return h
    return p

def list_library_models():
    """模型库里的全部 .ninfer 件名（供表单下拉）。"""
    if MODEL_LIB.exists():
        return sorted(p.name for p in MODEL_LIB.glob("*.ninfer"))
    return []
DEFAULT_NAME = "default"
# 本包 Qwen3.8-27B 的原生窗口；--max-context 超过它必须启用 YaRN 外推
NATIVE_CTX = 262144
# 勾选 YaRN 后「逻辑上下文」的推荐档位：256K 原生窗 → 1M
# （外推倍数 1.0x / 1.25x / 1.5x / 2x / 2.5x / 3x / 3.5x / 4x）
# ⚠ 超过 655360 必须同步抬高 host_kv_mib，否则容量规则不过、引擎起不来（_read_form 会拦住）
ROPE_YARN_CTX_CHOICES = ["262144", "327680", "393216", "524288",
                         "655360", "786432", "917504", "1048576"]
ROPE_YARN_CTX_DEFAULT = "393216"       # 1.5x，本机实测跑通的档位
KV_PAGE_TOKENS = 64                    # 页大小：kv_capacity 40960 token = 640 页
HOST_PAGE_BYTES = 1646592              # 主机池每页字节（引擎 stats: host_kv_page_group_bytes）

# 超长上下文测速：沿用教程 §0.2 的“数数字”语料（语料不能换，否则读数不可横向比），
# 只是把 1..N 拉长当前文，末尾仍让模型接着数。
# ⚠ token 数必须按“每位数字 1 token + 每个分隔空格 1 token”估：用教程基准 1..300 标定
# （792 位数字 + 300 空格 ≈ 1092，加上约 40 token 指令 ≈ 题面 1133）。**不能**按
# “每数字固定 3.78 token”线性外推 —— 数字位数一变多就会严重低估（实测已把 393216 撑爆）。
COUNTING_INSTR_TOKENS = 40
LONG_CTX_SAFETY = 0.90          # 只用到引擎上限的 90%，留出估算误差
LONG_CTX_MAX_OUT = 256          # 测速请求的 max_tokens；引擎按“题面+输出”合计算上限
LONG_CTX_FOLLOW = "跟随当前引擎 max_context"
# 下拉档位 → 目标 prompt token 数；None = 跟随当前引擎的 max_context
LONG_CTX_PRESETS = {
    "32k（快速冒烟）": 32768,
    "64k": 65536,
    "128k": 131072,
    "262k（原生窗口上限）": 262144,
    LONG_CTX_FOLLOW: None,
}
LONG_CTX_DEFAULT = "32k（快速冒烟）"


def long_ctx_values(engine_ctx=None):
    """下拉项；「跟随当前引擎」那项把引擎当前的上限数值带上，否则看不出是多少。"""
    return [f"{k}（{engine_ctx:,}）" if k == LONG_CTX_FOLLOW and engine_ctx else k
            for k in LONG_CTX_PRESETS]

DEFAULT_CONFIG = {
    # 程序路径
    "engine_exe": str(ENGINE_DIR / "ninfer-serve-120a.exe"),
    "model": r"D:\models\ninfer\Ternary-Bonsai-2-27B-ninfer-v3.ninfer",
    # 网络
    "host": "127.0.0.1",
    "port": 8094,
    "stats_port": 8095,
    "model_id": "swift-1.5-qwen3.8-27b-xxs",
    # 上下文 / KV
    "max_context": 262144,
    "kv_capacity": 40960,
    "kv_dtype": "k8v4",
    "host_kv_mib": 16384,
    "prefill_chunk": 1024,
    # 位置外推：--max-context 超过模型原生窗口(NATIVE_CTX)时必须开
    "rope_yarn": False,
    # 推测解码（spec 为空 = 关闭）
    "spec": "dflash2",
    "draft_tokens": 7,
    "lm_head_draft": True,
    # 生成 / 调度
    "default_max_tokens": 32768,
    "max_concurrency": 1,
    "max_shared_prefixes": 0,
    # 采样
    "temperature": 0.7,
    "top_p": 0.9,
    "top_k": 20,
    "presence_penalty": 0,
    # 思考强度（--default-reasoning-effort；空=不传）
    "reasoning_effort": "none",
    # 日志
    "log_stats_interval_ms": 5000,
    "request_log": str(LOG_DIR / "engine-requests.jsonl"),
    "console_log": str(LOG_DIR / "engine-console.log"),
    # 附加引擎参数（追加到命令行末尾，空格分隔）
    "extra_args": "",
    # 启动引擎后自动拉起 OpenAI 网关（DSH 等客户端接 gateway_port）
    "auto_gateway": True,
    "gateway_port": 8081,
    "gateway_pool_tokens": 8192,
    # 启动前查杀占显存的 NVIDIA App/Overlay（8G 卡腾显存给引擎）
    "kill_gpu_squatters": True,
    # 启动前清理 KV 磁盘缓存残留（防累积失控，曾吃到 256G）
    "purge_disk_kv": True,
    # 引擎 KV 环境变量（见 start-pq2-dflash.bat）
    "kv_env": {
        "NINFER_KV_WINDOW": "16384",
        "NINFER_KV_RETRIEVE": "8192",
        "NINFER_HOST_PAGEABLE": "1",
        "NINFER_KV_REUSE_HOSTBACKED": "1",
    },
}

# 界面展示用的字段元数据：(key, 中文标签, 类型, 提示)
CFG_FIELDS = [
    ("engine_exe",        "引擎 exe",        "path", "引擎可执行文件路径（换 arch 构建时改这里）"),
    ("model",             "模型 .ninfer",     "path", "模型制品路径（本机件：bonsai2_27b PTQ1）"),
    ("host",              "监听地址",         "str",  "127.0.0.1=仅本机"),
    ("port",              "服务端口",         "int",  "引擎直连口；DSH 走网关口，一般不动"),
    ("stats_port",        "统计端口",         "int",  "本监控台吞吐页数据源；不能与服务端口相同"),
    ("model_id",          "模型 ID",          "str",  "客户端请求里的 model 字段要一致"),
    ("max_context",       "逻辑上下文",       "int",  "会话总长上限（token）；>262144 须勾 YaRN；越大→主机池需求越大"),
    ("kv_capacity",       "设备池 token",     "int",  "显存驻留 KV：速档 8192（省显存给 MTP）；稳定档 33536（全精确）；改后网关池须同步"),
    ("kv_dtype",          "KV 精度",          "str",  "rk2v4-e8 最省显存（速档）；rk4v4-e8 精度更高（稳定档）；k8v4 更大更吃显存"),
    ("host_kv_mib",       "主机池 MiB",       "int",  "内存 KV 卸载层（冷历史住这里）；容量规则：主机池页+设备池页≥逻辑上下文页"),
    ("prefill_chunk",     "预填块",           "int",  "prefill 分块粒度（128 的倍数）；256 够用，不是速度旋钮"),
    ("rope_yarn",         "YaRN 外推",        "bool", "逻辑上下文超 262144 原生窗口时必开，否则答案静默变差"),
    ("spec",              "推测解码",         "spec", "mtp=猜词投机（约 2 倍 decode，提速核心）；空=关闭（稳定档）"),
    ("draft_tokens",      "草稿窗口",         "int",  "投机深度 1..15：mtp 配 4；几乎不增显存，可试 8"),
    ("lm_head_draft",     "草稿头",           "bool", "用优化提案头做 draft（mtp/dflash 配合项）"),
    ("default_max_tokens","默认输出上限",     "int",  "单请求输出硬顶（思考+答案共享）；65536=大 SVG 不截断"),
    ("max_concurrency",   "并发数",           "int",  "同时解码请求数；KV ring 开启时必须=1"),
    ("max_shared_prefixes","共享前缀上限",    "int",  "ring 模式必须 0（勿动，动了引擎拒启）"),
    ("reasoning_effort",  "思考强度",         "choice", "引擎默认思考档：none=不思考最快；medium=日常；high/xhigh/max=深思考（耗时换质量）"),
    ("temperature",       "temperature",      "float","采样温度 0..2；越高越发散，编码建议 ≤0.7"),
    ("top_p",             "top-p",            "float","核采样阈值 0..1"),
    ("top_k",             "top-k",            "int",  "候选数 0..20"),
    ("presence_penalty",  "presence-penalty", "float","存在惩罚 -2..2；0=关；防复读可微调"),
    ("log_stats_interval_ms", "统计间隔 ms",  "int",  "stats 口刷新间隔（毫秒）"),
    ("request_log",       "请求日志 jsonl",   "path", "请求级日志（吞吐页数据源；自动轮转 100MiB×2）"),
    ("console_log",       "控制台日志",       "path", "引擎 stdout/stderr 落盘（排错第一现场）"),
    ("extra_args",        "附加参数",         "str", "追加到命令行的开关（空格分隔）。现含全部调优项，勿整段清空"),
    ("auto_gateway",      "自动网关",         "bool", "引擎就绪后自动拉起网关；DSH 适配器连的就是网关口"),
    ("gateway_port",      "网关端口",         "int", "网关监听口（默认 8081）"),
    ("gateway_pool_tokens","网关池 token",    "int", "必须与设备池 kv_capacity 相同，否则网关自检拒启"),
    ("kill_gpu_squatters","清占卡进程",       "bool", "启动前查杀 NVIDIA App/Overlay（8G 卡必开，腾显存）"),
    ("purge_disk_kv",     "清磁盘KV缓存",     "bool", "启动引擎前删除 KV 磁盘缓存残留（曾失控累积 256G；默认开）"),
]

CFG = json.loads(json.dumps(DEFAULT_CONFIG))   # 当前生效配置（UI 可改）
ACTIVE = DEFAULT_NAME                          # 当前配置名
BAD_NAME_CHARS = set('<>:"/\\|?*')

# 表单下拉可选项（Combobox 非只读，仍可手工输入其他值）
CFG_CHOICES = {
    "spec": ["", "mtp", "dflash", "dflash2"],
    "reasoning_effort": ["none", "low", "medium", "high", "xhigh", "max"],
}


def _blank():
    return json.loads(json.dumps(DEFAULT_CONFIG))


def config_path(name):
    return CONFIG_DIR / f"{name}.json"


def list_configs():
    if not CONFIG_DIR.exists():
        return []
    return sorted(p.stem for p in CONFIG_DIR.glob("*.json"))


def validate_name(name):
    """配置名合法且不重复时返回 None，否则返回错误说明。"""
    name = (name or "").strip()
    if not name:
        return "配置名不能为空"
    if any(c in BAD_NAME_CHARS for c in name) or name != name.strip():
        return '配置名不能包含 \\ / : * ? " < > | 等字符'
    if name in (".", "..") or name.endswith("."):
        return "配置名不合法"
    return None


def _merge_into(dst, src):
    for k, v in (src or {}).items():
        if k == "kv_env" and isinstance(v, dict):
            dst["kv_env"].update({str(a): str(b) for a, b in v.items()})
        elif k in dst:
            dst[k] = v


def load_config_file(name):
    """默认值 + configs/<name>.json 覆盖。"""
    data = _blank()
    p = config_path(name)
    if p.exists():
        try:
            _merge_into(data, json.loads(p.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"[config] 解析 {p.name} 失败，使用默认值：{e}", file=sys.stderr)
    return data


def save_config_file(name, data):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_path(name).write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")


def migrate_legacy():
    """把旧版 monitor-config.json 迁移成 configs/default.json（原文件改名备份）。"""
    if not LEGACY_CONFIG_FILE.exists() or config_path(DEFAULT_NAME).exists():
        return
    try:
        data = _blank()
        _merge_into(data, json.loads(LEGACY_CONFIG_FILE.read_text(encoding="utf-8")))
        save_config_file(DEFAULT_NAME, data)
        LEGACY_CONFIG_FILE.rename(LEGACY_CONFIG_FILE.with_suffix(".json.migrated"))
        print(f"[config] 已迁移 {LEGACY_CONFIG_FILE.name} -> configs/{DEFAULT_NAME}.json")
    except Exception as e:
        print(f"[config] 迁移旧配置失败（忽略）：{e}", file=sys.stderr)


def set_active(name):
    global ACTIVE
    ACTIVE = name


def load_config(name=None):
    """载入某个配置并设为当前。name 为空则用 ACTIVE，再退到第一个可用配置。"""
    global CFG
    migrate_legacy()
    names = list_configs()
    if name is None:
        name = ACTIVE if ACTIVE in names else (names[0] if names else DEFAULT_NAME)
    if name not in names:                 # 首次运行：生成一份默认配置
        save_config_file(name, _blank())
    CFG = load_config_file(name)
    set_active(name)
    return CFG


def engine_proc_name():
    return Path(str(CFG["engine_exe"])).name


def kv_ring_on(data=None):
    d = data if data is not None else CFG
    return bool(str((d.get("kv_env") or {}).get("NINFER_KV_WINDOW", "")).strip())


def _cfg_to_str(v):
    """配置值 -> 表单字符串。"""
    if isinstance(v, bool):
        return "1" if v else "0"
    return "" if v is None else str(v)


def host_kv_mib_for(max_context, kv_capacity):
    """满足容量规则（主机页 + 设备页 ≥ 逻辑页）所需的最小主机池 MiB；0 = 无需主机池。"""
    need_pages = (-(-int(max_context) // KV_PAGE_TOKENS)
                  - int(kv_capacity) // KV_PAGE_TOKENS)
    if need_pages <= 0:
        return 0
    return -(-(need_pages * HOST_PAGE_BYTES) // (1024 * 1024))

REFRESH_MS = 1000          # UI 刷新周期
POLL_S = 1.0               # 采样周期
MEDIAN_WINDOW = 40         # 中位数窗口（最近 N 条 tick）
TABLE_ROWS = 6             # 吞吐表可见行数（超出用滚动条查看）
TABLE_MAX = 300            # 吞吐表最多保留行数
LOG_VIEW_MAX = 20000       # 日志文本框最多保留行数
PAGE_TOKENS = 64           # KV 页大小（引擎约定：64 token = 1 页）

FONT_UI = ("Microsoft YaHei UI", 12)
FONT_MONO = ("Consolas", 12)
FONT_TITLE = ("Microsoft YaHei UI", 13, "bold")

# ============================================================================
# 全局共享状态（各采样线程写，UI 线程读）
# ============================================================================
LOCK = threading.Lock()
STATE = {
    "gpu": {"ok": False, "name": "", "util": None, "mem_used": None, "mem_total": None,
            "temp": None, "power": None, "power_limit": None},
    "sys": {"cpu_name": "", "cpu_total": None, "cores": [], "freq": None,
            "mem_used": None, "mem_total": None, "mem_pct": None},
    "engine": {"running": False, "pid": None, "rss": None, "cpu_time": None,
               "uptime": None, "port_open": False, "instances": 0},
    "online": False,                       # stats 端口是否可达
    "stats_raw": {},
    "ticks": deque(maxlen=240),            # 每条: {seq, ts, prefill, decode, ctx, kv_pages, host_bytes, running, prefilling}
    "tick_seq": 0,                         # tick 单调序号（UI 增量插入用）
    "requests": deque(maxlen=2000),        # 每条: {ts, prompt, completion, ttft, elapsed, finish, cache}
    "req_done": 0,
    "req_fail": 0,
    "cache_hit_reqs": 0,
    "log_lines": deque(maxlen=4000),
    "log_seq": 0,                          # 日志行单调序号（UI 增量渲染用）
    "jsonl_offset": 0,
    "console_offset": 0,
    "engine_proc": None,                   # 本程序启动的 Popen 句柄
    "last_error": "",
}


def st_set(path, value):
    """线程安全地写 STATE（path 形如 'gpu.util'）。"""
    with LOCK:
        node = STATE
        keys = path.split(".")
        for k in keys[:-1]:
            node = node[k]
        node[keys[-1]] = value


def st_get(path, default=None):
    with LOCK:
        node = STATE
        for k in path.split("."):
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node


# ============================================================================
# 通用工具
# ============================================================================
def bar(pct, width=24, filled="#", empty="."):
    """文本进度条，形如 [##########..........]"""
    if pct is None:
        return "[" + empty * width + "]"
    try:
        n = int(round(float(pct) / 100.0 * width))
    except Exception:
        n = 0
    n = max(0, min(width, n))
    return "[" + filled * n + empty * (width - n) + "]"


def gib(nbytes):
    if nbytes is None:
        return "n/a"
    return f"{nbytes / (1024 ** 3):.1f} GiB"


def mib(nbytes):
    if nbytes is None:
        return "n/a"
    return f"{nbytes / (1024 ** 2):.0f} MiB"


def fmt_duration(sec):
    if sec is None:
        return "n/a"
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} 时 {m} 分 {s} 秒"
    return f"{m} 分 {s} 秒"


def now_hms():
    return time.strftime("%H:%M:%S")


def norm_key(k):
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def find_values(obj, wanted, out=None):
    """在任意嵌套 JSON 里按归一化键名收集值（键名忽略大小写/下划线/连字符）。"""
    if out is None:
        out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            nk = norm_key(k)
            if nk in wanted and wanted[nk] not in out and isinstance(v, (int, float, str, bool)):
                out[wanted[nk]] = v
            find_values(v, wanted, out)
    elif isinstance(obj, list):
        for v in obj:
            find_values(v, wanted, out)
    return out


def http_get_json(url, timeout=1.0):
    with urlrequest.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def http_get_text(url, timeout=1.0):
    with urlrequest.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def engine_max_context_cached():
    """从已轮询缓存的 /stats 取引擎上限（零网络 I/O，不阻塞 UI）；取不到就退回当前配置。"""
    try:
        return int(st_get("stats_raw.capacity.max_context"))
    except (TypeError, ValueError):
        return int(CFG.get("max_context") or NATIVE_CTX)


def port_open(host, port, timeout=0.3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_cpu_name():
    """Windows 下取 CPU 品牌名（platform.processor() 给的不是品牌名）。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except Exception:
        import platform
        return platform.processor() or "n/a"


def _counting_digits(n):
    """1..n 全部数字的位数之和（如 n=300 → 792）。"""
    total = 0
    lo, hi, d = 1, 9, 1
    while lo <= n:
        top = min(hi, n)
        total += (top - lo + 1) * d
        lo *= 10
        hi = lo * 10 - 1
        d += 1
    return total


def estimate_counting_tokens(n):
    """“1 2 3 … n”＋指令的 token 数估计：每位数字 1 + 每个空格 1 + 指令。"""
    if n <= 0:
        return 0
    return _counting_digits(n) + n + COUNTING_INSTR_TOKENS


def long_prompt_numbers(target_tokens):
    """二分求“数到几”，使题面 token 估计不超过 target_tokens（下限 300）。"""
    lo, hi = 300, 600
    if estimate_counting_tokens(lo) >= target_tokens:
        return lo
    while estimate_counting_tokens(hi) < target_tokens and hi < 100_000_000:
        hi *= 2
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_counting_tokens(mid) <= target_tokens:
            lo = mid
        else:
            hi = mid - 1
    return lo


def engine_max_context(host, port):
    """问引擎自己的上下文上限（/props 的 n_ctx）；问不到就退回当前配置。"""
    try:
        d = http_get_json(f"http://{host}:{port}/props", timeout=2.0)
        n = (d.get("default_generation_settings") or {}).get("n_ctx")
        if n:
            return int(n)
    except Exception:
        pass
    return int(CFG.get("max_context") or NATIVE_CTX)


def build_long_speed_prompt(n):
    """教程 §0.2 的同款题面，只是把前文从 1..300 拉长到 1..n。"""
    prompt = " ".join(str(i) for i in range(1, n + 1))
    prompt += ("\n\nContinue the same number sequence from the next number. "
               "Output numbers only, in the same space-separated format, and "
               "keep going until the length limit.")
    return prompt


def counting_run_verdict(content, expected_next):
    """在回答里找第一段“连续递增 1”的整数串，判定接数是否正确。

    返回 (判定, 说明)。思考文本里的零星数字一般凑不出 ≥4 长连续串，故不干扰。
    """
    nums = [int(m) for m in re.findall(r"\d+", content or "")]
    if not nums:
        return "无法判定", "回答中没有整数（可能被截断或思考占满）"
    start = nums[0]
    for i in range(len(nums) - 3):
        if (nums[i + 1] == nums[i] + 1 and nums[i + 2] == nums[i] + 2
                and nums[i + 3] == nums[i] + 3):
            start = nums[i]
            break
    head = " ".join(str(x) for x in nums[nums.index(start):][:6])
    if start == expected_next:
        return "正确", f"从 {head} 接着数（期望 {expected_next}）"
    if start < expected_next:
        return "疑似静默答错", f"回答从 {head} 起，期望 {expected_next} 起（检索可能回退到早期数字）"
    return "可疑（跳号）", f"回答从 {head} 起，期望 {expected_next} 起"


def engine_argv():
    """按当前 CFG 构造引擎启动 argv。"""
    c = CFG
    argv = [
        str(c["engine_exe"]), str(resolve_model_path(c["model"])),
        "--host", str(c["host"]), "--port", str(c["port"]), "--model-id", str(c["model_id"]),
        "--max-context", str(c["max_context"]), "--kv-capacity", str(c["kv_capacity"]),
        "--kv-dtype", str(c["kv_dtype"]), "--host-kv-mib", str(c["host_kv_mib"]),
        "--prefill-chunk", str(c["prefill_chunk"]),
    ]
    if c.get("rope_yarn"):
        # YaRN 因子由引擎按 max-context / 原生窗口自动决定
        argv.append("--rope-yarn")
    spec = str(c.get("spec") or "").strip()
    if spec:
        argv += ["--spec", spec, "--draft-tokens", str(c["draft_tokens"])]
        if c.get("lm_head_draft"):
            argv.append("--lm-head-draft")
    argv += [
        "--default-max-tokens", str(c["default_max_tokens"]),
        "--max-concurrency", str(c["max_concurrency"]),
        "--max-shared-prefixes", str(c["max_shared_prefixes"]),
    ]
    effort = str(c.get("reasoning_effort") or "").strip()
    if effort:
        argv += ["--default-reasoning-effort", effort]
    argv += [
        "--presence-penalty", str(c["presence_penalty"]),
        "--temperature", str(c["temperature"]),
        "--top-p", str(c["top_p"]), "--top-k", str(c["top_k"]),
        # 监控依赖的两项
        "--request-log-jsonl", str(c["request_log"]),
        "--stats-port", str(c["stats_port"]),
        "--log-stats-interval-ms", str(c["log_stats_interval_ms"]),
    ]
    extra = str(c.get("extra_args") or "").strip()
    if extra:
        argv += shlex.split(extra)
    return argv


def engine_pkg_root():
    """从引擎 exe 反推引擎包根：exe 在 engines/<arch>/ 下，上退三级。
    若找不到 runtime/ 目录则继续上溯，兼容其他布局。"""
    p = Path(str(CFG["engine_exe"])).resolve().parent
    for _ in range(4):
        if (p / "runtime").is_dir() or (p / "gateway").is_dir():
            return p
        if p.parent == p:
            break
        p = p.parent
    return p


def gateway_paths():
    """引擎包根下的网关与内嵌 python。"""
    pkg = engine_pkg_root()
    return pkg / "gateway" / "chat_gateway.py", pkg / "runtime" / "python" / "python.exe"


def gateway_argv():
    gw_py, gw_pyexe = gateway_paths()
    return [
        str(gw_pyexe), str(gw_py),
        "--port", str(CFG.get("gateway_port", 8081)),
        "--engine", "http://127.0.0.1:" + str(CFG["port"]),
        "--pool-tokens", str(CFG.get("gateway_pool_tokens", CFG.get("kv_capacity", 8192))),
        "--headroom-tokens", "1024",
    ]


# ============================================================================
# 采样线程
# ============================================================================
def gpu_poller():
    cmd = ["nvidia-smi",
           "--query-gpu=name,utilization.gpu,memory.used,memory.total,"
           "temperature.gpu,power.draw,power.limit",
           "--format=csv,noheader,nounits"]
    while True:
        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL,
                                          creationflags=flags, timeout=8)
            line = out.decode("utf-8", "replace").strip().splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 7:
                def num(x):
                    try:
                        return float(x)
                    except ValueError:
                        return None
                st_set("gpu", {
                    "ok": True, "name": parts[0],
                    "util": num(parts[1]), "mem_used": num(parts[2]) * 1024 ** 2,
                    "mem_total": num(parts[3]) * 1024 ** 2, "temp": num(parts[4]),
                    "power": num(parts[5]), "power_limit": num(parts[6]),
                })
        except Exception as e:
            st_set("gpu", {"ok": False, "name": "", "util": None, "mem_used": None,
                           "mem_total": None, "temp": None, "power": None,
                           "power_limit": None})
            st_set("last_error", f"nvidia-smi: {e}")
        time.sleep(POLL_S)


def sys_poller():
    cpu_name = get_cpu_name()
    st_set("sys.cpu_name", cpu_name)
    if psutil:
        psutil.cpu_percent(interval=None)               # 预热
        psutil.cpu_percent(interval=None, percpu=True)
    while True:
        try:
            if psutil:
                total = psutil.cpu_percent(interval=None)
                cores = psutil.cpu_percent(interval=None, percpu=True)
                try:
                    freq = psutil.cpu_freq().current
                except Exception:
                    freq = None
                vm = psutil.virtual_memory()
                st_set("sys", {
                    "cpu_name": cpu_name, "cpu_total": total, "cores": cores,
                    "freq": freq, "mem_used": vm.used, "mem_total": vm.total,
                    "mem_pct": vm.percent,
                })
        except Exception as e:
            st_set("last_error", f"psutil: {e}")
        time.sleep(POLL_S)


def find_engine_procs():
    if not psutil:
        return []
    procs = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if (p.info["name"] or "").lower() == engine_proc_name().lower():
                procs.append(p)
        except Exception:
            continue
    return procs


def engine_poller():
    while True:
        try:
            procs = find_engine_procs()
            listen = port_open(CFG["host"], int(CFG["port"]))
            if procs:
                p = procs[0]
                with p.oneshot():
                    rss = p.memory_info().rss
                    cpu_time = sum(p.cpu_times()[:2])
                    ctime = p.create_time()
                st_set("engine", {
                    "running": True, "pid": p.pid, "rss": rss, "cpu_time": cpu_time,
                    "uptime": time.time() - ctime, "port_open": listen,
                    "instances": len(procs),
                })
            else:
                st_set("engine", {
                    "running": False, "pid": None, "rss": None, "cpu_time": None,
                    "uptime": None, "port_open": listen, "instances": 0,
                })
        except Exception as e:
            st_set("last_error", f"engine: {e}")
        time.sleep(POLL_S)


def stats_poller():
    """轮询 stats 端口的 /stats，仅用于判活与补充读数。"""
    while True:
        url = f"http://{CFG['host']}:{CFG['stats_port']}/stats"
        try:
            data = http_get_json(url, timeout=1.2)
            st_set("online", True)
            st_set("stats_raw", data if isinstance(data, dict) else {"value": data})
        except Exception:
            st_set("online", False)
            st_set("stats_raw", {})
        time.sleep(POLL_S)


def tail_jsonl(path, key_offset="jsonl_offset"):
    """逐行读新增的 jsonl；返回新行列表。"""
    p = Path(path)
    if not p.exists():
        return []
    try:
        size = p.stat().st_size
        off = st_get(key_offset, 0)
        if size < off:                    # 文件被截断/轮转
            off = 0
        if size == off:
            return []
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            f.seek(off)
            data = f.read()
            st_set(key_offset, f.tell())
        return [ln for ln in data.splitlines() if ln.strip()]
    except Exception as e:
        st_set("last_error", f"tail jsonl: {e}")
        return []


# jsonl 记录类型（真实 schema：每条记录带 event 字段）
EVENT_THROUGHPUT = "throughput"
EVENT_REQUEST_DONE = "request_done"
EVENT_REQUEST_START = "request_start"

# finish_reason 里出现这些词才算失败；output_limit / stop / length / tool_calls 都算正常
FINISH_FAIL_MARKERS = ("error", "abort", "cancel", "fail", "reject")

# 兜底：事件名未知时按键名模糊匹配（容忍 schema 漂移）
WANTED_TICK = {
    norm_key("prefill_tok_s"): "prefill", norm_key("prefill_tps"): "prefill",
    norm_key("decode_tok_s"): "decode", norm_key("decode_tps"): "decode",
    norm_key("running"): "running", norm_key("prefilling"): "prefilling",
    norm_key("frontier_tokens"): "ctx",
}
WANTED_REQ = {
    norm_key("prompt_tokens"): "prompt", norm_key("completion_tokens"): "completion",
    norm_key("ttft"): "ttft", norm_key("elapsed_seconds"): "elapsed",
    norm_key("finish_reason"): "finish", norm_key("prefix_cache_hit_tokens"): "cache",
}


def _ts_hms(ms):
    """引擎给的是 timestamp_unix_ms，转本地 时:分:秒。"""
    try:
        return time.strftime("%H:%M:%S", time.localtime(float(ms) / 1000.0))
    except (TypeError, ValueError):
        return now_hms()


def _is_failure(finish):
    fin = str(finish or "").lower()
    return any(m in fin for m in FINISH_FAIL_MARKERS)


def _push_tick(tick):
    """带单调序号地追加一条吞吐 tick（UI 靠 seq 做增量插入）。"""
    with LOCK:
        STATE["tick_seq"] = (STATE.get("tick_seq") or 0) + 1
        tick["seq"] = STATE["tick_seq"]
        STATE["ticks"].append(tick)


def jsonl_poller():
    while True:
        for raw in tail_jsonl(str(CFG["request_log"])):
            try:
                rec = json.loads(raw)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            ev = str(rec.get("event") or rec.get("type") or "").strip().lower()
            ts = _ts_hms(rec.get("timestamp_unix_ms"))

            if ev == EVENT_THROUGHPUT:
                tps = rec.get("throughput_tokens_per_second") or {}
                sch = rec.get("scheduler") or {}
                cc = rec.get("context_cache") or {}
                sel = cc.get("last_selection") or {}
                occ = cc.get("occupancy") or {}
                tick = {
                    "ts": ts,
                    "prefill": _num(tps.get("prefill")),
                    "decode": _num(tps.get("decode")),
                    "running": int(_num(sch.get("running")) or 0),
                    "prefilling": int(_num(sch.get("prefilling")) or 0),
                    # 上下文前沿：最近一次 KV 选择的快照，纯解码期间不更新（会保持不动）
                    "ctx": _num(sel.get("frontier_tokens")),
                    "kv_pages": _num(occ.get("device_main_kv_pages")),   # 设备池占用页
                    "host_bytes": _num(occ.get("host_kv_bytes")),        # 主机池占用字节
                }
                _push_tick(tick)

            elif ev == EVENT_REQUEST_DONE:
                res = rec.get("result") or {}
                tim = rec.get("timings_seconds") or {}
                spec = rec.get("speculative") or {}
                prompt = _num(res.get("prompt_tokens"))
                comp = _num(res.get("completion_tokens"))
                pf_s = _num(tim.get("prefill"))
                dc_s = _num(tim.get("decode"))
                req = {
                    "ts": ts,
                    "request_id": (rec.get("request") or {}).get("request_id"),
                    "prompt": prompt,
                    "completion": comp,
                    "ttft": _num(tim.get("ttft")), "ttft_is_ms": False,
                    "elapsed": _num(tim.get("total")),
                    "decode_seconds": dc_s,
                    "finish": res.get("finish_reason"),
                    "cache": _num(res.get("prefix_cache_hit_tokens")),
                    # 与引擎控制台同一算法：prompt/prefill 秒、completion/decode 秒
                    "prefill_tps": (prompt / pf_s) if (prompt and pf_s) else None,
                    "decode_tps": (comp / dc_s) if (comp and dc_s) else None,
                    "accepted": _num(spec.get("accepted_tokens")),
                    "drafted": _num(spec.get("drafted_tokens")),
                }
                with LOCK:
                    STATE["requests"].append(req)
                    if _is_failure(req["finish"]):
                        STATE["req_fail"] += 1
                    else:
                        STATE["req_done"] += 1
                    if req["cache"]:
                        STATE["cache_hit_reqs"] += 1

            else:
                # 未知事件：退回通用键名匹配，schema 变动时不至于完全失灵
                tv = find_values(rec, WANTED_TICK)
                rv = find_values(rec, WANTED_REQ)
                if tv:
                    _push_tick({
                        "ts": ts, "prefill": _num(tv.get("prefill")),
                        "decode": _num(tv.get("decode")),
                        "running": int(_num(tv.get("running")) or 0),
                        "prefilling": int(_num(tv.get("prefilling")) or 0),
                    })
                if "prompt" in rv or "completion" in rv:
                    with LOCK:
                        STATE["requests"].append({
                            "ts": ts, "prompt": _num(rv.get("prompt")),
                            "completion": _num(rv.get("completion")),
                            "ttft": _num(rv.get("ttft")), "ttft_is_ms": False,
                            "elapsed": _num(rv.get("elapsed")),
                            "finish": rv.get("finish"), "cache": _num(rv.get("cache")),
                        })
                        if _is_failure(rv.get("finish")):
                            STATE["req_fail"] += 1
                        else:
                            STATE["req_done"] += 1
                        if rv.get("cache"):
                            STATE["cache_hit_reqs"] += 1
        time.sleep(0.5)


def _num(v):
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def tail_text(path, key_offset):
    p = Path(path)
    if not p.exists():
        return []
    try:
        size = p.stat().st_size
        off = st_get(key_offset, 0)
        if size < off:
            off = 0
        if size == off:
            return []
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            f.seek(off)
            data = f.read()
            st_set(key_offset, f.tell())
        return data.splitlines()
    except Exception:
        return []


def console_poller_real():
    while True:
        for ln in tail_text(str(CFG["console_log"]), "console_offset"):
            with LOCK:
                STATE["log_lines"].append(ln)
                STATE["log_seq"] = (STATE.get("log_seq") or 0) + 1
        time.sleep(0.5)


# ============================================================================
# UI
# ============================================================================
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"ninfer 模型控制台 — {ROOT}")
        self.geometry("1280x900")
        self.minsize(1100, 760)

        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("TNotebook.Tab", font=FONT_UI, padding=(12, 4))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=6, pady=6)

        self.tab_dash = ttk.Frame(self.nb)
        self.tab_param = ttk.Frame(self.nb)
        self.tab_log = ttk.Frame(self.nb)
        self.tab_speed = ttk.Frame(self.nb)
        self.tab_api = ttk.Frame(self.nb)
        self.nb.add(self.tab_dash, text="实时看板")
        self.nb.add(self.tab_param, text="参数")
        self.nb.add(self.tab_log, text="日志")
        self.nb.add(self.tab_speed, text="一键测速")
        self.nb.add(self.tab_api, text="接入信息")

        self.vals = {}
        self.tabs = {}          # 配置名 -> 子标签页 Frame
        self.forms = {}         # 配置名 -> {"vars": {...}, "env": {...}}
        self.active = ACTIVE
        self._rebuilding = False
        self._build_dashboard()
        self._build_param()
        self._build_log()
        self._build_speed()
        self._build_api()

        self.after(300, self._refresh)
        self.after(1500, self._refresh_slow)

    # ---------------- 通用行控件 ----------------
    def _frame(self, parent, title, r, c, rs=1, cs=1, weight=1):
        f = ttk.LabelFrame(parent, text=title)
        f.grid(row=r, column=c, rowspan=rs, columnspan=cs, sticky="nsew",
               padx=4, pady=4)
        f.columnconfigure(1, weight=1)
        return f

    def _row(self, parent, r, label, boxed=False, width=32, unit=None, labelw=6):
        tk.Label(parent, text=label, width=labelw, anchor="w", font=FONT_UI,
                 fg="#222").grid(row=r, column=0, sticky="w", padx=(3, 4), pady=1)
        if boxed:
            w = tk.Label(parent, text="", relief="sunken", bd=1, bg="#ffffff",
                         anchor="w", font=FONT_MONO, width=width)
        else:
            w = tk.Label(parent, text="", anchor="w", font=FONT_MONO)
        w.grid(row=r, column=1, sticky="we", padx=(0, 4), pady=1)
        if unit:
            tk.Label(parent, text=unit, anchor="w", font=FONT_UI).grid(
                row=r, column=2, sticky="w")
        return w

    # ---------------- 实时看板 ----------------
    def _build_dashboard(self):
        root = self.tab_dash
        root.columnconfigure(0, weight=1, uniform="col")
        root.columnconfigure(1, weight=1, uniform="col")
        root.rowconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        # ---- GPU ----
        g = self._frame(root, "GPU", 0, 0)
        self.vals["gpu_name"] = self._row(g, 0, "型号", labelw=6)
        self.vals["gpu_util"] = self._row(g, 1, "利用率", boxed=True)
        self.vals["gpu_mem"] = self._row(g, 2, "显存", boxed=True)
        self.vals["gpu_temp"] = self._row(g, 3, "温度", boxed=True, width=10, unit="℃")
        self.vals["gpu_pow"] = self._row(g, 4, "功耗", boxed=True, width=16, unit="W")

        # ---- CPU / 内存 ----
        c = self._frame(root, "CPU / 内存", 0, 1)
        self.vals["cpu_name"] = self._row(c, 0, "型号")
        self.vals["cpu_total"] = self._row(c, 1, "总占用", boxed=True)
        self.vals["cpu_cores"] = self._row(c, 2, "每核")
        self.vals["cpu_freq"] = self._row(c, 3, "频率", width=10, unit="MHz")
        self.vals["mem"] = self._row(c, 4, "内存", boxed=True)
        self.vals["cpu_temp"] = self._row(c, 5, "温度")
        self.vals["cpu_pow"] = self._row(c, 6, "功耗")
        tk.Label(c, text="主板传感器，非 Windows 免管", anchor="w", fg="#999",
                 font=FONT_UI).grid(row=5, column=2, sticky="w")
        tk.Label(c, text="Windows 免管", anchor="w", fg="#999",
                 font=FONT_UI).grid(row=6, column=2, sticky="w")

        # ---- 引擎 ----
        e = self._frame(root, "引擎", 1, 0)
        self.vals["eng_state"] = self._row(e, 0, "状态", labelw=6)
        self.vals["eng_pid"] = self._row(e, 1, "进程号", labelw=6)
        self.vals["eng_rss"] = self._row(e, 2, "工作集", labelw=6)
        self.vals["eng_cpu"] = self._row(e, 3, "CPU 时间", labelw=6)
        self.vals["eng_uptime"] = self._row(e, 4, "运行时长", labelw=6)
        self.vals["eng_port"] = self._row(e, 5, "端口", labelw=6)
        self.vals["eng_inst"] = self._row(e, 6, "实例数", labelw=6)
        self.lbl_eng_note = tk.Label(e, text="", anchor="w", fg="#999", font=FONT_UI)
        self.lbl_eng_note.grid(row=6, column=2, sticky="w")

        # ---- 实测吞吐 ----
        t = self._frame(root, "实测吞吐（引擎 --request-log-jsonl）", 1, 1)
        self.vals["thr_cfg"] = self._row(t, 0, "服务配置", labelw=8)
        self.vals["thr_median"] = self._row(t, 1, "中位数", labelw=8)
        self.vals["thr_cache"] = self._row(t, 2, "前缓命中", labelw=8)
        self.vals["thr_reqs"] = self._row(t, 3, "请求计数", labelw=8)

        twrap = ttk.Frame(t)
        twrap.grid(row=4, column=0, columnspan=3, sticky="nsew", padx=6, pady=(6, 2))
        twrap.columnconfigure(0, weight=1)
        twrap.rowconfigure(0, weight=1)
        tbl = ttk.Treeview(twrap, columns=("t", "p", "d", "c", "k", "h", "r"),
                           show="headings", height=TABLE_ROWS)
        for col, txt, w in (("t", "时间", 85), ("p", "prefill t/s", 85),
                            ("d", "decode t/s", 85), ("c", "上下文前沿", 145),
                            ("k", "设备池", 100), ("h", "主机池", 130),
                            ("r", "running/prefilling", 135)):
            tbl.heading(col, text=txt)
            tbl.column(col, width=w, minwidth=w, anchor="center", stretch=False)
        vsb = ttk.Scrollbar(twrap, orient="vertical", command=tbl.yview)
        hsb = ttk.Scrollbar(twrap, orient="horizontal", command=tbl.xview)
        tbl.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        tbl.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        t.rowconfigure(4, weight=1)
        self.tbl = tbl
        self._tbl_last_seq = 0

        # ---- 按钮行 ----
        btns = ttk.Frame(self.tab_dash)
        btns.grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=(2, 0))
        for txt, cb in (("启动引擎", self.on_start), ("停止引擎", self.on_stop),
                        ("重新探测", self.on_rescan), ("打开日志目录", self.on_open_logs)):
            ttk.Button(btns, text=txt, width=12, command=cb).pack(side="left", padx=3)
        ttk.Label(btns, text="启动配置", font=FONT_UI).pack(side="left", padx=(14, 4))
        self.cfg_pick = ttk.Combobox(btns, state="readonly", width=44,
                                     values=list_configs())
        self.cfg_pick.pack(side="left")
        self.cfg_pick.bind("<<ComboboxSelected>>", self._on_cfg_pick)
        if ACTIVE in list_configs():
            self.cfg_pick.set(ACTIVE)

        # ---- 探测结论 ----
        p = ttk.LabelFrame(self.tab_dash, text="探测结论")
        p.grid(row=3, column=0, columnspan=2, sticky="nsew", padx=4, pady=4)
        p.columnconfigure(1, weight=1)
        self.vals["probe_engine"] = self._row(p, 0, "引擎", labelw=6)
        self.vals["probe_model"] = self._row(p, 1, "模型", labelw=6)

    # ---------------- 参数（多配置：每个模型一个子标签页） ----------------
    def _build_param(self):
        f = self.tab_param
        bar = ttk.Frame(f)
        bar.pack(side="top", fill="x", padx=8, pady=(8, 4))
        tk.Label(bar, text="配置", font=FONT_TITLE).pack(side="left", padx=(0, 6))
        for txt, cb in (("新建", self.on_cfg_new), ("拷贝当前", self.on_cfg_clone),
                        ("重命名", self.on_cfg_rename), ("删除", self.on_cfg_delete),
                        ("保存并应用", self.on_cfg_save), ("重新加载", self.on_cfg_reload),
                        ("打开配置目录", self.on_cfg_open_dir)):
            ttk.Button(bar, text=txt, width=11, command=cb).pack(side="left", padx=2)
        self.cfg_status = tk.Label(bar, text="", font=FONT_UI, fg="#0a0")
        self.cfg_status.pack(side="left", padx=8)

        tk.Label(f, text="改端口/日志路径后需重启本程序；改引擎参数后需重启引擎",
                 font=FONT_UI, fg="#888").pack(side="bottom", anchor="e", padx=10,
                                                pady=(0, 4))
        pv = ttk.LabelFrame(f, text="启动 argv 预览")
        pv.pack(side="bottom", fill="x", padx=6, pady=(0, 2))
        pv.columnconfigure(0, weight=1)
        self.argv_preview = tk.Text(pv, height=4, wrap="word", font=FONT_MONO, bg="#f6f6f6")
        self.argv_preview.grid(row=0, column=0, sticky="we", padx=4, pady=4)

        self.subnb = ttk.Notebook(f)
        self.subnb.pack(side="top", fill="both", expand=True, padx=6, pady=4)
        self.subnb.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self._rebuild_config_tabs()

    def _build_config_form(self, parent, name):
        """在 parent 里构建某配置的表单，返回 {"vars": {...}, "env": {...}}。"""
        data = load_config_file(name)
        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True, padx=4, pady=4)
        canvas = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # 滚轮只在指针位于本配置页时生效，避免抢走看板表格的滚轮
        def _wheel(e):
            canvas.yview_scroll(int(-e.delta / 120), "units")
        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", _wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        inner.columnconfigure(0, weight=1)
        meta = {k: (label, typ, hint) for k, label, typ, hint in CFG_FIELDS}
        groups = [
            ("路径", ["engine_exe", "model"]),
            ("网络", ["host", "port", "stats_port", "model_id"]),
            ("上下文 / KV", ["max_context", "kv_capacity", "kv_dtype", "host_kv_mib",
                             "prefill_chunk", "rope_yarn"]),
            ("推测解码", ["spec", "draft_tokens", "lm_head_draft"]),
            ("生成 / 调度", ["default_max_tokens", "max_concurrency",
                             "max_shared_prefixes", "reasoning_effort"]),
            ("采样", ["temperature", "top_p", "top_k", "presence_penalty"]),
            ("日志", ["log_stats_interval_ms", "request_log", "console_log"]),
        ]
        form = {"vars": {}, "env": {}}
        r = 0

        # ── 模型库速查（置顶：在"模型 .ninfer"路径字段所在分组上方）──────────
        # (件名, 中英对照, 用途)
        MODEL_CATALOG = [
            ("bonsai2_27b_ternary_ptq1_native_mtp.ninfer",
             "bonsai2 原版 ternary（Qwen3.5 27B 三元 PTQ1 + MTP 头）",
             "日常主力，最快档默认件"),
            ("heretic-27b-ptq1-mtponly.ninfer",
             "heretic 无审查版（同架构同量化微调件）",
             "敏感/创作题材不拒绝；速度与原版一致"),
            ("bonsai2_27b_ptq1_native_mtp_vision.ninfer",
             "bonsai2 视觉版（+27 层视觉塔，可读图）",
             "发截图/图片提问；需配合 --vision --vision-residency cpu"),
        ]
        if list_library_models():
            mlf = ttk.LabelFrame(inner, text="模型库（双击行选用 → 写入下方「模型 .ninfer」）")
            mlf.grid(row=r, column=0, sticky="we", padx=8, pady=4)
            mlf.columnconfigure(0, weight=1)
            r += 1
            tree = ttk.Treeview(mlf, columns=("file", "name", "use"),
                                show="headings", height=3)
            for col, w, title in (("file", 320, "文件名"), ("name", 400, "中英对照"),
                                  ("use", 430, "用途")):
                tree.heading(col, text=title)
                tree.column(col, width=w, anchor="w")
            for fn, cn, use in MODEL_CATALOG:
                exist = "✓ " if (MODEL_LIB / fn).exists() else "（缺）"
                tree.insert("", "end", values=(exist + fn, cn, use))
            tree.pack(fill="x", padx=4, pady=4)

            def _pick_model(event, f=form, t=tree):
                sel = t.focus()
                if not sel:
                    return
                fname = t.item(sel, "values")[0]
                fname = fname[2:] if fname.startswith("✓ ") else fname
                f["vars"]["model"].set(fname)
                self._refresh_argv_preview()
            tree.bind("<Double-1>", _pick_model)
            tk.Label(mlf, text="（其余参数不变；换件后需重启引擎生效）",
                     font=FONT_UI, fg="#888").pack(anchor="w", padx=6, pady=(0, 4))

        for gtitle, keys in groups:
            lf = ttk.LabelFrame(inner, text=gtitle)
            lf.grid(row=r, column=0, sticky="we", padx=8, pady=4)
            lf.columnconfigure(1, weight=1)
            rr = 0

            for k in keys:
                label, typ, hint = meta[k]
                tk.Label(lf, text=label, anchor="w", font=FONT_UI, width=15).grid(
                    row=rr, column=0, sticky="w", padx=(4, 6), pady=2)
                var = tk.StringVar(value=_cfg_to_str(data.get(k)))
                if typ == "bool":
                    w = ttk.Checkbutton(lf, variable=var, onvalue="1", offvalue="0")
                    if k == "rope_yarn":
                        # 勾/取消 YaRN 时，切换「逻辑上下文」的输入方式
                        w.configure(command=lambda f=form,
                                    v=var: self._sync_ctx_choice(f, v))
                elif k == "max_context":
                    # 只有勾了 YaRN 才能用下拉档位；否则是自由填写的输入框
                    yarn_on = _cfg_to_str(data.get("rope_yarn")) == "1"
                    w = ttk.Combobox(lf, textvariable=var, width=12,
                                     values=ROPE_YARN_CTX_CHOICES if yarn_on else (),
                                     state="readonly" if yarn_on else "normal")
                    form["ctx_box"] = w
                elif k in CFG_CHOICES:
                    w = ttk.Combobox(lf, textvariable=var, width=12,
                                     values=CFG_CHOICES[k])
                else:
                    w = tk.Entry(lf, textvariable=var, font=FONT_MONO)
                w.grid(row=rr, column=1, sticky="we", padx=(0, 6), pady=2)
                if typ == "path":
                    ttk.Button(lf, text="浏览", width=6,
                               command=lambda kk=k, nn=name: self._browse(nn, kk)).grid(
                        row=rr, column=2, padx=(0, 6))
                tk.Label(lf, text=hint, anchor="w", fg="#888", font=FONT_UI).grid(
                    row=rr, column=3, sticky="w")
                form["vars"][k] = var
                rr += 1
            r += 1

        lf = ttk.LabelFrame(inner, text="KV 环境变量（引擎启动时注入）")
        lf.grid(row=r, column=0, sticky="we", padx=8, pady=4)
        lf.columnconfigure(1, weight=1)
        er = 0
        for k in data.get("kv_env", {}).keys():
            tk.Label(lf, text=k, anchor="w", font=FONT_MONO, width=26).grid(
                row=er, column=0, sticky="w", padx=(4, 6), pady=2)
            var = tk.StringVar(value=str(data["kv_env"].get(k, "")))
            tk.Entry(lf, textvariable=var, font=FONT_MONO).grid(
                row=er, column=1, sticky="we", padx=(0, 6), pady=2)
            form["env"][k] = var
            er += 1
        tk.Label(lf, text="NINFER_KV_WINDOW 非空时，max-concurrency 必须为 1",
                 fg="#c60", font=FONT_UI).grid(row=er, column=0, columnspan=4,
                                               sticky="w", padx=4, pady=(2, 4))
        return form

    def _rebuild_config_tabs(self, select=None):
        """按 configs/ 目录重建子标签页。"""
        self._rebuilding = True
        try:
            for tab in self.tabs.values():
                tab.destroy()
            self.tabs, self.forms = {}, {}
            names = list_configs()
            if not names:                       # 兜底：保证至少有一份配置
                save_config_file(DEFAULT_NAME, _blank())
                names = list_configs()
            for name in names:
                tab = ttk.Frame(self.subnb)
                self.subnb.add(tab, text=name)
                self.tabs[name] = tab
                self.forms[name] = self._build_config_form(tab, name)
            target = select if select in names else (
                self.active if self.active in names else names[0])
            self.subnb.select(self.tabs[target])
        finally:
            self._rebuilding = False
        self._activate(target)
        self._refresh_cfg_pick()

    def _refresh_cfg_pick(self):
        """同步看板上的“启动配置”下拉框（带中文用途标注）。"""
        if not hasattr(self, "cfg_pick"):
            return
        names = list_configs()
        labeled = []
        for n in names:
            d = load_config_file(n)
            desc = str(d.get("_desc") or "").strip()
            labeled.append(f"{n} — {desc}" if desc else n)
        self.cfg_pick.configure(values=labeled)
        for label in labeled:
            if label.startswith(self.active + " ") or label == self.active:
                self.cfg_pick.set(label)
                break
        else:
            self.cfg_pick.set(labeled[0] if labeled else "")

    def _picked_cfg_name(self):
        """从带标注的下拉文本反解配置名。"""
        return (self.cfg_pick.get() or "").split(" — ")[0].strip()

    def _on_cfg_pick(self, event=None):
        """看板下拉框切换启动配置：联动参数页子标签。"""
        name = self._picked_cfg_name()
        if not hasattr(self, "subnb") or name not in self.forms:
            return
        if self.active != name:
            self.subnb.select(self.tabs[name])
            self._activate(name)

    def _activate(self, name):
        """切换当前配置：把该页的值载入 CFG 并刷新预览/探测。"""
        self.active = name
        set_active(name)
        data, _ = self._read_form(name)
        CFG.clear()
        CFG.update(data)
        self._refresh_argv_preview()
        self._refresh_probe()
        if hasattr(self, "cfg_pick"):
            self.cfg_pick.set(name)
        self.cfg_status.configure(text=f"当前：{name}（configs/{name}.json）", fg="#06c")

    def _on_tab_changed(self, event=None):
        if self._rebuilding:
            return
        name = self.subnb.tab(self.subnb.select(), "text")
        if name in self.forms:
            self._activate(name)

    def _read_form(self, name):
        """从某配置页读回值 -> (data, errors)。非法项回退默认值，保证 argv 可用。"""
        form = self.forms[name]
        data = _blank()
        errors = []
        types = {k: t for k, _, t, _ in CFG_FIELDS}
        for k, var in form["vars"].items():
            typ = types[k]
            raw = var.get().strip()
            if typ == "bool":
                data[k] = (raw == "1")
            elif typ in ("int", "float"):
                try:
                    data[k] = int(raw) if typ == "int" else float(raw)
                except ValueError:
                    data[k] = DEFAULT_CONFIG[k]
                    errors.append(f"{k} 需为{'整数' if typ == 'int' else '数字'}：{raw!r}")
            else:
                data[k] = raw
        data["kv_env"] = {k: v.get().strip() for k, v in form["env"].items()}
        if kv_ring_on(data) and data.get("max_concurrency") != 1:
            errors.append("KV ring（NINFER_KV_WINDOW）开启时 max-concurrency 必须为 1")
        if data.get("max_context", 0) > NATIVE_CTX and not data.get("rope_yarn"):
            errors.append(f"逻辑上下文超过模型原生窗口 {NATIVE_CTX} 时必须勾选 YaRN 外推，"
                          "否则位置编码不外推，答案会静默变差")
        need_mib = host_kv_mib_for(data.get("max_context") or 0, data.get("kv_capacity") or 0)
        if need_mib > (data.get("host_kv_mib") or 0):
            errors.append(f"逻辑上下文 {data.get('max_context')} 需主机池 ≥ {need_mib} MiB，"
                          f"当前只有 {data.get('host_kv_mib')} MiB"
                          "（容量规则：主机池页 + 设备池页 ≥ 逻辑上下文页）")
        if data.get("port") == data.get("stats_port"):
            errors.append("服务端口与统计端口不能相同")
        return data, errors

    def _sync_ctx_choice(self, form, yarn_var):
        """YaRN 勾选状态变化时，切换「逻辑上下文」是自由填写还是档位下拉。"""
        box = form.get("ctx_box")
        if box is None:
            return
        if yarn_var.get() == "1":
            box.configure(values=ROPE_YARN_CTX_CHOICES, state="readonly")
            try:
                cur = int(box.get() or 0)
            except ValueError:
                cur = 0
            if cur <= NATIVE_CTX:        # 原生窗口内本来不用外推，给个推荐档位
                box.set(ROPE_YARN_CTX_DEFAULT)
        else:
            box.configure(values=(), state="normal")

    def _browse(self, name, key):
        cur = self.forms[name]["vars"][key].get()
        init = str(Path(cur).parent) if cur else str(ROOT)
        if key == "engine_exe":
            p = filedialog.askopenfilename(title="选择引擎 exe", initialdir=init,
                                           filetypes=[("可执行", "*.exe"), ("全部", "*.*")])
        else:
            p = filedialog.askopenfilename(title="选择模型", initialdir=init,
                                           filetypes=[("NInfer 模型", "*.ninfer"),
                                                      ("全部", "*.*")])
        if p:
            self.forms[name]["vars"][key].set(p)

    def _refresh_argv_preview(self):
        self.argv_preview.configure(state="normal")
        self.argv_preview.delete("1.0", "end")
        self.argv_preview.insert("1.0", " ".join(engine_argv()))
        self.argv_preview.configure(state="disabled")

    # ---------------- 配置管理 ----------------
    def _ask_new_name(self, title, prompt, initial=None):
        """弹输入框要一个不重复的合法配置名；非法/重复返回 None（已提示）。"""
        name = simpledialog.askstring(title, prompt, initialvalue=initial, parent=self)
        if name is None:
            return None
        name = name.strip()
        err = validate_name(name)
        if err:
            messagebox.showerror(title, err)
            return None
        if name in list_configs():
            messagebox.showerror(title, f"配置名已存在：{name}\n请换一个名字。")
            return None
        return name

    def on_cfg_new(self):
        name = self._ask_new_name("新建配置", "新配置名（不能与已有重复）：")
        if name is None:
            return
        try:
            save_config_file(name, _blank())
        except Exception as e:
            messagebox.showerror("新建配置", f"写入失败：{e}")
            return
        self._rebuild_config_tabs(select=name)
        self.cfg_status.configure(text=f"已新建 configs/{name}.json", fg="#0a0")

    def on_cfg_clone(self):
        src = self.active
        name = self._ask_new_name("拷贝配置", f"基于「{src}」拷贝出的新配置名：")
        if name is None:
            return
        data, _ = self._read_form(src)      # 含当前未保存的修改
        try:
            save_config_file(name, data)
        except Exception as e:
            messagebox.showerror("拷贝配置", f"写入失败：{e}")
            return
        self._rebuild_config_tabs(select=name)
        self.cfg_status.configure(text=f"已从「{src}」拷贝出 {name}", fg="#0a0")

    def on_cfg_rename(self):
        old = self.active
        name = simpledialog.askstring("重命名配置", f"「{old}」的新名字：",
                                      initialvalue=old, parent=self)
        if name is None:
            return
        name = name.strip()
        if name == old:
            return
        err = validate_name(name)
        if err:
            messagebox.showerror("重命名配置", err)
            return
        if name in list_configs():
            messagebox.showerror("重命名配置", f"配置名已存在：{name}")
            return
        data, _ = self._read_form(old)
        try:
            save_config_file(name, data)
            config_path(old).unlink()
        except Exception as e:
            messagebox.showerror("重命名配置", f"失败：{e}")
            return
        if self.active == old:
            set_active(name)
        self._rebuild_config_tabs(select=name)
        self.cfg_status.configure(text=f"已重命名：{old} -> {name}", fg="#0a0")

    def on_cfg_delete(self):
        name = self.active
        if len(list_configs()) <= 1:
            messagebox.showwarning("删除配置", "至少要保留一个配置。")
            return
        if not messagebox.askyesno("删除配置",
                                   f"确定删除配置「{name}」？\nconfigs/{name}.json 将被删除，不可恢复。"):
            return
        try:
            config_path(name).unlink()
        except Exception as e:
            messagebox.showerror("删除配置", f"失败：{e}")
            return
        self._rebuild_config_tabs()
        self.cfg_status.configure(text=f"已删除配置「{name}」", fg="#c60")

    def on_cfg_save(self):
        name = self.active
        data, errors = self._read_form(name)
        if errors:
            messagebox.showerror("配置有误", "\n".join(errors))
            return
        try:
            save_config_file(name, data)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))
            return
        CFG.clear()
        CFG.update(data)
        self._refresh_argv_preview()
        self._refresh_probe()
        self.cfg_status.configure(text=f"已保存 configs/{name}.json（{now_hms()}）", fg="#0a0")

    def on_cfg_reload(self):
        """丢弃当前页改动，重新从磁盘读取该配置。"""
        name = self.active
        if not messagebox.askyesno("重新加载", f"放弃「{name}」未保存的修改，从文件重读？"):
            return
        self._rebuild_config_tabs(select=name)
        self.cfg_status.configure(text=f"已从 configs/{name}.json 重读", fg="#06c")

    def on_cfg_open_dir(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(CONFIG_DIR))       # noqa: 仅 Windows
        except Exception as e:
            messagebox.showerror("打开配置目录", str(e))

    # ---------------- 日志 ----------------
    def _build_log(self):
        f = self.tab_log
        top = ttk.Frame(f)
        top.pack(fill="x", padx=6, pady=(6, 0))
        self.lbl_log_path = tk.Label(top, text="", anchor="w", font=FONT_UI)
        self.lbl_log_path.pack(side="left")
        self.log_text = tk.Text(f, wrap="none", font=FONT_MONO, bg="#111", fg="#ddd")
        self.log_text.pack(fill="both", expand=True, padx=6, pady=6)
        self._log_seen = 0

    # ---------------- 一键测速 ----------------
    def _build_speed(self):
        f = self.tab_speed
        top = ttk.Frame(f)
        top.pack(fill="x", padx=8, pady=8)
        ttk.Button(top, text="发送测速请求（1000 token 数数字）",
                   command=self.on_speed_test).pack(side="left")
        ttk.Button(top, text="发送超长上下文测速",
                   command=self.on_long_speed_test).pack(side="left", padx=(8, 0))
        ttk.Label(top, text="长度", font=FONT_UI).pack(side="left", padx=(12, 2))
        self.long_ctx_choice = tk.StringVar(value=LONG_CTX_DEFAULT)
        self.long_ctx_box = ttk.Combobox(top, textvariable=self.long_ctx_choice,
                                         state="readonly", width=36, font=FONT_UI,
                                         values=long_ctx_values(),
                                         postcommand=self._refresh_long_ctx_values)
        self.long_ctx_box.pack(side="left")
        self.lbl_speed_addr = tk.Label(top, text="", font=FONT_UI, fg="#555")
        self.lbl_speed_addr.pack(side="left")
        self.speed_text = tk.Text(f, wrap="word", font=FONT_MONO, bg="#fbfbfb")
        self.speed_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.speed_text.insert("1.0", "点击上方按钮发一条 1000 token 的“数数字”请求；\n"
                                       "读数从引擎的 request-log-jsonl 里取（与引擎控制台同源）。\n"
                                       "\n超长上下文测速：把 1..N 拉长当前文，末尾仍让模型接着数；\n"
                                       "  自动判定是否从 N+1 接对（答错即长上下文检索失败/静默答错）。\n"
                                       "  实测引擎上限（/props 的 n_ctx），只用其 90% 并扣掉输出 token，\n"
                                       "  超限时自动收缩语料，不会再把请求撑爆。\n"
                                       "  请求在飞时每 5 秒打印一行 /stats 进度：\n"
                                       "  prefill 进度条 + 实时 tok/s + ETA + 设备池/主机池/前沿/换出。\n"
                                       "  ⚠ 冷预填随长度平方增长：32k ≈ 13 秒、64k ≈ 1 分钟、\n"
                                       "     128k ≈ 4 分钟、262k ≈ 15 分钟、跟随 393216 ≈ 32 分钟。\n"
                                       "  超 2 分钟的冷预填可能被传输层断开 —— 引擎仍在跑，不是崩溃，\n"
                                       "  看引擎控制台日志确认。默认档用 32k 冒烟。\n")
        self.speed_text.configure(state="disabled")

    # ---------------- 接入信息 ----------------
    def _build_api(self):
        f = self.tab_api
        self.api_text = tk.Text(f, wrap="word", font=FONT_MONO, bg="#fbfbfb")
        self.api_text.pack(fill="both", expand=True, padx=6, pady=6)
        self._refresh_api_text()

    def _refresh_api_text(self):
        self.api_text.configure(state="normal")
        self.api_text.delete("1.0", "end")
        base = f"http://{CFG['host']}:{CFG['port']}"
        sbase = f"http://{CFG['host']}:{CFG['stats_port']}"
        self.api_text.insert("1.0", "\n".join([
            "OpenAI 兼容接口",
            f"  base_url        {base}/v1",
            f"  chat            POST {base}/v1/chat/completions",
            f"  models          GET  {base}/v1/models",
            "",
            "Anthropic Messages",
            f"  messages        POST {base}/v1/messages",
            "",
            "统计 / 健康",
            f"  health          GET  {sbase}/health",
            f"  stats           GET  {sbase}/stats",
            f"  load            GET  {sbase}/v1/load",
            f"  metrics         GET  {sbase}/metrics",
            "",
            "curl 示例",
            f'  curl {base}/v1/chat/completions -H "Content-Type: application/json" \\',
            f'    -d "{{\\"model\\":\\"{CFG["model_id"]}\\",\\"messages\\":[{{\\"role\\":\\"user\\",\\"content\\":\\"hi\\"}}]}}"',
            "",
            "说明：/v1/models 返回 200 不等于可服务；判活需真发一条请求。",
        ]))
        self.api_text.configure(state="disabled")

    # ---------------- 按钮回调 ----------------
    def on_start(self):
        if st_get("engine.running"):
            messagebox.showinfo("启动引擎", "引擎已在运行。")
            return
        if CFG.get("kill_gpu_squatters"):
            for name in ("NVIDIA Overlay.exe", "NVIDIA App.exe"):
                try:
                    subprocess.run(["taskkill", "/IM", name, "/F"],
                                   capture_output=True, timeout=8)
                except Exception:
                    pass
        # 启动前清理 KV 磁盘缓存残留（历史教训：磁盘层按模型件分目录累积，曾吃到 256G）
        if CFG.get("purge_disk_kv", True):
            purged = self._purge_disk_kv_cache()
            if purged:
                size_txt = (f"{purged[0]:.1f} GiB" if purged[0] >= 1
                            else f"{purged[0] * 1024:.0f} MiB")
                messagebox.showinfo("启动引擎",
                                    f"已清理 KV 磁盘缓存残留：{size_txt}\n"
                                    f"（目录：{purged[1]}）")
        exe, model = Path(str(CFG["engine_exe"])), resolve_model_path(CFG["model"])
        if not exe.exists():
            messagebox.showerror("启动引擎", f"找不到引擎：\n{exe}")
            return
        if not model.exists():
            messagebox.showerror("启动引擎",
                                 f"找不到模型：\n{model}\n\n模型库 {MODEL_LIB} 现有：\n"
                                 + "\n".join(list_library_models()))
            return
        if kv_ring_on() and CFG.get("max_concurrency") != 1:
            messagebox.showerror("启动引擎",
                                 "KV ring（NINFER_KV_WINDOW）开启时 max-concurrency 必须为 1。\n"
                                 "请在「参数」页修改后重试。")
            return
        Path(str(CFG["request_log"])).parent.mkdir(parents=True, exist_ok=True)
        Path(str(CFG["console_log"])).parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.update({str(k): str(v) for k, v in CFG["kv_env"].items()})
        # DLL 搜索路径：引擎包布局 exe=engines/<arch>/，运行库在包根 runtime/
        pkg_root = engine_pkg_root()
        env["PATH"] = (str(pkg_root / "runtime") + os.pathsep
                       + str(ENGINE_DIR) + os.pathsep + str(ENGINE_DIR / "x64") + os.pathsep
                       + env.get("PATH", ""))
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            fh = open(CFG["console_log"], "ab", buffering=0)
            proc = subprocess.Popen(engine_argv(), cwd=str(Path(str(CFG["engine_exe"])).parent),
                                    env=env, stdout=fh, stderr=subprocess.STDOUT,
                                    creationflags=flags)
            st_set("engine_proc", proc)
            fh.close()          # 子进程已持有该句柄，父进程不必留（也不重置日志偏移，续写不回放）
            gw_note = ""
            if CFG.get("auto_gateway"):
                threading.Thread(target=self._gateway_when_ready, daemon=True).start()
                gw_note = "网关将在引擎就绪后自动拉起（约 2-3 分钟）"
            self._watch_engine(proc, ACTIVE)
            messagebox.showinfo("启动引擎",
                                "已启动，PID=" + str(proc.pid) + "\n日志：" + str(CFG["console_log"])
                                + ("\n" + gw_note if gw_note else ""))
        except Exception as e:
            messagebox.showerror("启动引擎", f"启动失败：{e}")

    def _purge_disk_kv_cache(self):
        """删除各模型件的 KV 磁盘缓存目录（engine 侧 --disk-kv-path 指向的根，及包内可能的残留）。
        返回 (释放 GiB, 删除的目录) 或 None。仅在引擎未运行时调用。"""
        roots = set()
        # 1) 从当前配置的 extra_args 解析 --disk-kv-path（若用户重新开启磁盘层）
        import shlex as _shlex
        try:
            for a in _shlex.split(str(CFG.get("extra_args") or "")):
                if a.startswith("D:") or a.startswith("d:"):
                    if "kv" in a.lower() or "cache" in a.lower():
                        roots.add(Path(a))
        except Exception:
            pass
        # 2) 项目内约定位置（历史目录名）
        roots.add(ROOT / "kv-disk-tier")
        total = 0.0
        removed = []
        for d in roots:
            if not d.exists():
                continue
            try:
                size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                if size > 0:
                    total += size / (1024 ** 3)
                import shutil
                shutil.rmtree(d, ignore_errors=True)
                removed.append(str(d))
            except Exception:
                continue
        return (total, "；".join(removed)) if removed else None

    def _watch_engine(self, proc, cfg_name):
        """引擎早退检测：从未就绪就退出（多为显存拒启）→ 询问是否切备用档重启。"""
        def run():
            try:
                code = proc.wait()
            except Exception:
                return
            ready = False
            try:
                with urlrequest.urlopen(
                        "http://" + str(CFG["host"]) + ":" + str(CFG["port"]) + "/v1/models",
                        timeout=1.0) as resp:
                    ready = (resp.status == 200)
            except Exception:
                pass
            if ready:
                return
            fallback = None
            if cfg_name == "j27b-mtp":
                fallback = "j27b-stable"
            elif cfg_name == "j27b-stable":
                fallback = "j27b-mtp"
            tip = "引擎已退出（exit=" + str(code) + "，多为显存不足拒启）。日志：" + str(CFG["console_log"])
            if fallback and fallback in list_configs():
                tip = tip + "\n\n是否改用「" + fallback + "」档重新启动？"
                if messagebox.askyesno("引擎退出", tip):
                    try:
                        self._activate(fallback)
                        self.after(0, self.on_start)
                    except Exception:
                        pass
                return
            messagebox.showwarning("引擎退出", tip)
        threading.Thread(target=run, daemon=True).start()

    def _gateway_when_ready(self):
        """等引擎 /v1/models 就绪（权重加载约 2.5 分钟）再拉网关。"""
        host, port = str(CFG["host"]), int(CFG["port"])
        for _ in range(72):                      # 5s x 72 = 6 分钟上限
            try:
                with urlrequest.urlopen("http://" + host + ":" + str(port) + "/v1/models",
                                        timeout=1.5) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                pass
            time.sleep(5)
        self._start_gateway()

    def _start_gateway(self):
        try:
            gw_py, gw_pyexe = gateway_paths()
            if not gw_py.exists():
                return "网关未启动：找不到 " + str(gw_py)
            port = int(CFG.get("gateway_port", 8081))
            if port_open("127.0.0.1", port):
                return "网关已在运行（端口 " + str(port) + "）"
            log_dir = engine_pkg_root() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            gw_log = open(log_dir / "gateway-monitor.log", "ab", buffering=0)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            subprocess.Popen(gateway_argv(), cwd=str(gw_py.parent),
                             stdout=gw_log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=flags)
            gw_log.close()
            return "网关已拉起：http://127.0.0.1:" + str(port) + "/v1"
        except Exception as e:
            return "网关启动失败：" + str(e)

    def on_stop(self):
        proc = st_get("engine_proc")
        procs = find_engine_procs()
        if not procs and not proc:
            messagebox.showinfo("停止引擎", "未发现运行中的引擎。")
            return
        if not messagebox.askyesno("停止引擎", "确定要停止引擎吗？"):
            return
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass
        st_set("engine_proc", None)
        # 联动停网关（按端口找监听进程）
        gw_port = int(CFG.get("gateway_port", 8081))
        try:
            if psutil:
                for c in psutil.net_connections(kind="tcp"):
                    if (c.laddr and c.laddr.port == gw_port
                            and c.status == "LISTEN" and c.pid):
                        psutil.Process(int(c.pid)).terminate()
        except Exception:
            pass

    def on_rescan(self):
        st_set("jsonl_offset", 0)
        st_set("console_offset", 0)
        # 重新回读 jsonl 前先清空，避免同一批 tick 被重复计入
        with LOCK:
            STATE["ticks"].clear()
            STATE["requests"].clear()
            STATE["req_done"] = 0
            STATE["req_fail"] = 0
            STATE["cache_hit_reqs"] = 0
            STATE["log_lines"].clear()
            STATE["log_seq"] = 0
        self._tbl_last_seq = 0
        self.tbl.delete(*self.tbl.get_children())
        self.log_text.delete("1.0", "end")
        self._log_seen = 0
        self._refresh_probe()
        messagebox.showinfo("重新探测", "已重新探测引擎/模型与日志偏移。")

    def on_open_logs(self):
        d = Path(str(CFG["request_log"])).parent
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(d))          # noqa: 仅 Windows
        except Exception as e:
            messagebox.showerror("打开日志目录", str(e))

    def on_speed_test(self):
        threading.Thread(target=self._speed_test_worker, daemon=True).start()

    def _speed_test_worker(self):
        host, port = str(CFG["host"]), int(CFG["port"])
        prompt = build_long_speed_prompt(300)
        body = json.dumps({
            "model": CFG["model_id"],
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1000,
            "temperature": 0,
            # 数数字是纯续写，思考只会把输出额度吃光、正文变空
            "reasoning_effort": "none",
        }).encode("utf-8")
        url = f"http://{host}:{port}/v1/chat/completions"
        before = st_get("req_done") or 0
        # 预检：引擎没起就别发请求，避免只报一句看不懂的“积极拒绝”
        if not port_open(host, port):
            self._speed_print(
                f"[{now_hms()}] 引擎未在运行：{host}:{port} 端口关闭。\n"
                "  → 请先在「实时看板」点【启动引擎】，等“状态”变成“运行中”后再测速。\n"
                "  → 首次启动要加载模型，请耐心等待（几十秒到数分钟）。\n")
            return
        t0 = time.time()
        self._speed_print(f"[{now_hms()}] 发送请求 … (max_tokens=1000, temperature=0)\n")
        try:
            req = urlrequest.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
            with urlrequest.urlopen(req, timeout=600) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
            wall = time.time() - t0
            usage = payload.get("usage", {}) if isinstance(payload, dict) else {}
            self._speed_print(f"[{now_hms()}] 完成，HTTP 200，墙钟 {wall:.2f} s\n")
            self._speed_print(f"  prompt_tokens     {usage.get('prompt_tokens')}\n")
            self._speed_print(f"  completion_tokens {usage.get('completion_tokens')}\n")
            self._speed_print(f"  finish_reason     {(payload.get('choices') or [{}])[0].get('finish_reason')}\n")
            self._speed_print("  思考 token        "
                              f"{(usage.get('completion_tokens_details') or {}).get('reasoning_tokens', 0)}\n")
            self._print_engine_readings(before)
        except urlerror.URLError as e:
            self._speed_print(f"[{now_hms()}] 请求失败：{e}\n"
                              f"引擎是否在 {CFG['host']}:{CFG['port']} 运行？\n")
        except Exception as e:
            self._speed_print(f"[{now_hms()}] 出错：{e}\n")

    # ---- 超长上下文测速：同款“数数字”语料，只是前文拉长 ----
    def on_long_speed_test(self):
        threading.Thread(target=self._long_speed_test_worker, daemon=True).start()

    def _refresh_long_ctx_values(self):
        """下拉展开前刷新（只读缓存，不发网络请求，否则展开会卡）。"""
        vals = long_ctx_values(engine_max_context_cached())
        cur = self.long_ctx_choice.get()
        self.long_ctx_box.configure(values=vals)
        if cur.startswith(LONG_CTX_FOLLOW):      # 跟随档：把最新数值同步到选中项
            self.long_ctx_choice.set(
                next(v for v in vals if v.startswith(LONG_CTX_FOLLOW)))

    def _start_progress_reporter(self, host, total_tokens, stop):
        """测速请求在飞时，每 5 秒把引擎 /stats 的关键进度打一行（与实时看板同源）。"""
        stats_url = f"http://{host}:{int(CFG.get('stats_port') or 0)}/stats"

        def run():
            last = None
            while not stop.wait(5.0):
                try:
                    j = http_get_json(stats_url, timeout=2.0)
                except Exception:
                    continue
                k = j.get("counters") or {}
                cc = j.get("context_cache") or {}
                occ = j.get("occupancy") or {}
                cap = j.get("capacity") or {}
                done = int(k.get("computed_prefill_tokens") or 0)
                pct = min(100.0, done * 100.0 / total_tokens) if total_tokens else 0.0
                now = time.time()
                rate_s, eta_s = "   --  ", ""
                if last and now > last[1] and done > last[0]:
                    rate = (done - last[0]) / (now - last[1])
                    rate_s = f"{rate:6.1f}"
                    if total_tokens > done:
                        eta_s = f"  ETA {fmt_duration((total_tokens - done) / rate)}"
                last = (done, now)
                host_b = (occ.get("host_kv_bytes") or 0) / (1024 ** 3)
                host_c = (cap.get("host_kv_bytes") or 0) / (1024 ** 3)
                self._speed_print(
                    f"    [{now_hms()}] prefill {done:,}/{total_tokens:,}（估） "
                    f"{bar(pct)} {pct:5.1f}%  {rate_s} tok/s{eta_s}\n"
                    f"              设备池 {occ.get('device_main_kv_pages')}/"
                    f"{cap.get('kv_capacity_pages')} 页  "
                    f"主机池 {host_b:.2f}/{host_c:.2f} GiB  "
                    f"前沿 {((cc.get('last_selection') or {}).get('frontier_tokens'))}  "
                    f"换出 {((cc.get('pressure') or {}).get('spill_pages'))}\n")

        threading.Thread(target=run, daemon=True).start()

    def _long_speed_test_worker(self):
        host, port = str(CFG["host"]), int(CFG["port"])
        if not port_open(host, port):
            self._speed_print(
                f"[{now_hms()}] 引擎未在运行：{host}:{port} 端口关闭。\n"
                "  → 请先在「实时看板」点【启动引擎】，等“状态”变成“运行中”后再测速。\n")
            return
        label = self.long_ctx_choice.get()
        # 用引擎自己的上限（/props 的 n_ctx），而不是监控里的配置 —— 两者可能不一致
        max_ctx = engine_max_context(host, port)
        want = LONG_CTX_PRESETS.get(label)
        if want is None:
            want = max_ctx
        # 引擎按“题面 + 输出”合计算上限，故先扣 max_tokens，再留 10% 估算余量
        budget = int(min(want, max_ctx) * LONG_CTX_SAFETY) - LONG_CTX_MAX_OUT
        n = long_prompt_numbers(budget)
        est = estimate_counting_tokens(n)
        if est > budget:                       # 上限太小时兜底
            self._speed_print(f"\n[{now_hms()}] 引擎上限 {max_ctx:,} token 太小，"
                              f"装不下最短测速语料（需 ≈{estimate_counting_tokens(300):,}）；"
                              "请调大 --max-context 后重启引擎。\n")
            return
        self._speed_print(f"\n[{now_hms()}] 超长上下文测速 · 档位「{label}」\n"
                          f"  引擎上限        {max_ctx:,} token\n"
                          f"  本次题面预算    {budget:,} token"
                          f"（上限 ×90% − {LONG_CTX_MAX_OUT} 输出）\n"
                          f"  拼接语料 …（1..{n}，估计 ≈{est:,} token）\n")
        prompt = build_long_speed_prompt(n)
        body = json.dumps({
            "model": CFG["model_id"],
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": LONG_CTX_MAX_OUT,
            "temperature": 0,
            # 数数字是纯续写：开了思考会把输出额度吃光，正文变空、无法判定接数
            "reasoning_effort": "none",
        }).encode("utf-8")
        url = f"http://{host}:{port}/v1/chat/completions"
        before = st_get("req_done") or 0
        t0 = time.time()
        self._speed_print(f"[{now_hms()}] 发送请求 … (max_tokens={LONG_CTX_MAX_OUT}, "
                          "temperature=0；冷预填可能很久)\n"
                          "  进度取自引擎 /stats（与实时看板同源），每 5 秒一行：\n")
        stop = threading.Event()
        self._start_progress_reporter(host, est, stop)
        try:
            req = urlrequest.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
            with urlrequest.urlopen(req, timeout=3600) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
            wall = time.time() - t0
            usage = payload.get("usage", {}) if isinstance(payload, dict) else {}
            choice = (payload.get("choices") or [{}])[0]
            finish = choice.get("finish_reason")
            msg = choice.get("message") or {}
            content = msg.get("content") or "" if isinstance(msg, dict) else ""
            think = (msg.get("reasoning_content") or "") if isinstance(msg, dict) else ""
            think_n = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
            self._speed_print(f"[{now_hms()}] 完成，HTTP 200，墙钟 {wall:.2f} s\n")
            self._speed_print(f"  prompt_tokens     {usage.get('prompt_tokens')}\n")
            self._speed_print(f"  completion_tokens {usage.get('completion_tokens')}\n")
            self._speed_print(f"  finish_reason     {finish}\n")
            self._speed_print(f"  思考 token        {think_n}（应为 0；非 0 = 输出额度被思考吃光）\n")
            if finish == "length" and not content.strip():
                why = "输出额度被思考吃光（reasoning_effort 没关）" if think.strip() \
                      else "回答被截断且为空"
                self._speed_print(f"  接数判定           无法判定（{why}）\n")
            else:
                verdict, note = counting_run_verdict(content, n + 1)
                self._speed_print(f"  接数判定           {verdict} —— {note}\n")
                self._speed_print(f"  回答开头           {content.strip()[:80]}\n")
            self._print_engine_readings(before)
        except urlerror.HTTPError as e:
            # 引擎明确拒绝（400 等）：把服务端给的原因原样打出来，别甩锅给传输层
            detail = ""
            try:
                obj = json.loads(e.read().decode("utf-8", "replace"))
                err = obj.get("error") if isinstance(obj, dict) else None
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("code") or "")
                elif err:
                    detail = str(err)
                if not detail:
                    detail = str(obj)[:300]
            except Exception:
                detail = ""
            self._speed_print(f"[{now_hms()}] 引擎拒绝：HTTP {e.code}"
                              + (f" —— {detail}\n" if detail else "\n")
                              + "  → 这是服务端的明确拒绝，不是传输层断开。\n"
                              + f"  → 若为 context length exceeded：题面太大。"
                                f"引擎上限 {max_ctx:,}，本次估计 {est:,}，"
                                "可换更小档位或调大 --max-context。\n")
        except urlerror.URLError as e:
            self._speed_print(f"[{now_hms()}] 请求失败：{e}\n"
                              "  → 超长冷预填可能被传输层断开（引擎通常仍在跑；"
                              "看引擎控制台日志确认，别误判为崩溃）。\n")
        except Exception as e:
            self._speed_print(f"[{now_hms()}] 出错：{e}\n")
        finally:
            stop.set()          # 请求结束，停掉进度轮询

    def _print_engine_readings(self, before):
        """等尾部线程拉到 jsonl 末尾，打印权威读数（短测 / 长测共用）。"""
        time.sleep(1.5)
        reqs = list(st_get("requests") or [])
        rec = reqs[-1] if reqs else None
        if rec and (st_get("req_done") or 0) > before:
            self._speed_print("\n引擎 jsonl 权威读数（与会话控制台同源）：\n")
            self._speed_print(f"  request#          {rec.get('request_id')}\n")
            self._speed_print(f"  prefill_tokens    {rec.get('prompt')}\n")
            self._speed_print(f"  output            {rec.get('completion')}\n")
            self._speed_print(f"  finish_reason     {rec.get('finish')}\n")
            if rec.get("cache") is not None:
                self._speed_print(f"  前缓命中          {rec.get('cache')} tok\n")
            if rec.get("ttft") is not None:
                self._speed_print(f"  TTFT              {fmt_duration(rec['ttft'])}"
                                  f"（{rec['ttft']:.1f} s）\n")
            if rec.get("elapsed") is not None:
                self._speed_print(f"  total             {rec['elapsed']:.2f} s\n")
            if rec.get("prefill_tps"):
                self._speed_print(f"  prefill           {rec['prefill_tps']:.1f} tok/s\n")
            if rec.get("decode_tps"):
                self._speed_print(f"  decode            {rec['decode_tps']:.1f} tok/s\n")
            if rec.get("accepted") is not None and rec.get("drafted"):
                self._speed_print(f"  推测接受          {rec['accepted']:.0f}/{rec['drafted']:.0f} "
                                  f"({rec['accepted'] / rec['drafted'] * 100:.1f}%)\n")
        else:
            self._speed_print("\n（未在 jsonl 中捕获到 request_done 记录；请确认引擎以 "
                              "--request-log-jsonl 启动，且日志目录可写）\n")

    def _speed_print(self, s):
        def do():
            self.speed_text.configure(state="normal")
            self.speed_text.insert("end", s)
            self.speed_text.see("end")
            self.speed_text.configure(state="disabled")
        self.after(0, do)

    # ---------------- 刷新循环 ----------------
    def _refresh_probe(self):
        exe, model = Path(str(CFG["engine_exe"])), resolve_model_path(CFG["model"])
        self.vals["probe_engine"].configure(
            text=f"{exe}  {'（存在）' if exe.exists() else '（缺失！）'}")
        self.vals["probe_model"].configure(
            text=f"{model.name}  {'（存在）' if model.exists() else '（缺失！）'}"
                 f"   库内可选：{' / '.join(n[:-7] for n in list_library_models()) or '（空）'}")
        if hasattr(self, "lbl_log_path"):
            self.lbl_log_path.configure(text=f"引擎控制台日志：{CFG['console_log']}")
        if hasattr(self, "lbl_speed_addr"):
            self.lbl_speed_addr.configure(
                text=f"  地址 {CFG['host']}:{CFG['port']} · model={CFG['model_id']}")
        if hasattr(self, "api_text"):
            self._refresh_api_text()

    def _refresh(self):
        try:
            self._refresh_gpu()
            self._refresh_sys()
            self._refresh_engine()
            self._refresh_throughput()
        except Exception as e:
            st_set("last_error", f"refresh: {e}")
        self.after(REFRESH_MS, self._refresh)

    def _refresh_gpu(self):
        g = st_get("gpu") or {}
        v = self.vals
        if not g.get("ok"):
            v["gpu_name"].configure(text="nvidia-smi 不可用")
            for k in ("gpu_util", "gpu_mem", "gpu_temp", "gpu_pow"):
                v[k].configure(text="")
            return
        v["gpu_name"].configure(text=g.get("name") or "n/a")
        util = g.get("util")
        v["gpu_util"].configure(text=f"{bar(util)} {util:.1f}%" if util is not None else bar(None))
        mu, mt = g.get("mem_used"), g.get("mem_total")
        pct = (mu / mt * 100) if (mu is not None and mt) else None
        v["gpu_mem"].configure(
            text=f"{bar(pct)} {pct:5.1f}%  ({mu/1024**2:.0f}/{mt/1024**2:.0f} MiB)"
            if pct is not None else "")
        v["gpu_temp"].configure(text=f"{g.get('temp'):.0f}" if g.get("temp") is not None else "n/a")
        pw, pl = g.get("power"), g.get("power_limit")
        v["gpu_pow"].configure(
            text=f"{pw:.1f} W / {pl:.0f}" if pw is not None and pl is not None
            else (f"{pw:.1f} W" if pw is not None else "n/a"))

    def _refresh_sys(self):
        s = st_get("sys") or {}
        v = self.vals
        v["cpu_name"].configure(text=s.get("cpu_name") or "n/a")
        ct = s.get("cpu_total")
        v["cpu_total"].configure(text=f"{bar(ct)} {ct:5.1f}%" if ct is not None else bar(None))
        cores = s.get("cores") or []
        v["cpu_cores"].configure(text=" ".join(f"{c:.0f}%" for c in cores[:16]) or "n/a")
        f = s.get("freq")
        v["cpu_freq"].configure(text=f"{f:.0f}" if f else "n/a")
        used, total, mp = s.get("mem_used"), s.get("mem_total"), s.get("mem_pct")
        v["mem"].configure(
            text=f"{bar(mp)} {mp:5.1f}%  {used/1024**3:.1f} / {total/1024**3:.1f} GiB"
            if mp is not None else "")
        v["cpu_temp"].configure(text="n/a（主板不暴露）")
        v["cpu_pow"].configure(text="n/a")

    def _refresh_engine(self):
        e = st_get("engine") or {}
        v = self.vals
        online = st_get("online")
        if e.get("running"):
            state = "运行中" if online else "运行中（stats 未通）"
        else:
            state = "未运行" if not online else "外部实例（非本程序启动）"
        v["eng_state"].configure(text=state)
        v["eng_pid"].configure(text=str(e.get("pid")) if e.get("pid") else "—")
        v["eng_rss"].configure(text=mib(e.get("rss")))
        v["eng_cpu"].configure(text=f"{e['cpu_time']:.1f} s" if e.get("cpu_time") else "—")
        v["eng_uptime"].configure(text=fmt_duration(e.get("uptime")))
        v["eng_port"].configure(
            text=f"{CFG['port']}: {'LISTEN' if e.get('port_open') else '—'}")
        inst = e.get("instances") or 0
        v["eng_inst"].configure(text=str(inst) if inst else "0")
        self.lbl_eng_note.configure(text=">1 就是双绑，所有读数都会失真" if inst > 1 else "")

    def _refresh_throughput(self):
        v = self.vals
        v["thr_cfg"].configure(
            text=(f"ctx {CFG['max_context']} / kv {CFG['kv_dtype']} / "
                  f"spec {CFG['spec'] or 'off'} d{CFG['draft_tokens']}"))
        ticks = list(st_get("ticks") or [])
        # 空窗（无请求）那几拍 prefill/decode 为 0，不计入中位数
        vals_p = [t["prefill"] for t in ticks[-MEDIAN_WINDOW:] if (t.get("prefill") or 0) > 0]
        vals_d = [t["decode"] for t in ticks[-MEDIAN_WINDOW:] if (t.get("decode") or 0) > 0]
        mp = statistics.median(vals_p) if vals_p else None
        md = statistics.median(vals_d) if vals_d else None
        v["thr_median"].configure(
            text=f"decode {md:.1f} t/s / prefill {mp:.1f} t/s" if md is not None
            else "（等待 jsonl tick…）")
        done = st_get("req_done") or 0
        total = done + (st_get("req_fail") or 0)
        hit = st_get("cache_hit_reqs") or 0
        v["thr_cache"].configure(
            text=f"见日志页（请求 {total} 条）" + (f"，命中 {hit} 条" if total else ""))
        v["thr_reqs"].configure(text=f"完成 {done} / 失败 {st_get('req_fail') or 0}")

        # 表格：只插入新增 tick（最新在最上），并限制总行数
        # 注意：上下文前沿对的是「逻辑上下文」--max-context，不是设备池 --kv-capacity
        max_ctx = _num(CFG.get("max_context"))
        kv_cap = _num(CFG.get("kv_capacity"))
        kv_pages_max = (kv_cap / PAGE_TOKENS) if kv_cap else None
        host_mib_max = _num(CFG.get("host_kv_mib"))
        new = [t for t in ticks if (t.get("seq") or 0) > self._tbl_last_seq]
        for t in new:                      # ticks 为时间正序，逐个插到顶部 => 最新在最上
            ctx = t.get("ctx")
            if ctx is None:
                ctx_s = "—"
            elif max_ctx:
                ctx_s = f"{int(ctx)} / {int(max_ctx)} ({100.0 * ctx / max_ctx:.0f}%)"
            else:
                ctx_s = str(int(ctx))
            pg = t.get("kv_pages")
            kv_s = ("—" if pg is None else
                    (f"{int(pg)} / {int(kv_pages_max)} 页" if kv_pages_max else f"{int(pg)} 页"))
            hb = t.get("host_bytes")
            if hb is None:
                h_s = "—"
            else:
                h_mib = hb / 1048576.0
                h_s = (f"{h_mib:.0f} / {host_mib_max:.0f} MiB" if host_mib_max
                       else f"{h_mib:.0f} MiB")
            self.tbl.insert("", 0, values=(
                t.get("ts", ""),
                f"{t['prefill']:.1f}" if t.get("prefill") is not None else "—",
                f"{t['decode']:.1f}" if t.get("decode") is not None else "—",
                ctx_s, kv_s, h_s,
                f"{t.get('running', 0)} / {t.get('prefilling', 0)}",
            ))
        if new:
            self._tbl_last_seq = max(t["seq"] for t in new)
            kids = self.tbl.get_children()
            for k in kids[TABLE_MAX:]:      # 超出上限的旧行从底部删掉
                self.tbl.delete(k)

    def _refresh_slow(self):
        try:
            self._refresh_probe()
            self._refresh_log()
        except Exception as e:
            st_set("last_error", f"refresh_slow: {e}")
        finally:
            self.after(1500, self._refresh_slow)

    def _refresh_log(self):
        """按单调序号渲染日志增量：与文本框行数解耦，避免被 deque 上限卡死。"""
        total = int(st_get("log_seq") or 0)
        seen = getattr(self, "_log_seen", 0)
        if total <= seen:
            return
        buf = list(st_get("log_lines") or [])
        n = total - seen
        new_lines = buf[-n:] if n <= len(buf) else buf   # 缓冲不够时只渲染还能拿到的
        if new_lines:
            self.log_text.insert("end", "\n".join(new_lines) + "\n")
            over = int(self.log_text.index("end-1c").split(".")[0]) - LOG_VIEW_MAX
            if over > 0:                                  # 限制文本框体积，超出从顶部裁掉
                self.log_text.delete("1.0", f"{over + 1}.0")
            self.log_text.see("end")
        self._log_seen = total


# ============================================================================
def main():
    load_config()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    threads = [
        threading.Thread(target=gpu_poller, daemon=True),
        threading.Thread(target=sys_poller, daemon=True),
        threading.Thread(target=engine_poller, daemon=True),
        threading.Thread(target=stats_poller, daemon=True),
        threading.Thread(target=jsonl_poller, daemon=True),
        threading.Thread(target=console_poller_real, daemon=True),
    ]
    for t in threads:
        t.start()
    App().mainloop()


if __name__ == "__main__":
    main()
