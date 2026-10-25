# -*- coding: utf-8 -*-
"""鹈鹕测试：Generate an SVG of a pelican riding a bicycle
用法: python pelican-test.py <档位标签> <effort>
走网关 8081（与 DSH 同链路），结果追加 logs/pelican-results.jsonl
"""
import json, sys, time, re
from pathlib import Path
from urllib import request as urlrequest

TAG = sys.argv[1] if len(sys.argv) > 1 else "unknown"
EFFORT = sys.argv[2] if len(sys.argv) > 2 else "medium"
MAXTOK = int(sys.argv[3]) if len(sys.argv) > 3 else 16384
OUT = Path(__file__).resolve().parent.parent / "logs" / "pelican-results.jsonl"

TASK = ("Generate an SVG of a pelican riding a bicycle. "
        "The pelican should look like a pelican, the bicycle like a bicycle, "
        "and the legs should correctly pedal. Output the complete SVG code only.")

body = {
    "model": "j27b",
    "messages": [{"role": "user", "content": TASK}],
    "max_tokens": MAXTOK,
    "stream": False,
    "reasoning_effort": EFFORT,
}
req = urlrequest.Request("http://127.0.0.1:8081/v1/chat/completions",
                         data=json.dumps(body).encode(),
                         headers={"Content-Type": "application/json"})
t0 = time.time()
try:
    r = json.load(urlrequest.urlopen(req, timeout=3600))
except Exception as e:
    rec = {"tag": TAG, "effort": EFFORT, "max_tokens": MAXTOK, "error": f"{type(e).__name__}: {e}",
           "wall_s": round(time.time() - t0, 1)}
    OUT.parent.mkdir(exist_ok=True)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False))
    sys.exit(1)

wall = round(time.time() - t0, 1)
t = r.get("timings", {})
u = r.get("usage", {})
content = (r.get("choices") or [{}])[0].get("message", {}).get("content") or ""
finish = (r.get("choices") or [{}])[0].get("finish_reason")

# SVG 结构校验
svg_open = len(re.findall(r"<svg\b", content))
svg_close = len(re.findall(r"</svg>", content))
has_wheel = bool(re.search(r"<circle", content))
has_animate = bool(re.search(r"<animate|<animateTransform|CSS|@keyframes|animation", content))
n_elements = len(re.findall(r"<(path|circle|rect|ellipse|polygon|line|g)\b", content))

rec = {
    "tag": TAG, "effort": EFFORT, "max_tokens": MAXTOK,
    "wall_s": wall,
    "ttft_ms": round(t.get("prompt_ms", 0)),
    "decode_tps": round(t.get("predicted_per_second", 0), 1),
    "prompt_n": t.get("prompt_n"), "output_n": u.get("completion_tokens"),
    "reasoning_n": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
    "finish": finish,
    "content_len": len(content),
    "svg": {"open": svg_open, "close": svg_close, "wheels": has_wheel,
            "animation": has_animate, "elements": n_elements},
}
OUT.parent.mkdir(exist_ok=True)
with open(OUT, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
# 落盘完整产物（人工看图用）
svg_file = Path(__file__).resolve().parent.parent / "logs" / f"pelican-{TAG}-{EFFORT}.svg.txt"
svg_file.write_text(content, encoding="utf-8")
print(json.dumps(rec, ensure_ascii=False))
