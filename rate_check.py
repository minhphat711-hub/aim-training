#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
rate_check.py — RATE-CHECKER chuột 1kHz ĐỘC LẬP (pure user-mode Win32, ctypes).

MỤC ĐÍCH (tại sao tồn tại):
  Để Phát TỰ verify polling-rate chuột trong 10 giây mà KHÔNG cần tin nhãn "1000 Hz"
  của bất kỳ tool nào (MouseTester "Update time per report", hộp chuột, driver...).
  Tool này đếm THẲNG số WM_INPUT event tới trong cửa-sổ thời-gian và đo dt giữa các
  event bằng QueryPerformanceCounter (đồng-hồ cao-phân-giải của Windows) → suy ra Hz
  hiệu-dụng THẬT lúc tay đang di chuyển.

CƠ CHẾ (đọc kỹ — không có phép màu):
  - Đăng-ký raw-input cho GENERIC MOUSE (usUsagePage=0x01, usUsage=0x02) bằng
    RegisterRawInputDevices, cờ RIDEV_INPUTSINK để nhận cả khi cửa-sổ không focus.
  - Mở một message-only window (HWND_MESSAGE) — không hiện gì trên màn hình.
  - Bơm message-pump (GetMessage/TranslateMessage/DispatchMessage). Mỗi WM_INPUT:
    gọi GetRawInputData, LỌC chỉ event chuột có cờ MOVE thật (dx!=0 hoặc dy!=0), lấy
    timestamp = QueryPerformanceCounter tại lúc xử-lý event.
  - Sau N giây → dừng, in tổng event · event/s · histogram dt (p50/p90/max · %dt≤1.5ms)
    · verdict "~NNNN Hz — 1kHz ĐẠT/KHÔNG".

CHỈ ĐỌC INPUT — an-toàn (đọc kỹ):
  - Đây là passive raw-input READER hạng-user (cùng hạng OBS/Discord/MouseTester đọc input).
  - KHÔNG hook game, KHÔNG cài driver, KHÔNG kernel, KHÔNG inject, KHÔNG chặn/nuốt event
    (không dùng RIDEV_NOLEGACY nên chuột vẫn hoạt-động bình-thường), KHÔNG ghi log ra file
    trừ khi bảo. Chỉ RegisterRawInputDevices + GetRawInputData như tài-liệu Microsoft.
  - RỦI RO VANGUARD: cùng hạng THẤP như MouseTester đường A. VẪN theo
    luật CHỈ-DM: đừng chạy tool này song-song lúc ranked; đây là verify-rate làm ngoài game.

CÁCH ĐỌC KẾT QUẢ (đừng đọc sai):
  - "event/s" = event chuột-MOVE nhận trong toàn cửa-sổ / số giây. Nếu quơ chuột LIÊN-TỤC
    suốt N giây, con số này ≈ polling-rate. Nếu có lúc DỪNG tay (chuột không gửi event khi
    đứng yên) → event/s bị KÉO XUỐNG dưới rate thật. Vì vậy verdict CHÍNH lấy từ dt-p50 lúc
    ĐANG di-chuyển, KHÔNG chỉ từ event/s trung-bình.
  - dt-p50 (median gap giữa 2 event liên-tiếp lúc di-chuyển): 1000Hz→~1.0ms · 500Hz→~2.0ms
    · 4000Hz→~0.25ms · 8000Hz→~0.125ms. Đây là số ĐÁNG TIN nhất cho polling-rate.
  - "%dt≤1.5ms": tỉ-lệ khoảng-cách event ≤1.5ms → 1kHz-hay-cao thì cao (≳90% lúc di đều).
  - verdict Hz = round(1000 / dt_p50_ms). "1kHz ĐẠT" nếu Hz hiệu-dụng ≳ 900 (ngưỡng mềm
    để chịu jitter), "KHÔNG" nếu thấp hơn rõ (vd ~500).

CLI:
  --seconds 10   số giây đo (mặc định 10). Trong lúc chạy: quơ chuột ĐỀU, liên-tục.
  --selftest     chạy 2s tự-kiểm (đăng-ký raw-input OK, message-pump không crash) — dùng
                 khi KHÔNG ai quơ chuột (chạy tự-động); in "0 event ... bình thường".
  --min-hz 900   ngưỡng verdict ĐẠT (mặc định 900).
  --help         in trợ-giúp.

CHỈ CHẠY WINDOWS (ctypes user32/kernel32). Prefix khuyến nghị:
  $env:PYTHONUTF8=1; & "D:\\AIM\\.venv\\Scripts\\python.exe" tools\\rate_check.py --seconds 10

Nguồn API (Microsoft Learn): "Using Raw Input", RegisterRawInputDevices, GetRawInputData,
RAWINPUTDEVICE, RAWINPUTHEADER, RAWMOUSE/RAWINPUT, WM_INPUT, QueryPerformanceCounter,
QueryPerformanceFrequency, CreateWindowEx(HWND_MESSAGE), RegisterClass, GetMessage.
"""

import argparse
import ctypes
import sys
from ctypes import wintypes

# ─────────────────────────────────────────────────────────────────────────────
# Guard: chỉ Windows
# ─────────────────────────────────────────────────────────────────────────────
if sys.platform != "win32":
    sys.stderr.write("rate_check.py CHỈ chạy trên Windows (cần Win32 raw-input API).\n")
    sys.exit(2)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ─────────────────────────────────────────────────────────────────────────────
# Hằng số Win32
# ─────────────────────────────────────────────────────────────────────────────
WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WM_TIMER = 0x0113

RID_INPUT = 0x10000003
RIM_TYPEMOUSE = 0
RIDEV_INPUTSINK = 0x00000100  # nhận input cả khi cửa-sổ không foreground

HID_USAGE_PAGE_GENERIC = 0x01
HID_USAGE_GENERIC_MOUSE = 0x02

HWND_MESSAGE = wintypes.HWND(-3)

# RAWMOUSE.usButtonFlags — không dùng để verdict, chỉ tham khảo (không lọc theo nút)
# MOUSE_MOVE_RELATIVE = 0 (mặc định: dx/dy là tương-đối) — ta chỉ cần |dx|+|dy|>0

# ─────────────────────────────────────────────────────────────────────────────
# Cấu-trúc raw-input (khớp Microsoft Learn; dùng thủ-công vì ctypes không có sẵn)
# ─────────────────────────────────────────────────────────────────────────────
ULONG = wintypes.ULONG
USHORT = wintypes.USHORT
LONG = wintypes.LONG
DWORD = wintypes.DWORD
WORD = wintypes.WORD
UINT = wintypes.UINT
HANDLE = wintypes.HANDLE
LPARAM = wintypes.LPARAM
WPARAM = wintypes.WPARAM
HWND = wintypes.HWND
LRESULT = ctypes.c_ssize_t  # LRESULT rộng bằng pointer


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", USHORT),
        ("usUsage", USHORT),
        ("dwFlags", DWORD),
        ("hwndTarget", HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", DWORD),
        ("dwSize", DWORD),
        ("hDevice", HANDLE),
        ("wParam", WPARAM),
    ]


class _RAWMOUSE_BUTTONS(ctypes.Structure):
    _fields_ = [
        ("usButtonFlags", USHORT),
        ("usButtonData", USHORT),
    ]


class _RAWMOUSE_U(ctypes.Union):
    _fields_ = [
        ("ulButtons", ULONG),
        ("buttons", _RAWMOUSE_BUTTONS),
    ]


class RAWMOUSE(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("usFlags", USHORT),
        ("u", _RAWMOUSE_U),
        ("ulRawButtons", ULONG),
        ("lLastX", LONG),
        ("lLastY", LONG),
        ("ulExtraInformation", ULONG),
    ]


class _RAWINPUT_DATA(ctypes.Union):
    _fields_ = [
        ("mouse", RAWMOUSE),
        # keyboard/hid không cần — ta chỉ đăng-ký chuột
    ]


class RAWINPUT(ctypes.Structure):
    _fields_ = [
        ("header", RAWINPUTHEADER),
        ("data", _RAWINPUT_DATA),
    ]


class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Prototype hàm (khai đúng argtypes/restype để ctypes marshal chuẩn 64-bit)
# ─────────────────────────────────────────────────────────────────────────────
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)

user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
user32.RegisterClassW.restype = wintypes.ATOM

user32.CreateWindowExW.argtypes = [
    DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = HWND

user32.DefWindowProcW.argtypes = [HWND, UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT

user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), UINT, UINT]
user32.RegisterRawInputDevices.restype = wintypes.BOOL

user32.GetRawInputData.argtypes = [
    LPARAM, UINT, wintypes.LPVOID, ctypes.POINTER(UINT), UINT,
]
user32.GetRawInputData.restype = UINT

user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), HWND, UINT, UINT]
user32.GetMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL

user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT

user32.DestroyWindow.argtypes = [HWND]
user32.DestroyWindow.restype = wintypes.BOOL

user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None

user32.SetTimer.argtypes = [HWND, ctypes.c_void_p, UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_void_p

user32.KillTimer.argtypes = [HWND, ctypes.c_void_p]
user32.KillTimer.restype = wintypes.BOOL

kernel32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(wintypes.LARGE_INTEGER)]
kernel32.QueryPerformanceCounter.restype = wintypes.BOOL

kernel32.QueryPerformanceFrequency.argtypes = [ctypes.POINTER(wintypes.LARGE_INTEGER)]
kernel32.QueryPerformanceFrequency.restype = wintypes.BOOL

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


# ─────────────────────────────────────────────────────────────────────────────
# Đồng-hồ cao-phân-giải
# ─────────────────────────────────────────────────────────────────────────────
def qpc_now():
    v = wintypes.LARGE_INTEGER()
    kernel32.QueryPerformanceCounter(ctypes.byref(v))
    return v.value


def qpc_freq():
    v = wintypes.LARGE_INTEGER()
    kernel32.QueryPerformanceFrequency(ctypes.byref(v))
    return v.value


# ─────────────────────────────────────────────────────────────────────────────
# Percentile thuần-python (không cần numpy — giữ tool zero-dep)
# ─────────────────────────────────────────────────────────────────────────────
def percentile(sorted_vals, q):
    """q trong [0,1]; sorted_vals đã sort tăng dần; nội-suy tuyến-tính."""
    n = len(sorted_vals)
    if n == 0:
        return float("nan")
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


# ─────────────────────────────────────────────────────────────────────────────
# Collector — chạy message-pump, thu timestamp mỗi event MOVE
# ─────────────────────────────────────────────────────────────────────────────
class RateCollector:
    def __init__(self, seconds):
        self.seconds = seconds
        self.freq = qpc_freq()
        self.event_qpc = []       # timestamp QPC của mỗi event chuột-MOVE
        self.total_raw_events = 0  # mọi WM_INPUT chuột (kể cả nút-only, dx=dy=0)
        self.hwnd = None
        self.class_atom = None
        self._wndproc_ref = None   # GIỮ ref để GC không thu callback → crash
        self._start_qpc = None
        self._deadline_qpc = None
        self._timer_id = ctypes.c_void_p(1)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            self._on_wm_input(lparam)
            # WM_INPUT cần DefWindowProc để cleanup (theo tài-liệu MS)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        if msg == WM_TIMER:
            # tới hạn giờ → thoát pump
            if qpc_now() >= self._deadline_qpc:
                user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _on_wm_input(self, lparam):
        size = UINT(0)
        # gọi lần 1 để lấy kích-thước buffer
        res = user32.GetRawInputData(
            lparam, RID_INPUT, None, ctypes.byref(size),
            ctypes.sizeof(RAWINPUTHEADER),
        )
        if res != 0 or size.value == 0:
            return
        buf = ctypes.create_string_buffer(size.value)
        got = user32.GetRawInputData(
            lparam, RID_INPUT, buf, ctypes.byref(size),
            ctypes.sizeof(RAWINPUTHEADER),
        )
        if got == UINT(-1).value or got == 0:
            return
        ri = ctypes.cast(buf, ctypes.POINTER(RAWINPUT)).contents
        if ri.header.dwType != RIM_TYPEMOUSE:
            return
        self.total_raw_events += 1
        m = ri.data.mouse
        # Chỉ tính event MOVE thật (có dịch-chuyển). Nút-nhấn hoặc wheel với dx=dy=0
        # KHÔNG phản-ánh polling-rate di-chuyển → loại khỏi phép đo dt.
        if m.lLastX != 0 or m.lLastY != 0:
            self.event_qpc.append(qpc_now())

    def run(self):
        hinst = kernel32.GetModuleHandleW(None)
        class_name = "RateCheckMsgWin"

        self._wndproc_ref = WNDPROC(self._wndproc)

        wc = WNDCLASS()
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p)
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = class_name

        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            raise OSError(f"RegisterClassW thất bại (err={err})")
        self.class_atom = atom

        # message-only window: không hiện, chỉ nhận message
        hwnd = user32.CreateWindowExW(
            0, class_name, "ratecheck", 0, 0, 0, 0, 0,
            HWND_MESSAGE, None, hinst, None,
        )
        if not hwnd:
            err = ctypes.get_last_error()
            raise OSError(f"CreateWindowExW(HWND_MESSAGE) thất bại (err={err})")
        self.hwnd = hwnd

        # đăng-ký raw-input CHUỘT, INPUTSINK (nhận cả khi không focus)
        rid = RAWINPUTDEVICE(
            usUsagePage=HID_USAGE_PAGE_GENERIC,
            usUsage=HID_USAGE_GENERIC_MOUSE,
            dwFlags=RIDEV_INPUTSINK,
            hwndTarget=hwnd,
        )
        ok = user32.RegisterRawInputDevices(
            ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)
        )
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(f"RegisterRawInputDevices thất bại (err={err})")

        # mốc thời-gian + hạn
        self._start_qpc = qpc_now()
        self._deadline_qpc = self._start_qpc + int(self.seconds * self.freq)

        # timer poll mỗi ~50ms để kiểm hạn giờ (không busy-loop)
        user32.SetTimer(hwnd, self._timer_id, 50, None)

        # ── message pump ──
        msg = wintypes.MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0:      # WM_QUIT
                break
            if ret == -1:     # lỗi
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        # cleanup
        user32.KillTimer(hwnd, self._timer_id)
        # huỷ đăng-ký raw-input (RIDEV_REMOVE) — lịch-sự, giải-phóng
        try:
            rid_rm = RAWINPUTDEVICE(
                usUsagePage=HID_USAGE_PAGE_GENERIC,
                usUsage=HID_USAGE_GENERIC_MOUSE,
                dwFlags=0x00000001,  # RIDEV_REMOVE
                hwndTarget=None,
            )
            user32.RegisterRawInputDevices(
                ctypes.byref(rid_rm), 1, ctypes.sizeof(RAWINPUTDEVICE)
            )
        except Exception:
            pass
        user32.DestroyWindow(hwnd)

    # ── phân-tích + in ──
    def dt_ms_list(self):
        """Khoảng-cách (ms) giữa các event MOVE liên-tiếp."""
        ev = self.event_qpc
        if len(ev) < 2:
            return []
        f = self.freq
        out = []
        for i in range(1, len(ev)):
            dt = (ev[i] - ev[i - 1]) / f * 1000.0
            if dt >= 0:
                out.append(dt)
        return out

    def report(self, min_hz, selftest=False):
        n_move = len(self.event_qpc)
        secs = self.seconds
        ev_per_s = n_move / secs if secs > 0 else 0.0

        print("═" * 60)
        print(" rate_check.py — VERIFY POLLING-RATE CHUỘT (user-mode raw-input)")
        print("═" * 60)
        print(f"  Cửa-sổ đo          : {secs:.1f} giây")
        print(f"  WM_INPUT chuột tổng : {self.total_raw_events}")
        print(f"  Event MOVE (dx/dy≠0): {n_move}")
        print(f"  Event/s (Hz thô)    : {ev_per_s:.1f}")

        dts = self.dt_ms_list()

        # ── nhánh SELFTEST: chỉ cần xác-nhận đăng-ký + pump chạy, KHÔNG verdict Hz ──
        if selftest:
            print("─" * 60)
            if n_move == 0:
                print("  0 event (không ai di chuột — bình thường khi chạy tự động)")
            else:
                print(f"  {n_move} event nhận được (harness/nền có di chuột — vẫn OK)")
            print("  SELFTEST: đăng-ký raw-input OK · message-pump OK · không crash")
            print("═" * 60)
            return

        if n_move == 0:
            print("─" * 60)
            print("  0 event MOVE — KHÔNG quơ chuột trong cửa-sổ đo?")
            print("  → chạy lại và quơ chuột ĐỀU, LIÊN-TỤC suốt thời-gian đo.")
            print("═" * 60)
            return

        if len(dts) < 2:
            print("─" * 60)
            print("  Quá ít event để đo dt (cần di chuột LIÊN-TỤC). Chạy lại + quơ đều.")
            print("═" * 60)
            return

        dts_sorted = sorted(dts)
        p50 = percentile(dts_sorted, 0.50)
        p90 = percentile(dts_sorted, 0.90)
        dmax = dts_sorted[-1]
        dmin = dts_sorted[0]
        n_le_15 = sum(1 for d in dts if d <= 1.5)
        pct_le_15 = 100.0 * n_le_15 / len(dts)

        eff_hz = 1000.0 / p50 if p50 > 0 else float("inf")

        print("─" * 60)
        print("  HISTOGRAM dt giữa các event MOVE (ms):")
        print(f"    p50 (median) : {p50:.3f} ms")
        print(f"    p90          : {p90:.3f} ms")
        print(f"    min          : {dmin:.3f} ms")
        print(f"    max          : {dmax:.3f} ms")
        print(f"    %dt ≤ 1.5ms  : {pct_le_15:.1f}%  ({n_le_15}/{len(dts)})")
        print("─" * 60)
        print(f"  Hz hiệu-dụng (1000/p50): ~{eff_hz:.0f} Hz")
        verdict = "ĐẠT" if eff_hz >= min_hz else "KHÔNG"
        print("═" * 60)
        print(f"  VERDICT: ~{eff_hz:.0f} Hz — 1kHz {verdict}"
              f"  (ngưỡng ĐẠT ≥ {min_hz} Hz)")
        print("═" * 60)


# ─────────────────────────────────────────────────────────────────────────────
# main
# ─────────────────────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="rate_check.py",
        description=(
            "Rate-checker chuột 1kHz ĐỘC LẬP (pure user-mode Win32 raw-input, ctypes). "
            "Đếm WM_INPUT event + đo dt bằng QueryPerformanceCounter → Hz hiệu-dụng THẬT. "
            "CHỈ ĐỌC input, không hook game / không driver / không inject."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "VÍ DỤ:\n"
            "  # đo 10 giây (mặc định) — trong lúc chạy quơ chuột ĐỀU, LIÊN-TỤC:\n"
            "  $env:PYTHONUTF8=1; & \"D:\\AIM\\.venv\\Scripts\\python.exe\" "
            "tools\\rate_check.py --seconds 10\n"
            "  # self-test 2s (không cần ai quơ chuột):\n"
            "  ... tools\\rate_check.py --selftest\n"
            "\nĐỌC KẾT QUẢ: dt-p50 là số ĐÁNG TIN nhất cho polling-rate "
            "(1kHz→~1.0ms · 500Hz→~2.0ms · 4kHz→~0.25ms). "
            "event/s bị kéo xuống nếu có lúc dừng tay."
        ),
    )
    ap.add_argument("--seconds", type=float, default=10.0,
                    help="số giây đo (mặc định 10). Quơ chuột đều suốt thời-gian này.")
    ap.add_argument("--selftest", action="store_true",
                    help="tự-kiểm 2s (đăng-ký raw-input OK, pump không crash) khi "
                         "KHÔNG ai quơ chuột — in '0 event ... bình thường'.")
    ap.add_argument("--min-hz", type=float, default=900.0,
                    help="ngưỡng Hz hiệu-dụng để verdict ĐẠT (mặc định 900).")
    args = ap.parse_args(argv)

    seconds = 2.0 if args.selftest else args.seconds
    if seconds <= 0:
        ap.error("--seconds phải > 0")

    if not args.selftest:
        print(f"[rate_check] Bắt đầu đo {seconds:.0f} giây — QUƠ CHUỘT ĐỀU, LIÊN-TỤC ngay bây giờ...")
        sys.stdout.flush()
    else:
        print(f"[rate_check] SELFTEST {seconds:.0f}s (không cần di chuột)...")
        sys.stdout.flush()

    collector = RateCollector(seconds=seconds)
    try:
        collector.run()
    except OSError as e:
        sys.stderr.write(f"LỖI raw-input: {e}\n")
        return 1

    collector.report(min_hz=args.min_hz, selftest=args.selftest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
