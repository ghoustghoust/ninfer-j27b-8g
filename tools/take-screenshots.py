# -*- coding: utf-8 -*-
"""驱动 ninfer-monitor 截图：PrintWindow 直抓窗口内容（不抢前台、不干扰用户）。"""
import ctypes, time, importlib.util, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent / "screenshots"
OUT.mkdir(exist_ok=True)

spec = importlib.util.spec_from_file_location("nm", ROOT.parent / "ninfer-monitor.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

def shot_window(hwnd, path):
    """PrintWindow 抓窗口客户区（PW_RENDERFULLCONTENT=2，Win8.1+ 支持合成窗口）。"""
    class RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                    ("r", ctypes.c_long), ("b", ctypes.c_long)]
    rect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.r - rect.l, rect.b - rect.t
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    ok = user32.PrintWindow(hwnd, mem, 2)
    from PIL import Image
    # 用 GetDIBits 取真实位图数据
    class BMIH(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                    ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                    ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                    ("biYPelsPerMeter", ctypes.c_int32),
                    ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]
    bmi = BMIH(ctypes.sizeof(BMIH), w, -h, 1, 32, 0, w * h * 4)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0)
    img = Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1)
    img.save(path)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    print("saved", Path(path).name, (w, h), "printwindow_ok=", bool(ok))

app = m.App()
m.load_config()
import threading
for t in [threading.Thread(target=m.gpu_poller, daemon=True),
          threading.Thread(target=m.sys_poller, daemon=True),
          threading.Thread(target=m.engine_poller, daemon=True),
          threading.Thread(target=m.stats_poller, daemon=True),
          threading.Thread(target=m.jsonl_poller, daemon=True),
          threading.Thread(target=m.console_poller_real, daemon=True)]:
    t.start()
app.geometry("1280x900+60+40")
app.update_idletasks()
app.update()
time.sleep(8)   # 等 gpu/sys 轮询完成

def find_hwnd():
    return user32.FindWindowW(None, app.title())

try:
    hwnd = find_hwnd()
    if not hwnd:
        print("window not found"); sys.exit(1)
    shot_window(hwnd, OUT / "1-dashboard.png")
    app.nb.select(app.tab_param)
    app.update_idletasks(); app.update()
    time.sleep(1.0)
    shot_window(hwnd, OUT / "2-param.png")
    app.nb.select(app.tab_speed)
    app.update_idletasks(); app.update()
    time.sleep(1.0)
    shot_window(hwnd, OUT / "3-speed.png")
finally:
    app.destroy()
print("done")
