"""TST (True Stretched Toggle): switch between native and stretched resolution with a hotkey.

Also sets NVIDIA scaling to full-screen, performed on the display or the GPU.

Standard library only.
    pythonw res_toggle.pyw          open the GUI
    python  res_toggle.pyw --check  print status and dry-run, changes nothing
"""
import atexit
import ctypes
import json
import os
import sys
import time
import tkinter as tk
import winreg
import winsound
from ctypes import wintypes as w
from pathlib import Path
from tkinter import ttk

APP_FILE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
# Kept in the user profile so choices survive moving or updating the app.
SETTINGS_FILE = (Path(os.environ.get("APPDATA") or Path.home())
                 / "TrueStretchedToggle" / "settings.json")
OLD_SETTINGS_FILE = APP_FILE.with_name("res_toggle_settings.json")  # v1.0.0
ICON_FILE = Path(__file__).resolve().with_name("icon.ico")
APP_NAME = "TST: True Stretched Toggle"
DEFAULT_SIZE = (1440, 1080)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


# --------------------------------------------------------------------------
# Windows display modes
# --------------------------------------------------------------------------
class DEVMODE(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", w.WCHAR * 32),
        ("dmSpecVersion", w.WORD), ("dmDriverVersion", w.WORD),
        ("dmSize", w.WORD), ("dmDriverExtra", w.WORD),
        ("dmFields", w.DWORD),
        ("dmPositionX", w.LONG), ("dmPositionY", w.LONG),
        ("dmDisplayOrientation", w.DWORD), ("dmDisplayFixedOutput", w.DWORD),
        ("dmColor", w.SHORT), ("dmDuplex", w.SHORT), ("dmYResolution", w.SHORT),
        ("dmTTOption", w.SHORT), ("dmCollate", w.SHORT),
        ("dmFormName", w.WCHAR * 32),
        ("dmLogPixels", w.WORD), ("dmBitsPerPel", w.DWORD),
        ("dmPelsWidth", w.DWORD), ("dmPelsHeight", w.DWORD),
        ("dmDisplayFlags", w.DWORD), ("dmDisplayFrequency", w.DWORD),
        ("dmICMMethod", w.DWORD), ("dmICMIntent", w.DWORD),
        ("dmMediaType", w.DWORD), ("dmDitherType", w.DWORD),
        ("dmReserved1", w.DWORD), ("dmReserved2", w.DWORD),
        ("dmPanningWidth", w.DWORD), ("dmPanningHeight", w.DWORD),
    ]


class DISPLAY_DEVICE(ctypes.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("DeviceName", w.WCHAR * 32),
        ("DeviceString", w.WCHAR * 128), ("StateFlags", w.DWORD),
        ("DeviceID", w.WCHAR * 128), ("DeviceKey", w.WCHAR * 128),
    ]


user32.EnumDisplaySettingsW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(DEVMODE)]
user32.EnumDisplayDevicesW.argtypes = [
    w.LPCWSTR, w.DWORD, ctypes.POINTER(DISPLAY_DEVICE), w.DWORD]
user32.ChangeDisplaySettingsExW.argtypes = [
    w.LPCWSTR, ctypes.POINTER(DEVMODE), w.HWND, w.DWORD, w.LPVOID]
user32.ChangeDisplaySettingsExW.restype = w.LONG
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = w.SHORT

ENUM_CURRENT, ENUM_REGISTRY = 0xFFFFFFFF, 0xFFFFFFFE
CDS_TEST = 2
DM_INTERLACED = 2
DM_MODE_FIELDS = 0x40000 | 0x80000 | 0x100000 | 0x400000  # bpp, width, height, Hz


def primary_display():
    """Return (device name, adapter name) of the primary display."""
    dev = DISPLAY_DEVICE(cb=ctypes.sizeof(DISPLAY_DEVICE))
    i = 0
    while user32.EnumDisplayDevicesW(None, i, ctypes.byref(dev), 0):
        if dev.StateFlags & 4:  # DISPLAY_DEVICE_PRIMARY_DEVICE
            return dev.DeviceName, dev.DeviceString
        i += 1
    raise RuntimeError("No primary display found")


def read_mode(device, index):
    mode = DEVMODE(dmSize=ctypes.sizeof(DEVMODE))
    if user32.EnumDisplaySettingsW(device, index, ctypes.byref(mode)):
        return mode
    return None


def size_of(mode):
    return mode.dmPelsWidth, mode.dmPelsHeight


def list_modes(device):
    """Map (width, height) to {refresh rate: mode}."""
    modes, i = {}, 0
    while (mode := read_mode(device, i)) is not None:
        i += 1
        if mode.dmBitsPerPel == 32 and not mode.dmDisplayFlags & DM_INTERLACED:
            modes.setdefault(size_of(mode), {})[mode.dmDisplayFrequency] = mode
    return modes


def set_mode(device, mode, test=False):
    # Not written to the registry, so the saved Windows resolution stays the
    # native one and a reboot always recovers it.
    mode.dmFields = DM_MODE_FIELDS
    result = user32.ChangeDisplaySettingsExW(
        device, ctypes.byref(mode), None, CDS_TEST if test else 0, None)
    if result != 0:
        raise RuntimeError(f"Windows rejected the resolution (code {result})")


# --------------------------------------------------------------------------
# NVIDIA scaling (NVAPI, the driver interface behind the NVIDIA App)
# --------------------------------------------------------------------------
u8, u16, u32, ptr = ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_void_p


class TimingExt(ctypes.Structure):
    _fields_ = [("flag", u32), ("rr", u16), ("rrx1k", u32), ("aspect", u32),
                ("rep", u16), ("status", u32), ("name", u8 * 40)]


class Timing(ctypes.Structure):
    _fields_ = [("HVisible", u16), ("HBorder", u16), ("HFrontPorch", u16),
                ("HSyncWidth", u16), ("HTotal", u16), ("HSyncPol", u8),
                ("VVisible", u16), ("VBorder", u16), ("VFrontPorch", u16),
                ("VSyncWidth", u16), ("VTotal", u16), ("VSyncPol", u8),
                ("interlaced", u16), ("pclk", u32), ("etc", TimingExt)]


class TargetDetails(ctypes.Structure):
    _fields_ = [("version", u32), ("rotation", u32), ("scaling", u32),
                ("refreshRate1K", u32), ("flags", u32), ("connector", u32),
                ("tvFormat", u32), ("timingOverride", u32), ("timing", Timing)]


class TargetInfo(ctypes.Structure):
    _fields_ = [("displayId", u32), ("details", ctypes.POINTER(TargetDetails)),
                ("targetId", u32)]


class SourceMode(ctypes.Structure):
    _fields_ = [("width", u32), ("height", u32), ("colorDepth", u32),
                ("colorFormat", u32), ("x", ctypes.c_int32), ("y", ctypes.c_int32),
                ("spanning", u32), ("flags", u32)]


class PathInfo(ctypes.Structure):
    _fields_ = [("version", u32), ("sourceId", u32), ("targetCount", u32),
                ("targets", ctypes.POINTER(TargetInfo)),
                ("source", ctypes.POINTER(SourceMode)),
                ("flags", u32), ("osAdapterId", ptr)]


SCALING_NAMES = {
    0: "Default", 1: "Full-screen, display", 2: "Full-screen, GPU, override",
    3: "No scaling, GPU, override", 5: "Aspect ratio, GPU, override",
    6: "Aspect ratio (no override)", 7: "No scaling (no override)",
    8: "Integer scaling",
}
# Label: NV_SCALING value. 1 is NV_SCALING_MONITOR_SCALING (the driver may still
# scale if the monitor cannot accept the signal), 2 always scales on the GPU.
SCALERS = {"Display": 1, "GPU": 2}
DEFAULT_SCALER = "Display"
VALIDATE_ONLY, SAVE = 1, 2


class Nvidia:
    def __init__(self):
        try:
            dll = ctypes.CDLL("nvapi64.dll" if sys.maxsize > 2**32 else "nvapi.dll")
        except OSError:
            raise RuntimeError("NVIDIA driver not found") from None
        self._query = dll.nvapi_QueryInterface
        self._query.argtypes, self._query.restype = [u32], ptr
        self._error = self._function(0x6C2D048C, ctypes.c_int, ctypes.c_char_p)
        self._get = self._function(0x11ABCCF8, ctypes.POINTER(u32), ptr)
        self._set = self._function(0x5D8CF8DE, u32, ptr, u32)
        self._display_id = self._function(
            0xAE457190, ctypes.c_char_p, ctypes.POINTER(u32))
        self._call(self._function(0x0150E828))

    def _function(self, function_id, *argtypes):
        address = self._query(function_id)
        if not address:
            raise RuntimeError(f"NVAPI function {function_id:#x} is missing")
        return ctypes.CFUNCTYPE(ctypes.c_int, *argtypes)(address)

    def _call(self, function, *args):
        status = function(*args)
        if status != 0:
            text = ctypes.create_string_buffer(64)
            self._error(status, text)
            raise RuntimeError(text.value.decode(errors="replace") or f"NVAPI {status}")

    def _read(self, device):
        """Return (path count, paths, target details of device, keep-alive list)."""
        display_id = u32()
        self._call(self._display_id, device.encode(), ctypes.byref(display_id))

        # NVAPI fills this in three passes: path count, target counts, details.
        count = u32()
        self._call(self._get, ctypes.byref(count), None)
        paths = (PathInfo * count.value)()
        for path in paths:
            path.version = ctypes.sizeof(PathInfo) | 2 << 16
        self._call(self._get, ctypes.byref(count), paths)

        keep = []
        for path in paths:
            source = SourceMode()
            targets = (TargetInfo * path.targetCount)()
            keep += [source, targets]
            path.source = ctypes.pointer(source)
            path.targets = ctypes.cast(targets, ctypes.POINTER(TargetInfo))
            if path.flags & 1:  # non-NVIDIA adapter: needs room for a LUID
                luid = ctypes.create_string_buffer(8)
                keep.append(luid)
                path.osAdapterId = ctypes.addressof(luid)
            for target in targets:
                details = TargetDetails(version=ctypes.sizeof(TargetDetails) | 1 << 16)
                keep.append(details)
                target.details = ctypes.pointer(details)
        self._call(self._get, ctypes.byref(count), paths)

        for path in paths:
            for i in range(path.targetCount):
                if path.targets[i].displayId == display_id.value:
                    return count.value, paths, path.targets[i].details.contents, keep
        raise RuntimeError("Primary display is not in the NVIDIA configuration")

    def scaling(self, device):
        return self._read(device)[2].scaling

    def set_scaling(self, device, scaling, flags=0):
        """Apply an NV_SCALING value, if not already active."""
        count, paths, details, _keep = self._read(device)
        if details.scaling == scaling and flags != VALIDATE_ONLY:
            return
        details.scaling = scaling
        self._call(self._set, count, paths, flags)


# --------------------------------------------------------------------------
# Toggle logic
# --------------------------------------------------------------------------
class Toggler:
    def __init__(self):
        self.device, self.adapter = primary_display()
        self.modes = list_modes(self.device)
        self.nvidia = self.nvidia_error = None
        self.connect_nvidia()

    def connect_nvidia(self):
        try:
            self.nvidia, self.nvidia_error = Nvidia(), None
        except RuntimeError as error:
            self.nvidia_error = str(error)

    @property
    def native(self):
        # The registry holds the saved Windows mode, even if a previous run
        # was killed while the temporary resolution was active.
        return (read_mode(self.device, ENUM_REGISTRY)
                or read_mode(self.device, ENUM_CURRENT))

    def is_native(self):
        return size_of(read_mode(self.device, ENUM_CURRENT)) == size_of(self.native)

    def restore(self):
        if not self.is_native():
            set_mode(self.device, self.native)

    def apply_scaling(self, scaling, flags=0):
        """Return an error message, or None on success."""
        if self.nvidia is None:
            self.connect_nvidia()  # the driver may not be ready right after sign-in
        if self.nvidia is None:
            return self.nvidia_error
        try:
            self.nvidia.set_scaling(self.device, scaling, flags)
            current = self.nvidia.scaling(self.device)
            if current != scaling:
                return f"driver uses {SCALING_NAMES.get(current, current)} instead"
        except RuntimeError as error:
            return str(error)
        return None

    def go_native(self):
        self.restore()
        return "Native {}x{}".format(*size_of(self.native))

    def stretch(self, size, rate=None, scaler=DEFAULT_SCALER):
        """Switch and return a status message. No rate means the highest."""
        if size == size_of(self.native):
            return "That is already the native resolution, pick another"
        if self.is_native():  # saving while stretched would persist that resolution
            self.apply_scaling(SCALERS[scaler], SAVE)
        self.modes = list_modes(self.device)  # can depend on the scaling device
        rates = self.modes.get(size)
        if not rates:
            return f"{size[0]}x{size[1]} is not available with {scaler} scaling"
        mode = rates.get(rate) or rates[max(rates)]
        set_mode(self.device, mode)
        error = self.apply_scaling(SCALERS[scaler])  # the driver can keep scaling per mode
        text = f"Active {size[0]}x{size[1]} @ {mode.dmDisplayFrequency} Hz"
        return f"{text}, but scaling failed: {error}" if error else text


# --------------------------------------------------------------------------
# Hotkey helpers. Keys are polled because Windows reserves a bare F12 for
# debuggers, which makes RegisterHotKey unreliable for it.
# --------------------------------------------------------------------------
MODIFIERS = {0x11: "Ctrl", 0x12: "Alt", 0x10: "Shift"}
IGNORED = {0x10, 0x11, 0x12, 0x5B, 0x5C, *range(0xA0, 0xA6)}
KEY_NAMES = {
    0x04: "Mouse 3", 0x05: "Mouse 4", 0x06: "Mouse 5", 0x08: "Backspace",
    0x09: "Tab", 0x0D: "Enter", 0x13: "Pause", 0x14: "Caps Lock", 0x20: "Space",
    0x21: "Page Up", 0x22: "Page Down", 0x23: "End", 0x24: "Home", 0x25: "Left",
    0x26: "Up", 0x27: "Right", 0x28: "Down", 0x2C: "Print Screen", 0x2D: "Insert",
    0x2E: "Delete", 0x6A: "Num *", 0x6B: "Num +", 0x6D: "Num -", 0x6E: "Num .",
    0x6F: "Num /", 0x90: "Num Lock", 0x91: "Scroll Lock", 0xBA: ";", 0xBB: "=",
    0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/", 0xC0: "`", 0xDB: "[", 0xDC: "\\",
    0xDD: "]", 0xDE: "'",
    **{0x70 + i: f"F{i + 1}" for i in range(24)},
    **{0x60 + i: f"Num {i}" for i in range(10)},
    **{c: chr(c) for c in (*range(0x30, 0x3A), *range(0x41, 0x5B))},
}
VK_ESCAPE, VK_F12 = 0x1B, 0x7B


def is_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def hotkey_name(key, mods):
    return " + ".join([n for vk, n in MODIFIERS.items() if vk in mods] + [KEY_NAMES[key]])


# --------------------------------------------------------------------------
# Game detection. Uses the Windows process list, so no handle to the game is
# ever opened.
# --------------------------------------------------------------------------
class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD),
        ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
        ("pcPriClassBase", w.LONG), ("dwFlags", w.DWORD),
        ("szExeFile", w.WCHAR * 260),
    ]


WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
kernel32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = w.HANDLE
kernel32.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
kernel32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
kernel32.CloseHandle.argtypes = [w.HANDLE]
user32.GetForegroundWindow.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
user32.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]
user32.IsWindowVisible.argtypes = [w.HWND]
user32.GetWindowTextLengthW.argtypes = [w.HWND]

DEFAULT_GAMES = ["VALORANT-Win64-Shipping.exe", "cs2.exe",
                 "FortniteClient-Win64-Shipping.exe"]


def process_names():
    """Map process id to exe name."""
    names = {}
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, w.HANDLE(-1).value):
        return names
    entry = PROCESSENTRY32(dwSize=ctypes.sizeof(PROCESSENTRY32))
    found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while found:
        names[entry.th32ProcessID] = entry.szExeFile
        found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return names


def window_process(hwnd):
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def foreground_process():
    """Return the process id of the focused window, or 0 while focus is moving."""
    hwnd = user32.GetForegroundWindow()
    return window_process(hwnd) if hwnd else 0


def windowed_apps():
    """Return the exe names of programs that have a visible, titled window."""
    pids = set()

    @WNDENUMPROC
    def visit(hwnd, _param):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pids.add(window_process(hwnd))
        return True

    user32.EnumWindows(visit, 0)
    pids.discard(os.getpid())
    names = process_names()
    return sorted({names[p] for p in pids if p in names}, key=str.lower)


# --------------------------------------------------------------------------
# Start with Windows (current user only, no administrator rights needed)
# --------------------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "TrueStretchedToggle"


def startup_command():
    if getattr(sys, "frozen", False):
        return f'"{APP_FILE}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" "{APP_FILE}"'


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
        return True
    except FileNotFoundError:
        return False


def set_startup(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, startup_command())
        elif startup_enabled():
            winreg.DeleteValue(key, RUN_NAME)


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
HIGHEST = "Highest available"


def load_settings():
    """Return saved settings, using the default for anything missing or invalid."""
    data = {}
    for file in (SETTINGS_FILE, OLD_SETTINGS_FILE):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            break
        except (OSError, ValueError):
            continue
    if not isinstance(data, dict):
        data = {}
    size, mods, key, rate = (data.get(k) for k in ("size", "mods", "key", "rate"))
    scaler = str(data.get("scaler"))
    games = data.get("games")
    if not isinstance(games, list):
        games = DEFAULT_GAMES
    if not (isinstance(key, int) and key in KEY_NAMES):
        key, mods = VK_F12, []
    return {
        "size": tuple(size) if isinstance(size, list) else None,
        "rate": rate if isinstance(rate, int) else None,
        "scaler": scaler if scaler in SCALERS else DEFAULT_SCALER,
        "key": key,
        "mods": [m for m in MODIFIERS if m in mods] if isinstance(mods, list) else [],
        "game_only": data.get("game_only") is True,
        "games": [g for g in games if isinstance(g, str)],
        "minimized": data.get("minimized") is True,
        "sound": data.get("sound") is True,
    }


class App:
    def __init__(self, root):
        self.root = root
        self.toggler = Toggler()
        self.binding = False
        self.was_down = True  # ignore a key already held at startup
        self.last_toggle = 0.0
        self.paused = False        # hotkey state in game-only mode
        self.stretched = None      # last state game-only mode applied
        self.pending_since = None  # when focus started to call for a change
        self.focus = (0, False)    # focused process id, whether it is a game
        self.settings = load_settings()
        self.key, self.mods = self.settings["key"], self.settings["mods"]

        root.title(APP_NAME)
        try:
            root.iconbitmap(default=str(ICON_FILE))
        except tk.TclError:
            pass  # a missing icon should not stop the app
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=16)
        frame.grid()

        native = self.toggler.native
        self.sizes = {f"{s[0]} x {s[1]}": s
                      for s in sorted(self.toggler.modes, reverse=True)
                      if s != size_of(native)}
        if not self.sizes:
            raise RuntimeError("The driver reports no other resolutions")
        labels = list(self.sizes)
        by_size = {s: t for t, s in self.sizes.items()}
        smaller = next((t for t, s in self.sizes.items() if s < size_of(native)), labels[0])
        selected = by_size.get(self.settings["size"]) or by_size.get(DEFAULT_SIZE) or smaller

        def label(row, text):
            ttk.Label(frame, text=text).grid(
                row=row, column=0, sticky="w", padx=(0, 16), pady=4)

        label(0, "Native")
        ttk.Label(frame, text="{} x {}  ({} Hz)".format(
            *size_of(native), native.dmDisplayFrequency)).grid(row=0, column=1, sticky="w")

        label(1, "Switch to")
        self.choice = tk.StringVar(value=selected)
        combo = ttk.Combobox(frame, textvariable=self.choice, values=labels,
                             state="readonly", width=34)
        combo.grid(row=1, column=1, sticky="ew")
        combo.bind("<<ComboboxSelected>>", self.size_changed)

        label(2, "Refresh rate")
        self.rate = tk.StringVar()
        self.rate_combo = ttk.Combobox(frame, textvariable=self.rate, state="readonly")
        self.rate_combo.grid(row=2, column=1, sticky="ew")
        self.rate_combo.bind("<<ComboboxSelected>>", self.rate_changed)
        self.show_rates()

        label(3, "Hotkey")
        self.bind_button = ttk.Button(frame, command=self.start_binding, takefocus=False,
                                      text=hotkey_name(self.key, self.mods))
        self.bind_button.grid(row=3, column=1, sticky="ew")

        label(4, "Scale on")
        self.scaler = tk.StringVar(value=self.settings["scaler"])
        scaler_combo = ttk.Combobox(frame, textvariable=self.scaler,
                                    values=list(SCALERS), state="readonly")
        scaler_combo.grid(row=4, column=1, sticky="ew")
        scaler_combo.bind("<<ComboboxSelected>>", self.save)

        self.game_only = tk.BooleanVar(value=self.settings["game_only"])
        ttk.Checkbutton(frame, text="Only in game", variable=self.game_only,
                        command=self.game_only_changed, takefocus=False).grid(
            row=5, column=0, sticky="w", padx=(0, 16), pady=(8, 2))
        self.games_button = ttk.Button(frame, command=self.edit_games, takefocus=False)
        self.games_button.grid(row=5, column=1, sticky="ew", pady=(8, 2))
        self.show_games()

        self.startup = tk.BooleanVar(value=startup_enabled())
        self.minimized = tk.BooleanVar(value=self.settings["minimized"])
        self.sound = tk.BooleanVar(value=self.settings["sound"])
        for row, text, variable, command in (
                (6, "Start with Windows", self.startup, self.startup_changed),
                (7, "Start minimized", self.minimized, self.save),
                (8, "Play a sound when switching", self.sound, self.save)):
            ttk.Checkbutton(frame, text=text, variable=variable, command=command,
                            takefocus=False).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=2)

        ttk.Button(frame, text="Toggle now", command=self.toggle, takefocus=False).grid(
            row=9, column=0, columnspan=2, sticky="ew", pady=(12, 8))
        self.status = tk.StringVar(value="Ready. Keep this window open or minimized.")
        if self.toggler.nvidia_error:
            self.status.set(f"NVIDIA scaling unavailable: {self.toggler.nvidia_error}")
        ttk.Label(frame, textvariable=self.status, wraplength=300).grid(
            row=10, column=0, columnspan=2, sticky="w")

        if self.startup.get():
            self.startup_changed()  # keep the path right if the app was moved
        if self.minimized.get():
            root.iconify()
        atexit.register(self.toggler.restore)
        self.poll()
        self.watch_game()

    def size(self):
        return self.sizes[self.choice.get()]

    def show_rates(self):
        """List the rates of the chosen resolution and select the saved one."""
        rates = sorted(self.toggler.modes.get(self.size(), {}), reverse=True)
        self.rate_combo.config(values=[HIGHEST] + [f"{r} Hz" for r in rates])
        wanted = self.settings["rate"]
        self.rate.set(f"{wanted} Hz" if wanted in rates else HIGHEST)

    def size_changed(self, _event=None):
        self.settings["size"] = self.size()
        self.show_rates()
        self.save()

    def rate_changed(self, _event=None):
        text = self.rate.get()
        self.settings["rate"] = None if text == HIGHEST else int(text.split()[0])
        self.save()

    def game_only_changed(self):
        self.paused, self.stretched, self.pending_since = False, None, None
        self.save()
        self.status.set("Waiting for a game" if self.game_only.get()
                        else "Ready. Keep this window open or minimized.")

    def show_games(self):
        self.games_button.config(text=f"Games ({len(self.settings['games'])})...")

    def edit_games(self):
        window = tk.Toplevel(self.root)
        window.title("Games")
        window.resizable(False, False)
        window.transient(self.root)
        window.grab_set()
        frame = ttk.Frame(window, padding=16)
        frame.grid()
        games = self.settings["games"]
        listbox = tk.Listbox(frame, width=44, height=8)
        listbox.grid(row=0, column=0, columnspan=2, sticky="ew")
        listbox.insert("end", *games)

        def changed():
            self.focus = (0, False)  # check the focused program again
            self.show_games()
            self.save()

        def remove():
            for index in listbox.curselection():
                listbox.delete(index)
                del games[index]
                changed()

        def add():
            name = running.get()
            if name and name.lower() not in map(str.lower, games):
                games.append(name)
                listbox.insert("end", name)
                changed()

        ttk.Button(frame, text="Remove selected", command=remove).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(8, 16))
        ttk.Label(frame, text="Open your game, then pick it here:").grid(
            row=2, column=0, columnspan=2, sticky="w")
        running = tk.StringVar()
        combo = ttk.Combobox(frame, textvariable=running, state="readonly", width=34)
        combo.config(postcommand=lambda: combo.config(values=windowed_apps()))
        combo.grid(row=3, column=0, sticky="ew", pady=4)
        ttk.Button(frame, text="Add", command=add).grid(row=3, column=1, padx=(8, 0))

    def game_focused(self):
        pid = foreground_process()
        if pid and pid != self.focus[0]:
            name = process_names().get(pid, "").lower()
            self.focus = (pid, name in map(str.lower, self.settings["games"]))
        return self.focus[1]

    def watch_game(self):
        """In game-only mode, stretch while a listed game is focused."""
        self.root.after(250, self.watch_game)
        if not self.game_only.get():
            return
        wanted = self.game_focused() and not self.paused
        now = time.monotonic()
        # Changing resolution can shuffle focus, so wait after a switch and act
        # only once the new state is stable.
        if wanted == self.stretched or now - self.last_toggle < 2:
            self.pending_since = None
        elif self.pending_since is None:
            self.pending_since = now
        elif now - self.pending_since >= 0.5:
            self.pending_since, self.stretched = None, wanted
            if wanted or not self.toggler.is_native():
                self.switch(wanted)

    def startup_changed(self):
        try:
            set_startup(self.startup.get())
        except OSError as error:
            self.startup.set(startup_enabled())
            self.status.set(f"Could not change startup: {error}")

    def save(self, _event=None):
        self.settings.update(scaler=self.scaler.get(), game_only=self.game_only.get(),
                             key=self.key, mods=self.mods, minimized=self.minimized.get(),
                             sound=self.sound.get())
        try:
            SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            # Replace in one step so a crash cannot leave a half-written file.
            temporary = SETTINGS_FILE.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
            temporary.replace(SETTINGS_FILE)
        except OSError as error:
            self.status.set(f"Could not save settings: {error}")

    def start_binding(self):
        self.binding = True
        self.bind_button.config(text="Press a key (Esc cancels)")

    def finish_binding(self):
        self.binding = False
        self.was_down = True  # do not toggle until the new key is released
        self.bind_button.config(text=hotkey_name(self.key, self.mods))

    def poll(self):
        if self.binding:
            if is_down(VK_ESCAPE):
                self.finish_binding()
            else:
                for vk in KEY_NAMES:
                    if vk not in IGNORED and is_down(vk):
                        self.key, self.mods = vk, [m for m in MODIFIERS if is_down(m)]
                        self.finish_binding()
                        self.save()
                        break
        else:
            down = is_down(self.key)
            if down and not self.was_down and all(is_down(m) for m in self.mods):
                self.toggle()
            self.was_down = down
        self.root.after(15, self.poll)

    def toggle(self):
        """Handle the hotkey: switch, or pause and resume game-only mode."""
        if time.monotonic() - self.last_toggle < 0.7:
            return
        if not self.game_only.get():
            self.switch(self.toggler.is_native())
            return
        self.paused = not self.paused
        if self.game_focused():
            self.stretched = not self.paused
            self.switch(self.stretched)
        else:
            self.last_toggle = time.monotonic()
            self.status.set("Paused, games stay native" if self.paused
                            else "Waiting for a game")

    def switch(self, stretch):
        try:
            self.status.set(self.toggler.stretch(
                self.size(), self.settings["rate"], self.scaler.get())
                if stretch else self.toggler.go_native())
            self.show_rates()
            if self.sound.get():
                winsound.MessageBeep()
        except RuntimeError as error:
            self.status.set(str(error))
        self.last_toggle = time.monotonic()

    def close(self):
        try:
            self.toggler.restore()
        finally:
            self.root.destroy()


def check():
    toggler = Toggler()
    print("Display:", toggler.device, "on", toggler.adapter)
    print("Native: ", size_of(toggler.native), toggler.native.dmDisplayFrequency, "Hz")
    for size, rates in sorted(toggler.modes.items(), reverse=True):
        for rate, mode in sorted(rates.items(), reverse=True):
            try:
                set_mode(toggler.device, mode, test=True)
                result = "ok"
            except RuntimeError as error:
                result = str(error)
            print(f"  {size[0]}x{size[1]} @ {rate} Hz: {result}")
    if toggler.nvidia is None:
        print("NVIDIA: ", toggler.nvidia_error)
        return
    try:
        current = toggler.nvidia.scaling(toggler.device)
        print("Scaling:", SCALING_NAMES.get(current, current))
    except RuntimeError as error:
        print("NVIDIA error:", error)
        return
    for scaler, value in SCALERS.items():
        try:
            toggler.nvidia.set_scaling(toggler.device, value, VALIDATE_ONLY)
            print(f"Full-screen on {scaler}: accepted by driver (dry run)")
        except RuntimeError as error:
            print(f"Full-screen on {scaler}: {error}")


def main():
    if "--check" in sys.argv:
        check()
        return
    from tkinter import messagebox
    root = tk.Tk()
    # Two copies would both react to the hotkey and cancel each other out.
    root.mutex = kernel32.CreateMutexW(None, False, "ResolutionToggleSingleInstance")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        root.withdraw()
        messagebox.showinfo(APP_NAME, "Already running.")
        return
    try:
        App(root)
    except RuntimeError as error:
        root.withdraw()
        messagebox.showerror(APP_NAME, str(error))
        return
    root.mainloop()


if __name__ == "__main__":
    main()
