# -*- coding: utf-8 -*-
"""模拟引擎：分配 5.5 GiB 显存后，观察 cudaMemGetInfo 的可用量变化。
用于验证 WDDM 下“权重占用后可用显存归零”的假设。"""
import ctypes
from pathlib import Path

RT = Path(r"D:\agent\3.8_27b\infer-27b-kv-stream-3arch-20261019-r3\ninfer-27b-kv-stream-3arch-20261019\runtime")
cudart = ctypes.WinDLL(str(RT / "cudart64_13.dll"))

def meminfo(tag):
    free, total = ctypes.c_size_t(), ctypes.c_size_t()
    rc = cudart.cudaMemGetInfo(ctypes.byref(free), ctypes.byref(total))
    print(f"{tag}: rc={rc} free={free.value/1048576:.1f} MiB total={total.value/1048576:.1f} MiB")
    return free.value, total.value

cudart.cudaSetDevice(0)
meminfo("初始")

# 逐级分配，观察可用量
ptrs = []
step = 1024 * 1024 * 1024  # 1 GiB
for i in range(1, 7):
    p = ctypes.c_void_p()
    rc = cudart.cudaMalloc(ctypes.byref(p), ctypes.c_size_t(step))
    if rc != 0:
        print(f"cudaMalloc 第 {i} GiB 失败 rc={rc}")
        break
    ptrs.append(p)
    meminfo(f"分配 {i} GiB 后")

for p in ptrs:
    cudart.cudaFree(p)
meminfo("全部释放后")
