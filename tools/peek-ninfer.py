# -*- coding: utf-8 -*-
"""读取 .ninfer 制件头部 JSON 元数据并对比三件差异"""
import re, json, sys
from pathlib import Path

def meta(fn):
    with open(fn, 'rb') as f:
        head = f.read(262144)
    m = re.search(rb'\{"components"', head)
    if not m:
        return None
    blob = head[m.start():]
    depth = 0
    end = None
    instr = False
    esc = False
    for i in range(len(blob)):
        c = chr(blob[i])
        if esc:
            esc = False
            continue
        if c == '\\':
            esc = True
            continue
        if c == '"':
            instr = not instr
            continue
        if instr:
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end is None:
        return None
    try:
        return json.loads(blob[:end].decode('utf-8', 'strict'))
    except Exception as e:
        return {"_err": str(e)}

for fn in (r"models/models/bonsai2_27b_ternary_ptq1_native_mtp.ninfer",
           r"models/models/heretic-27b-ptq1-mtponly.ninfer",
           r"models/models/bonsai2_27b_ptq1_native_mtp_vision.ninfer"):
    print("=" * 20, fn)
    with open(fn, 'rb') as f:
        head = f.read(262144)
    m = re.search(rb'\{"components"', head)
    if not m:
        print("  未找到 JSON 起始")
        continue
    blob = head[m.start():m.start() + 3500]
    txt = ''.join(chr(b) if 32 <= b < 127 or b > 0x2e80 else '.' for b in blob)
    print(txt)
    print()
