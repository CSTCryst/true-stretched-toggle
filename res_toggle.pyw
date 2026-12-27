"""True Stretched Toggle: switch between native and stretched resolution with a hotkey.

Also applies the NVIDIA scaling settings:
    Mode: Full-screen | Device: GPU | Override the scaling mode: on

Standard library only.
    pythonw res_toggle.pyw          open the GUI
    python  res_toggle.pyw --check  print status and dry-run, changes nothing
"""
import atexit
import ctypes
import json
import sys
import time
import tkinter as tk
from ctypes import wintypes as w
from pathlib import Path
from tkinter import ttk

# A packaged exe unpacks to a temporary folder, so keep settings beside the exe.
APP_FILE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
SETTINGS_FILE = APP_FILE.with_name("res_toggle_settings.json")
ICON_FILE = Path(__file__).resolve().with_name("icon.ico")
APP_NAME = "True Stretched Toggle"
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
    """Map (width, height) to its mode with the highest refresh rate."""
    best, i = {}, 0
    while (mode := read_mode(device, i)) is not None:
        i += 1
        if mode.dmBitsPerPel != 32 or mode.dmDisplayFlags & DM_INTERLACED:
            continue
        old = best.get(size_of(mode))
        if old is None or mode.dmDisplayFrequency > old.dmDisplayFrequency:
            best[size_of(mode)] = mode
    return best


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
    0: "Default", 1: "Full-screen (no override)", 2: "Full-screen, GPU, override",
    3: "No scaling, GPU, override", 5: "Aspect ratio, GPU, override",
    6: "Aspect ratio (no override)", 7: "No scaling (no override)",
    8: "Integer scaling",
}
FULLSCREEN_GPU_OVERRIDE = 2  # NV_SCALING_GPU_SCALING_TO_NATIVE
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

    def set_fullscreen(self, device, flags=0):
        """Apply full-screen GPU scaling with override, if not already active."""
        count, paths, details, _keep = self._read(device)
        if details.scaling == FULLSCREEN_GPU_OVERRIDE and flags != VALIDATE_ONLY:
            return
        details.scaling = FULLSCREEN_GPU_OVERRIDE
        self._call(self._set, count, paths, flags)


# --------------------------------------------------------------------------
# Toggle logic
# --------------------------------------------------------------------------
class Toggler:
    def __init__(self):
        self.device, self.adapter = primary_display()
        self.modes = list_modes(self.device)
        # The registry holds the saved Windows mode, even if a previous run
        # was killed while the temporary resolution was active.
        self.native = (read_mode(self.device, ENUM_REGISTRY)
                       or read_mode(self.device, ENUM_CURRENT))
        try:
            self.nvidia, self.nvidia_error = Nvidia(), None
        except RuntimeError as error:
            self.nvidia, self.nvidia_error = None, str(error)

    def is_native(self):
        return size_of(read_mode(self.device, ENUM_CURRENT)) == size_of(self.native)

    def restore(self):
        if not self.is_native():
            set_mode(self.device, self.native)

    def apply_scaling(self, flags=0):
        """Return an error message, or None on success."""
        if self.nvidia is None:
            return self.nvidia_error
        try:
            self.nvidia.set_fullscreen(self.device, flags)
            if self.nvidia.scaling(self.device) != FULLSCREEN_GPU_OVERRIDE:
                return "driver did not keep the setting"
        except RuntimeError as error:
            return str(error)
        return None

    def toggle(self, size):
        """Switch and return a status message."""
        if not self.is_native():
            self.restore()
            return "Native {}x{}".format(*size_of(self.native))
        if size == size_of(self.native):
            return "That is already the native resolution, pick another"
        self.apply_scaling(SAVE)  # saved while native, so it persists safely
        mode = self.modes[size]
        set_mode(self.device, mode)
        error = self.apply_scaling()  # the driver can keep scaling per mode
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
# GUI
# --------------------------------------------------------------------------
class App:
    def __init__(self, root):
        self.root = root
        self.toggler = Toggler()
        self.binding = False
        self.was_down = True  # ignore a key already held at startup
        self.last_toggle = 0.0
        self.key, self.mods, saved_size = self.load()

        root.title(APP_NAME)
        try:
            root.iconbitmap(default=str(ICON_FILE))
        except tk.TclError:
            pass  # a missing icon should not stop the app
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=16)
        frame.grid()

        native = size_of(self.toggler.native)
        self.sizes = {
            f"{s[0]} x {s[1]}  ({m.dmDisplayFrequency} Hz)": s
            for s, m in sorted(self.toggler.modes.items(), reverse=True) if s != native}
        if not self.sizes:
            raise RuntimeError("The driver reports no other resolutions")
        labels = list(self.sizes)
        smaller = next((t for t, s in self.sizes.items() if s < native), labels[0])
        by_size = {s: t for t, s in self.sizes.items()}
        selected = by_size.get(saved_size) or by_size.get(DEFAULT_SIZE) or smaller

        ttk.Label(frame, text="Native").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Label(frame, text="{} x {}  ({} Hz)".format(
            *native, self.toggler.native.dmDisplayFrequency)).grid(row=0, column=1, sticky="w")

        ttk.Label(frame, text="Switch to").grid(row=1, column=0, sticky="w", pady=4)
        self.choice = tk.StringVar(value=selected)
        combo = ttk.Combobox(frame, textvariable=self.choice, values=labels,
                             state="readonly", width=36)
        combo.grid(row=1, column=1, sticky="ew")
        combo.bind("<<ComboboxSelected>>", lambda _event: self.save())

        ttk.Label(frame, text="Hotkey").grid(row=2, column=0, sticky="w", pady=4)
        self.bind_button = ttk.Button(frame, command=self.start_binding, takefocus=False,
                                      text=hotkey_name(self.key, self.mods))
        self.bind_button.grid(row=2, column=1, sticky="ew")

        ttk.Label(frame, text="Scaling").grid(row=3, column=0, sticky="w", padx=(0, 16), pady=4)
        ttk.Label(frame, text="Full-screen, GPU, override on").grid(row=3, column=1, sticky="w")

        ttk.Button(frame, text="Toggle now", command=self.toggle, takefocus=False).grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(12, 8))
        self.status = tk.StringVar(value="Ready. Keep this window open or minimized.")
        if self.toggler.nvidia_error:
            self.status.set(f"NVIDIA scaling unavailable: {self.toggler.nvidia_error}")
        ttk.Label(frame, textvariable=self.status, wraplength=300).grid(
            row=5, column=0, columnspan=2, sticky="w")

        atexit.register(self.toggler.restore)
        self.poll()

    @staticmethod
    def load():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            key, mods = data["key"], [m for m in data["mods"] if m in MODIFIERS]
            if key in KEY_NAMES:
                return key, mods, tuple(data["size"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return VK_F12, [], None

    def save(self):
        data = {"key": self.key, "mods": self.mods, "size": self.sizes[self.choice.get()]}
        try:
            SETTINGS_FILE.write_text(json.dumps(data), encoding="utf-8")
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
        if time.monotonic() - self.last_toggle < 0.7:
            return
        try:
            self.status.set(self.toggler.toggle(self.sizes[self.choice.get()]))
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
    for size, mode in sorted(toggler.modes.items(), reverse=True):
        try:
            set_mode(toggler.device, mode, test=True)
            result = "ok"
        except RuntimeError as error:
            result = str(error)
        print(f"  {size[0]}x{size[1]} @ {mode.dmDisplayFrequency} Hz: {result}")
    if toggler.nvidia is None:
        print("NVIDIA: ", toggler.nvidia_error)
        return
    try:
        current = toggler.nvidia.scaling(toggler.device)
        print("Scaling:", SCALING_NAMES.get(current, current))
        toggler.nvidia.set_fullscreen(toggler.device, VALIDATE_ONLY)
        print("Full-screen + GPU + override: accepted by driver (dry run)")
    except RuntimeError as error:
        print("NVIDIA error:", error)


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
