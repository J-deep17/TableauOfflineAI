"""Tableau Offline AI - native desktop app (no browser, no Streamlit).

Talks to your local LM Studio server. All numbers are computed exactly by pandas
(engine.py); the local AI only writes the short Tableau answer (llm.py).
"""
import json
import os
import queue
import sys
import threading
import time
import traceback

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    print("\nThis Python was installed without Tcl/Tk (the part that draws windows).")
    print("Fix: run the Python installer again > Modify > tick 'tcl/tk and IDLE' > Next > Install.\n")
    input("Press Enter to close...")
    sys.exit(1)

import pandas as pd

import engine
import exam_formatter
import llm
import loader
import relationship_engine
import twbx_builder

APP_NAME = "Tableau Offline AI"
CFG_PATH = os.path.join(os.path.expanduser("~"), ".tableau_offline_ai.json")
LOG_PATH = os.path.join(os.path.expanduser("~"), "TableauOfflineAI_error.log")


def log_error(text):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + text + "\n" + "-" * 60 + "\n")
    except Exception:  # noqa: BLE001
        pass
UI_FONT = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"
MONO_FONT = "Menlo" if sys.platform == "darwin" else "Consolas"

DEFAULT_CFG = {
    "base_url": "http://localhost:1234/v1",
    "model": "Auto-detect model",
    "api_key": "lm-studio",
    "max_tokens": 1800,
    "facts_budget": 9000,
    "timeout": 300,
    "theme": "light",
}

LIGHT_PALETTE = {
    "bg": "#f3f3f3",
    "surface": "#ffffff",
    "surface_alt": "#f6f8fa",
    "border": "#d1d5db",
    "composer_border": "#b8c0cc",
    "fg": "#1f2328",
    "fg_muted": "#5a5a5a",
    "accent": "#0067c0",
    "select_bg": "#0078d4",
    "select_fg": "#ffffff",
    "canvas_bg": "#fafafa",
    "card_bg": "#ffffff",
    "card_head_bg": "#e8f1fa",
    "card_head_fg": "#1b3a57",
    "card_border": "#9aa6b5",
    "card_sub": "#5a6574",
    "card_field": "#303844",
    "card_key": "#107c10",
    "line_ok": "#0067c0",
    "line_warn": "#9a5700",
    "pill_bg": "#f3f7fc",
    "pill_outline": "#9ec5e8",
    "pill_fg": "#004578",
    "pill_warn_bg": "#fdf6eb",
    "pill_warn_outline": "#e0b36a",
    "pill_warn_fg": "#7a4400",
    "ok_fg": "#107c10",
    "warn_fg": "#8a4b00",
    "err_fg": "#a80000",
    "union_bg": "#fdf6eb",
    "union_fg": "#7a4400",
    "union_border": "#c58b32",
    "disc_bg": "#f3f4f6",
    "disc_fg": "#4b5563",
    "disc_border": "#b0b7c0",
    "bridge_bg": "#eef7ee",
    "bridge_fg": "#107c10",
    "bridge_border": "#5ca65c",
    "menu_bg": "#f3f3f3",
    "menu_fg": "#1f2328",
}

DARK_PALETTE = {
    "bg": "#1e1e1e",
    "surface": "#252526",
    "surface_alt": "#2d2d30",
    "border": "#3e3e42",
    "composer_border": "#46464a",
    "fg": "#e6edf3",
    "fg_muted": "#a0a0a0",
    "accent": "#3b82f6",
    "select_bg": "#0078d4",
    "select_fg": "#ffffff",
    "canvas_bg": "#1a1a1c",
    "card_bg": "#252526",
    "card_head_bg": "#2b3648",
    "card_head_fg": "#dbeafe",
    "card_border": "#454a54",
    "card_sub": "#a0a0a0",
    "card_field": "#d4d4d4",
    "card_key": "#4ade80",
    "line_ok": "#60a5fa",
    "line_warn": "#f59e0b",
    "pill_bg": "#1e293b",
    "pill_outline": "#3b82f6",
    "pill_fg": "#93c5fd",
    "pill_warn_bg": "#2d2417",
    "pill_warn_outline": "#d97706",
    "pill_warn_fg": "#fbbf24",
    "ok_fg": "#4ade80",
    "warn_fg": "#fbbf24",
    "err_fg": "#f87171",
    "union_bg": "#2d2417",
    "union_fg": "#fbbf24",
    "union_border": "#b45309",
    "disc_bg": "#2a2a2e",
    "disc_fg": "#a0a0a0",
    "disc_border": "#525258",
    "bridge_bg": "#182b20",
    "bridge_fg": "#4ade80",
    "bridge_border": "#22c55e",
    "menu_bg": "#252526",
    "menu_fg": "#e6e6e6",
}


def _detect_system_dark():
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            ) as k:
                val, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
                return int(val) == 0
        except Exception:  # noqa: BLE001
            return False
    if sys.platform == "darwin":
        try:
            import subprocess
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=2
            )
            return "dark" in (res.stdout or "").lower()
        except Exception:  # noqa: BLE001
            return False
    return False

FORMULAS = exam_formatter.FORMULAS

HARDWARE_TIER_ORDER = ("entry", "mid", "high", "workstation")

HARDWARE_TIERS = {
    "entry": {
        "label": "Entry Laptop (8 GB RAM / CPU or <=4 GB GPU)",
        "models": [
            "Qwen 2.5 3B Instruct (Q4_K_M, ~2.0 GB) - fastest on CPU/iGPU (~15-30s)",
            "Qwen 3.5 4B / Qwen 3 4B (Q4_K_M, ~2.7 GB) - turn Thinking OFF for exam speed",
            "Llama 3.2 3B Instruct (Q4_K_M, ~2.0 GB) - light & fast",
        ],
        "lm_settings": [
            ("Context Length", "6144 (or 8192 max)"),
            ("Max Concurrent Predictions", "1 (never 4 - saves 4x RAM/VRAM)"),
            ("GPU Offload", "Max layers that fit (0 if no dedicated GPU; auto Metal on Mac)"),
            ("Unified KV Cache", "OFF"),
            ("Offload KV Cache to GPU", "ON if >=4 GB VRAM, else OFF"),
            ("Flash Attention / KV Cache Quant", "ON / Q8_0 (if available)"),
            ("Reasoning / Thinking", "OFF (thinking loops add 2-4 min on CPU/iGPU)"),
            ("Unused Models", "Eject embedding models (e.g. nomic-embed)"),
        ],
        "app_preset": {"max_tokens": 1000, "facts_budget": 5500, "timeout": 300},
        "note": "Avoid 7B+ or 27B models on <=4 GB VRAM/CPU - spilling into system RAM drops speed to ~2-4 tok/s.",
    },
    "mid": {
        "label": "Standard Laptop (6-8 GB GPU VRAM, or 16 GB MacBook M-series)",
        "models": [
            "Qwen 2.5 7B Instruct (Q4_K_M, ~4.7 GB) - BEST speed & accuracy (~5-15s)",
            "Qwen 3.5 4B (Q4_K_M, ~2.7 GB) - leaves extra VRAM headroom on 6 GB GPUs (~4-10s)",
            "Qwen 2.5 Coder 7B Instruct (Q4_K_M, ~4.7 GB) - great for LOD/formula syntax",
            "Qwen 3 8B (Q4_K_M, ~5.0 GB) - disable Thinking/Reasoning for fast replies",
        ],
        "lm_settings": [
            ("Context Length", "8192 (covers ~4.5K-6K exam prompts cleanly)"),
            ("Max Concurrent Predictions", "1 (critical: 4 quadruples KV cache VRAM)"),
            ("GPU Offload", "Max / ALL layers on GPU (target 0% CPU fallback)"),
            ("Unified KV Cache", "OFF (not needed for 1 slot)"),
            ("Offload KV Cache to GPU", "ON"),
            ("Flash Attention / KV Cache Quant", "ON / Q8_0 (keeps 7B-8B inside 6-8 GB VRAM)"),
            ("Reasoning / Thinking", "OFF or Budget: Low (prevents 1,000+ token waits)"),
            ("Unused Models", "Eject embedding models (Tableau Offline AI ignores them)"),
        ],
        "app_preset": {"max_tokens": 1400, "facts_budget": 7500, "timeout": 240},
        "note": "14B/27B models (9-18 GB) overflow 6-8 GB VRAM onto CPU RAM and slow down to ~3-5 tok/s (180s+).",
    },
    "high": {
        "label": "High-VRAM Laptop / Mac (12-16 GB GPU VRAM, or 24-36 GB MacBook)",
        "models": [
            "Qwen 2.5 14B Instruct (Q4_K_M, ~9.0 GB) - TOP pick (~10-25s, high accuracy)",
            "Qwen 3 14B (Q4_K_M, ~9.3 GB) - set Thinking OFF/Low for fast exam answers",
            "Qwen 3.5 9B (Q4_K_M, ~5.8 GB) - ultra-fast (~5-10s)",
        ],
        "lm_settings": [
            ("Context Length", "12288 (or 8192 for extra speed)"),
            ("Max Concurrent Predictions", "1"),
            ("GPU Offload", "Max / ALL layers on GPU"),
            ("Unified KV Cache", "OFF"),
            ("Offload KV Cache to GPU", "ON"),
            ("Flash Attention", "ON"),
            ("Reasoning / Thinking", "OFF or Budget: Low"),
            ("Unused Models", "Eject embedding models"),
        ],
        "app_preset": {"max_tokens": 1800, "facts_budget": 9000, "timeout": 240},
        "note": "Fits 14B models completely in GPU memory; 27B+ models still overflow 12-16 GB VRAM.",
    },
    "workstation": {
        "label": "Workstation / Max Mac (24+ GB GPU VRAM, or 48+ GB MacBook Pro/Max)",
        "models": [
            "Qwen 3.5 27B / Qwen 3 32B (Q4_K_M, ~17-20 GB) - fits cleanly in 24+ GB VRAM",
            "Qwen 2.5 32B Instruct (Q4_K_M, ~19.8 GB) - fast non-thinking answers",
            "Qwen 2.5 14B Instruct (Q4_K_M, ~9.0 GB) - for near-instant <10s responses",
        ],
        "lm_settings": [
            ("Context Length", "16384"),
            ("Max Concurrent Predictions", "1"),
            ("GPU Offload", "Max / ALL layers on GPU"),
            ("Unified KV Cache", "OFF"),
            ("Offload KV Cache to GPU", "ON"),
            ("Reasoning / Thinking", "Low / Medium (avoid unlimited thinking if latency matters)"),
            ("Unused Models", "Eject embedding models"),
        ],
        "app_preset": {"max_tokens": 2000, "facts_budget": 12000, "timeout": 300},
        "note": "Ensure all layers stay in VRAM; cap Reasoning effort if responses exceed ~30s.",
    },
}


def recommend_hardware_tier(ram_gb=8.0, vram_gb=0.0, is_apple_silicon=False):
    """Map system RAM and GPU VRAM to the best LM Studio model/settings tier."""
    try:
        ram = float(ram_gb or 0.0)
    except (TypeError, ValueError):
        ram = 0.0
    try:
        vram = float(vram_gb or 0.0)
    except (TypeError, ValueError):
        vram = 0.0

    if is_apple_silicon:
        if ram >= 48:
            return "workstation"
        if ram >= 24:
            return "high"
        if ram >= 14:
            return "mid"
        return "entry"

    if vram >= 20.0:
        return "workstation"
    if vram >= 10.0:
        return "high"
    if vram >= 5.5:
        return "mid"
    return "entry"


def detect_hardware_specs():
    """Detect OS, RAM, CPU cores, and GPU/VRAM without blocking or flashing console windows."""
    import platform
    import subprocess

    os_name = "macOS" if sys.platform == "darwin" else ("Windows" if sys.platform == "win32" else platform.system())
    cpu_cores = os.cpu_count() or 0
    ram_gb = 0.0
    vram_gb = 0.0
    gpu_name = "Integrated / Unknown GPU"
    is_apple_silicon = False

    # 1. Total system RAM
    if sys.platform == "win32":
        try:
            import ctypes

            class _MEMSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            mem = _MEMSTATUSEX()
            mem.dwLength = ctypes.sizeof(_MEMSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                ram_gb = round(mem.ullTotalPhys / (1024 ** 3), 1)
        except Exception:  # noqa: BLE001
            pass
    elif sys.platform == "darwin":
        try:
            res = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=2)
            if res.returncode == 0 and res.stdout.strip().isdigit():
                ram_gb = round(int(res.stdout.strip()) / (1024 ** 3), 1)
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        ram_gb = round(kb / (1024 ** 2), 1)
                        break
        except Exception:  # noqa: BLE001
            pass

    # 2. GPU / VRAM detection
    if sys.platform == "darwin":
        try:
            arch = platform.machine().lower()
            res = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=2)
            brand = (res.stdout or "").strip()
            if "arm" in arch or "apple" in brand.lower():
                is_apple_silicon = True
                gpu_name = f"{brand or 'Apple Silicon'} (Unified Memory)"
                vram_gb = round(ram_gb * 0.7, 1) if ram_gb > 0 else 0.0
            elif brand:
                gpu_name = brand
        except Exception:  # noqa: BLE001
            pass
    else:
        run_kw = {"capture_output": True, "text": True, "timeout": 2}
        if sys.platform == "win32":
            run_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                **run_kw
            )
            if res.returncode == 0 and res.stdout.strip():
                best_mb = -1.0
                for line in res.stdout.strip().splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 2:
                        try:
                            mb = float(parts[1])
                        except ValueError:
                            mb = 0.0
                        if mb > best_mb:
                            best_mb = mb
                            gpu_name = parts[0]
                            vram_gb = round(mb / 1024.0, 1)
        except Exception:  # noqa: BLE001
            pass

        if sys.platform == "win32" and vram_gb <= 0.0:
            try:
                import winreg
                cls_key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
                best_bytes = 0
                best_name = ""
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls_key) as root_k:
                    for idx in range(16):
                        try:
                            sub_name = winreg.EnumKey(root_k, idx)
                        except OSError:
                            break
                        if not sub_name.isdigit():
                            continue
                        try:
                            with winreg.OpenKey(root_k, sub_name) as sk:
                                desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
                                try:
                                    qmem, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                                    qbytes = int.from_bytes(qmem, "little") if isinstance(qmem, bytes) else int(qmem)
                                except Exception:  # noqa: BLE001
                                    qbytes = 0
                                if qbytes > best_bytes or (not best_name and desc):
                                    best_bytes = max(best_bytes, qbytes)
                                    best_name = str(desc)
                        except OSError:
                            continue
                if best_name:
                    gpu_name = best_name
                if best_bytes > 0:
                    vram_gb = round(best_bytes / (1024 ** 3), 1)
            except Exception:  # noqa: BLE001
                pass

    tier = recommend_hardware_tier(ram_gb, vram_gb, is_apple_silicon=is_apple_silicon)
    return {
        "os": os_name,
        "cpu_cores": cpu_cores,
        "ram_gb": ram_gb,
        "vram_gb": vram_gb,
        "gpu_name": gpu_name,
        "is_apple_silicon": is_apple_silicon,
        "tier": tier,
    }


def format_hardware_recommendation(tier_key, specs=None):
    """Build a readable recommendation summary for a hardware tier."""
    key = tier_key if tier_key in HARDWARE_TIERS else "mid"
    info = HARDWARE_TIERS[key]
    preset = info["app_preset"]
    lines = [f"TIER: {info['label']}", ""]
    if specs:
        vram_txt = (
            f"~{specs['vram_gb']:.1f} GB Metal Unified"
            if specs.get("is_apple_silicon")
            else (f"{specs['vram_gb']:.1f} GB VRAM" if specs.get("vram_gb", 0) > 0 else "CPU / Shared Memory")
        )
        lines.append(
            f"Detected PC/Mac: {specs.get('os', '')} | {specs.get('ram_gb', 0):.1f} GB RAM | "
            f"{specs.get('cpu_cores', 0)} CPU cores | {specs.get('gpu_name', 'Unknown')} ({vram_txt})"
        )
        if not specs.get("is_apple_silicon") and specs.get("vram_gb", 0) < 5.5 and specs.get("ram_gb", 0) >= 15:
            lines.append("Heads up: 16+ GB system RAM detected, but GPU VRAM is <5.5 GB - stay <=4B (or 7B Q4 on CPU) for usable speed.")
        lines.append("")

    lines.append("1. RECOMMENDED LM STUDIO MODELS (Pick 1):")
    for m in info["models"]:
        lines.append(f"  * {m}")
    lines.append("")
    lines.append("2. RECOMMENDED LM STUDIO SETTINGS (Load & Inference):")
    for k, v in info["lm_settings"]:
        lines.append(f"  * {k}: {v}")
    lines.append("")
    lines.append("3. RECOMMENDED TABLEAU OFFLINE AI APP SETTINGS (Click 'Apply App Preset'):")
    lines.append(
        f"  * Max Output Tokens: {preset['max_tokens']}  |  "
        f"Facts Budget: {preset['facts_budget']} chars  |  "
        f"Timeout: {preset['timeout']}s"
    )
    lines.append("")
    lines.append(f"TIP: {info['note']}")
    return "\n".join(lines)



def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:  # noqa: BLE001
        pass
    return cfg


def read_table(path):
    """Load and clean table(s) from a file using the smart loader."""
    tables = loader.smart_load_file(path)
    if not tables:
        raise ValueError(f"No valid data tables found in {os.path.basename(path)}")
    return tables[0]["df"]


def _resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1180x740")
        self.minsize(960, 600)
        self.cfg = load_cfg()
        self.dark_mode = False
        self.palette = dict(LIGHT_PALETTE)
        self.theme_var = tk.StringVar(value=str(self.cfg.get("theme", "light")).lower())
        self.dark_menu_var = tk.BooleanVar(value=False)
        self._apply_window_icon()
        self._configure_styles()
        self.q = queue.Queue()
        self.all_tables = {}
        self.cleaning_reports = {}
        self.table_meta = {}
        self.model_cache = {"sig": None, "pairs": [], "tree": []}
        self.zoom_scale = 1.0
        self.is_fit_mode = True
        self.current_model = None
        self.perf = {"prefill_tps": None, "gen_tps": None, "avg_out": 600}
        self.current_state = None
        self.stopped = False
        self.last_facts = ""
        self.chat_history = []
        self.schema_summary_visible = True
        llm.configure_error_logging(LOG_PATH)
        self._build_menu()
        self._build_ui()
        self.apply_theme(self.theme_var.get())
        self.bind("<Control-o>", lambda _e: self.add_files())
        if sys.platform == "darwin":
            self.bind("<Command-o>", lambda _e: self.add_files())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._drain_id = self.after(100, self._drain)

    def _apply_window_icon(self):
        if sys.platform == "win32":
            try:
                ico = _resource_path("app_icon.ico")
                if os.path.exists(ico):
                    self.iconbitmap(default=ico)
            except Exception:  # noqa: BLE001
                pass
        try:
            png = _resource_path("app_icon.png")
            if os.path.exists(png):
                self._icon_img = tk.PhotoImage(file=png)
                self.iconphoto(True, self._icon_img)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _set_win_titlebar_dark(win, dark):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            win.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            val = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:  # noqa: BLE001
            pass

    def _configure_styles(self, dark=False):
        style = ttk.Style(self)
        if dark:
            preferred = ("clam", "alt", "default")
        elif sys.platform == "darwin":
            preferred = ("aqua", "clam", "default")
        else:
            preferred = ("vista", "winnative", "xpnative", "clam")
        for theme_name in preferred:
            if theme_name in style.theme_names():
                try:
                    style.theme_use(theme_name)
                    break
                except tk.TclError:
                    continue

        p = DARK_PALETTE if dark else LIGHT_PALETTE
        try:
            self.option_add("*TCombobox*Listbox.background", p["surface"])
            self.option_add("*TCombobox*Listbox.foreground", p["fg"])
            self.option_add("*TCombobox*Listbox.selectBackground", p["select_bg"])
            self.option_add("*TCombobox*Listbox.selectForeground", p["select_fg"])
        except tk.TclError:
            pass

        style.configure(
            ".", font=(UI_FONT, 9), background=p["bg"], foreground=p["fg"],
            bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"],
            troughcolor=p["bg"], focuscolor=p["border"]
        )
        style.configure("TFrame", background=p["bg"])
        style.configure("TLabelframe", background=p["bg"], foreground=p["fg"],
                        bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"])
        style.configure("TLabelframe.Label", font=(UI_FONT, 9, "bold"), background=p["bg"], foreground=p["fg"])
        style.configure("TLabel", font=(UI_FONT, 9), background=p["bg"], foreground=p["fg"])
        style.configure("Muted.TLabel", font=(UI_FONT, 9), background=p["bg"], foreground=p["fg_muted"])
        style.configure("Status.TLabel", font=(UI_FONT, 9), background=p["bg"], foreground=p["fg"])
        style.configure("TCheckbutton", background=p["bg"], foreground=p["fg"], font=(UI_FONT, 9))
        style.configure("TButton", font=(UI_FONT, 9), padding=(8, 4))
        style.configure("TNotebook", background=p["bg"], bordercolor=p["border"],
                        lightcolor=p["border"], darkcolor=p["border"])
        style.configure("TNotebook.Tab", font=(UI_FONT, 9), padding=(12, 5))
        style.configure("Treeview", font=(UI_FONT, 9), rowheight=24,
                        background=p["surface"], fieldbackground=p["surface"], foreground=p["fg"],
                        bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"])
        style.configure("Treeview.Heading", font=(UI_FONT, 9, "bold"))
        style.configure("TSeparator", background=p["border"])

        if dark:
            style.configure(
                "TButton", background=p["surface_alt"], foreground=p["fg"],
                bordercolor=p["border"], lightcolor=p["surface_alt"], darkcolor=p["surface_alt"],
                focuscolor=p["border"], relief="flat", borderwidth=1
            )
            style.map("TButton",
                      background=[("active", "#38383c"), ("pressed", "#44444a"), ("disabled", p["bg"])],
                      foreground=[("disabled", "#6e6e73")],
                      bordercolor=[("active", "#55555c")])
            style.configure(
                "TEntry", fieldbackground=p["surface"], foreground=p["fg"],
                insertcolor=p["fg"], bordercolor=p["border"],
                lightcolor=p["border"], darkcolor=p["border"],
                selectbackground=p["select_bg"], selectforeground=p["select_fg"]
            )
            style.map("TEntry", bordercolor=[("focus", p["accent"])])
            style.configure(
                "TCombobox", fieldbackground=p["surface"], background=p["surface_alt"],
                foreground=p["fg"], arrowcolor=p["fg_muted"], bordercolor=p["border"],
                lightcolor=p["border"], darkcolor=p["border"],
                selectbackground=p["surface"], selectforeground=p["fg"], padding=(6, 4)
            )
            style.map("TCombobox",
                      fieldbackground=[("readonly", p["surface"])],
                      foreground=[("readonly", p["fg"])],
                      selectbackground=[("readonly", p["surface"])],
                      selectforeground=[("readonly", p["fg"])],
                      bordercolor=[("focus", p["accent"])])
            style.configure(
                "TNotebook.Tab", background=p["surface_alt"], foreground=p["fg_muted"],
                bordercolor=p["border"], lightcolor=p["surface_alt"], darkcolor=p["surface_alt"],
                focuscolor=p["surface_alt"]
            )
            style.map("TNotebook.Tab",
                      background=[("selected", p["bg"]), ("active", "#333337")],
                      foreground=[("selected", p["fg"]), ("active", p["fg"])],
                      lightcolor=[("selected", p["border"])],
                      darkcolor=[("selected", p["border"])])
            style.configure(
                "Treeview.Heading", background=p["surface_alt"], foreground=p["fg"],
                bordercolor=p["border"], lightcolor=p["surface_alt"], darkcolor=p["surface_alt"],
                relief="flat"
            )
            style.map("Treeview.Heading", background=[("active", "#38383c")])
            style.map("Treeview", background=[("selected", p["select_bg"])], foreground=[("selected", p["select_fg"])])
            style.configure(
                "TCheckbutton", indicatorbackground=p["surface"], indicatorforeground=p["fg"],
                bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"],
                focuscolor=p["bg"]
            )
            style.map("TCheckbutton", background=[("active", p["bg"])], foreground=[("active", p["fg"])],
                      indicatorbackground=[("selected", p["accent"])], indicatorforeground=[("selected", "#ffffff")])
            for sb_style in ("Vertical.TScrollbar", "Horizontal.TScrollbar", "TScrollbar"):
                style.configure(
                    sb_style, troughcolor=p["surface"], background="#3c3c40",
                    bordercolor=p["surface"], lightcolor="#3c3c40", darkcolor="#3c3c40",
                    arrowcolor=p["fg_muted"], gripcount=0, relief="flat"
                )
                style.map(sb_style, background=[("active", "#525258"), ("pressed", "#65656c")])
            style.configure(
                "Horizontal.TProgressbar", troughcolor=p["surface"], background=p["accent"],
                bordercolor=p["border"], lightcolor=p["accent"], darkcolor=p["accent"]
            )
            style.configure("TPanedwindow", background=p["bg"])
            style.configure("Sash", sashthickness=5, sashrelief="flat", gripcount=0,
                            background=p["bg"], bordercolor=p["bg"], lightcolor=p["bg"], darkcolor=p["bg"])

    def apply_theme(self, mode="light"):
        mode_norm = (mode or "light").strip().lower()
        if mode_norm not in ("light", "dark", "system"):
            mode_norm = "light"
        is_dark = _detect_system_dark() if mode_norm == "system" else (mode_norm == "dark")
        self.dark_mode = is_dark
        self.palette = dict(DARK_PALETTE if is_dark else LIGHT_PALETTE)
        if hasattr(self, "theme_var"):
            self.theme_var.set(mode_norm)
        if hasattr(self, "v_theme"):
            self.v_theme.set(mode_norm.title())
        if hasattr(self, "dark_menu_var"):
            self.dark_menu_var.set(is_dark)
        self.cfg["theme"] = mode_norm

        p = self.palette
        self.configure(background=p["bg"])
        self._configure_styles(dark=is_dark)
        self._set_win_titlebar_dark(self, is_dark)

        # Update top menu bar (Windows/Linux custom bar + all popup menus)
        if hasattr(self, "menubar_bar"):
            self.menubar_bar.configure(background=p["menu_bg"])
        if hasattr(self, "menubar_sep"):
            self.menubar_sep.configure(background=p["border"])
        for mb in getattr(self, "_menubuttons", []):
            try:
                mb.configure(
                    background=p["menu_bg"], foreground=p["menu_fg"],
                    activebackground=p["surface_alt"], activeforeground=p["fg"]
                )
            except tk.TclError:
                pass
        for menu in getattr(self, "_menus", []):
            try:
                menu.configure(
                    background=p["menu_bg"], foreground=p["menu_fg"],
                    activebackground=p["select_bg"], activeforeground=p["select_fg"],
                    activeborderwidth=0
                )
            except tk.TclError:
                pass

        if hasattr(self, "tbl_list"):
            self.tbl_list.configure(
                background=p["surface"], foreground=p["fg"],
                selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                highlightbackground=p["border"], highlightcolor=p["accent"]
            )
        if hasattr(self, "canvas"):
            self.canvas.configure(background=p["canvas_bg"], highlightbackground=p["border"])
        for tw_name in ("guide_txt", "q_txt", "ans_txt", "cf_box", "hw_guide_txt"):
            tw = getattr(self, tw_name, None)
            if tw is not None:
                bg = p["surface_alt"] if tw_name == "cf_box" else p["surface"]
                tw.configure(
                    background=bg, foreground=p["fg"], insertbackground=p["fg"],
                    selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                    highlightbackground=p["border"], highlightcolor=p["accent"]
                )
        if hasattr(self, "hw_guide_txt"):
            self._configure_hw_guide_tags(is_dark)
        if hasattr(self, "ans_txt"):
            exam_formatter.configure_exam_tags(self.ans_txt, dark_mode=is_dark)
        if hasattr(self, "composer_outer"):
            self.composer_outer.configure(background=p["surface"], highlightbackground=p["composer_border"])
        if hasattr(self, "composer_bar"):
            self.composer_bar.configure(background=p["surface_alt"])
        if hasattr(self, "composer_sep"):
            self.composer_sep.configure(background=p["border"])
        if hasattr(self, "composer_hint"):
            self.composer_hint.configure(background=p["surface_alt"], foreground=p["fg_muted"])
        if hasattr(self, "text_cont"):
            self.text_cont.configure(background=p["surface"], highlightbackground=p["border"])
        for lbl_name in ("load_lbl", "zoom_lbl", "metrics_lbl", "schema_hint_lbl", "cheat_hint_lbl", "cheat_active_tbl_lbl", "model_lbl", "schema_sum_lbl"):
            lbl = getattr(self, lbl_name, None)
            if lbl is not None:
                lbl.configure(foreground=p["fg_muted"])
        if hasattr(self, "status_lbl"):
            self.status_lbl.configure(foreground=p["fg"])
        if hasattr(self, "cf_name_lbl"):
            self.cf_name_lbl.configure(foreground=p["fg"])
        if hasattr(self, "model_warn_bar") and hasattr(self, "model_warn_lbl"):
            self.model_warn_bar.configure(background=p["pill_warn_bg"], highlightbackground=p["pill_warn_outline"])
            self.model_warn_lbl.configure(background=p["pill_warn_bg"], foreground=p["pill_warn_fg"])
        if hasattr(self, "cheat_tv"):
            self._refresh_cheats()
        if hasattr(self, "schema_tv"):
            self._refresh_schema_summary()
        if hasattr(self, "current_model") and self.current_model and self.current_model[0]:
            self._render_current_model()

    def _toggle_dark_mode(self):
        target = "dark" if not self.dark_mode else "light"
        self.apply_theme(target)
        self._save_cfg()

    def _build_menu(self):
        menubar = tk.Menu(self)
        accel_o = "Cmd+O" if sys.platform == "darwin" else "Ctrl+O"

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Add Data / Workbook Files...", accelerator=accel_o, command=self.add_files)
        file_menu.add_command(label="Save Transcript...", command=self.save_chat)
        file_menu.add_command(label="Export Drag Guide...", command=lambda: self._save_text(self.guide_txt.get("1.0", "end"), "tableau_guide.txt"))
        file_menu.add_command(label="Export Tableau Workbook (.twbx)...", command=self.build_and_open_twbx)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._on_close)
        menubar.add_cascade(label="File", menu=file_menu)

        edit_menu = tk.Menu(menubar, tearoff=0)
        edit_menu.add_command(label="Copy Latest Answer", command=lambda: self._copy(self._answer_text()))
        edit_menu.add_command(label="Copy Steps Only", command=self._copy_steps)
        edit_menu.add_command(label="Copy Formula", command=self._copy_formula)
        edit_menu.add_separator()
        edit_menu.add_command(label="Clear Conversation", command=self.clear_chat)
        menubar.add_cascade(label="Edit", menu=edit_menu)

        view_menu = tk.Menu(menubar, tearoff=0)
        view_menu.add_command(label="Data Model", command=lambda: self.nb.select(0))
        view_menu.add_command(label="Exam Assistant", command=lambda: self.nb.select(1))
        view_menu.add_command(label="Formula Reference", command=lambda: self.nb.select(3))
        view_menu.add_command(label="Settings", command=lambda: self.nb.select(2))
        view_menu.add_separator()
        view_menu.add_checkbutton(label="Dark Mode", variable=self.dark_menu_var, command=self._toggle_dark_mode)
        theme_sub = tk.Menu(view_menu, tearoff=0)
        theme_sub.add_command(label="Light", command=lambda: (self.apply_theme("light"), self._save_cfg()))
        theme_sub.add_command(label="Dark", command=lambda: (self.apply_theme("dark"), self._save_cfg()))
        theme_sub.add_command(label="Match System", command=lambda: (self.apply_theme("system"), self._save_cfg()))
        view_menu.add_cascade(label="Theme", menu=theme_sub)
        view_menu.add_separator()
        view_menu.add_command(label="Verified Facts...", command=self.show_facts)
        view_menu.add_command(label="Workbook Details (.twb/.twbx)...", command=self.show_workbook_inspector)
        view_menu.add_command(label="Data Cleaning Log...", command=self.show_cleaning_log)
        menubar.add_cascade(label="View", menu=view_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(
            label="Recommended Models & LM Studio Guide...",
            command=self._open_hw_guide
        )
        help_menu.add_separator()
        help_menu.add_command(
            label="About",
            command=lambda: messagebox.showinfo(
                APP_NAME,
                f"{APP_NAME}\n\nOffline Tableau data-modeling and exam assistant powered by pandas and local LM Studio."
            )
        )
        menubar.add_cascade(label="Help", menu=help_menu)

        self._menus = [menubar, file_menu, edit_menu, view_menu, theme_sub, help_menu]
        self._menubuttons = []
        if sys.platform == "darwin":
            self.config(menu=menubar)
        else:
            self.menubar_bar = tk.Frame(self, background=self.palette["menu_bg"], height=26)
            self.menubar_bar.pack(side="top", fill="x")
            for label, sub in (("File", file_menu), ("Edit", edit_menu), ("View", view_menu), ("Help", help_menu)):
                mb = tk.Menubutton(
                    self.menubar_bar, text=label, menu=sub,
                    font=(UI_FONT, 9), relief="flat", borderwidth=0, highlightthickness=0,
                    padx=9, pady=4,
                    background=self.palette["menu_bg"], foreground=self.palette["menu_fg"],
                    activebackground=self.palette["surface_alt"], activeforeground=self.palette["fg"]
                )
                mb.pack(side="left")
                self._menubuttons.append(mb)
            self.menubar_sep = tk.Frame(self, background=self.palette["border"], height=1)
            self.menubar_sep.pack(side="top", fill="x")

    def report_callback_exception(self, exc, val, tb):
        """Show (and log) any error inside a button/callback instead of failing silently."""
        text = "".join(traceback.format_exception(exc, val, tb))
        log_error(text)
        messagebox.showerror(APP_NAME, f"Something went wrong:\n\n{val}\n\nDetails saved to:\n{LOG_PATH}")

    # ------------------------------------------------------------------ plumbing
    def post(self, fn):
        """Thread-safe: run fn on the UI thread."""
        self.q.put(fn)

    def _drain(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, f"Unexpected problem: {e}")
        try:
            if self.winfo_exists():
                self._drain_id = self.after(100, self._drain)
        except tk.TclError:
            pass

    def destroy(self):
        if getattr(self, "_drain_id", None):
            try:
                self.after_cancel(self._drain_id)
            except tk.TclError:
                pass
            self._drain_id = None
        super().destroy()

    def _on_close(self):
        self._save_cfg()
        self.destroy()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        # Pack bottom status bar FIRST so it is never clipped on smaller screens
        status_bar = ttk.Frame(self, padding=(8, 3))
        status_bar.pack(fill="x", side="bottom")
        self.status_lbl = ttk.Label(status_bar, text="Ready", style="Status.TLabel")
        self.status_lbl.pack(side="left")
        self.metrics_lbl = ttk.Label(status_bar, text="", foreground="#5a5a5a", font=(UI_FONT, 9))
        self.metrics_lbl.pack(side="right")
        ttk.Separator(self, orient="horizontal").pack(fill="x", side="bottom")

        main_pw = ttk.PanedWindow(self, orient="horizontal")
        main_pw.pack(fill="both", expand=True, padx=6, pady=(6, 4))

        # Left Pane: Dataset Explorer
        left = ttk.LabelFrame(main_pw, text="Dataset Explorer (Selected = Active)", padding=6)
        main_pw.add(left, weight=0)

        list_frame = ttk.Frame(left)
        list_frame.pack(fill="both", expand=True)
        self.tbl_list = tk.Listbox(
            list_frame, selectmode=tk.EXTENDED, exportselection=False, width=30, height=18,
            font=(UI_FONT, 9), relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=self.palette["border"], highlightcolor=self.palette["accent"],
            selectbackground=self.palette["select_bg"], selectforeground=self.palette["select_fg"]
        )
        tbl_sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.tbl_list.yview)
        self.tbl_list.configure(yscrollcommand=tbl_sb.set)
        tbl_sb.pack(side="right", fill="y")
        self.tbl_list.pack(side="left", fill="both", expand=True)
        self.tbl_list.bind("<<ListboxSelect>>", self._on_table_select)

        btn_grid = ttk.Frame(left)
        btn_grid.pack(fill="x", pady=(6, 2))
        ttk.Button(btn_grid, text="Add Files...", command=self.add_files).pack(fill="x", pady=2)
        ttk.Button(btn_grid, text="Preview Table...", command=self.preview).pack(fill="x", pady=2)
        ttk.Button(btn_grid, text="Cleaning Log...", command=self.show_cleaning_log).pack(fill="x", pady=2)
        ttk.Button(btn_grid, text="Remove Selected", command=self.remove_selected).pack(fill="x", pady=2)

        self.load_lbl = ttk.Label(
            left, text="Add CSV, Excel, .twb, or .twbx files to begin.",
            wraplength=220, foreground="#5a5a5a", font=("Segoe UI", 9)
        )
        self.load_lbl.pack(fill="x", pady=(6, 0))

        # Right Pane: Workspace Notebook
        right = ttk.Frame(main_pw)
        main_pw.add(right, weight=1)
        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        self._tab_model(nb)
        self._tab_ask(nb)
        self._tab_settings(nb)
        self._tab_cheats(nb)
        self._refresh_cheats()

    def _tab_model(self, nb):
        f = ttk.Frame(nb, padding=8)
        nb.add(f, text="Data Model")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Button(top, text="Generate Schema & Guide", command=self.generate_schema).pack(side="left")
        ttk.Separator(top, orient="vertical").pack(side="left", fill="y", padx=8, pady=2)
        ttk.Button(top, text="Fit", width=6, command=self.fit_to_screen).pack(side="left", padx=2)
        ttk.Button(top, text="Zoom +", width=8, command=self.zoom_in).pack(side="left", padx=2)
        ttk.Button(top, text="Zoom -", width=8, command=self.zoom_out).pack(side="left", padx=2)
        ttk.Button(top, text="100%", width=6, command=self.reset_view).pack(side="left", padx=2)
        self.zoom_lbl = ttk.Label(top, text="100%", foreground="#5a5a5a", width=9)
        self.zoom_lbl.pack(side="left", padx=4)
        self.model_lbl = ttk.Label(top, text="", foreground="#323130")
        self.model_lbl.pack(side="left", padx=8)

        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True, pady=(8, 0))
        cf = ttk.Frame(pw)
        pw.add(cf, weight=3)
        self.canvas = tk.Canvas(cf, background="#fafafa", highlightthickness=1, highlightbackground="#d1d5db")
        xs = ttk.Scrollbar(cf, orient="horizontal", command=self.canvas.xview)
        ys = ttk.Scrollbar(cf, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        xs.pack(side="bottom", fill="x")
        ys.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<MouseWheel>", self._on_canvas_mousewheel)
        self.canvas.bind("<Configure>", self._on_canvas_resize)

        gf = ttk.LabelFrame(pw, text="Tableau Data Source Steps", padding=6)
        pw.add(gf, weight=2)
        self.model_warn_bar = tk.Frame(
            gf, background=self.palette["pill_warn_bg"],
            highlightbackground=self.palette["pill_warn_outline"], highlightthickness=1
        )
        self.model_warn_lbl = tk.Label(
            self.model_warn_bar, text="", justify="left", anchor="w", wraplength=860,
            background=self.palette["pill_warn_bg"], foreground=self.palette["pill_warn_fg"],
            font=(UI_FONT, 9), padx=8, pady=5
        )
        self.model_warn_lbl.pack(fill="x", expand=True)
        self.guide_txt = tk.Text(
            gf, height=8, wrap="word", font=(MONO_FONT, 9),
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=self.palette["border"], highlightcolor=self.palette["accent"]
        )
        self.guide_txt.pack(fill="both", expand=True)
        bf = ttk.Frame(gf)
        bf.pack(fill="x", pady=(6, 0))
        ttk.Button(bf, text="Copy Guide", command=lambda: self._copy(self.guide_txt.get("1.0", "end").strip())).pack(side="left")
        ttk.Button(bf, text="Save Guide...", command=lambda: self._save_text(self.guide_txt.get("1.0", "end"), "tableau_guide.txt")).pack(side="left", padx=6)
        self.export_bridge_btn = ttk.Button(
            bf, text="Export Bridge Table...", command=self.export_bridge_table, state="disabled"
        )
        self.export_bridge_btn.pack(side="left", padx=2)
        self.build_twbx_model_btn = ttk.Button(
            bf, text="Build .twbx (Tableau)...", command=self.build_and_open_twbx
        )
        self.build_twbx_model_btn.pack(side="left", padx=6)
        self.detailed_guide_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            bf, text="Show detailed reasons",
            variable=self.detailed_guide_var,
            command=self._refresh_guide_only
        ).pack(side="right")

    def _tab_ask(self, nb):
        f = ttk.Frame(nb, padding=8)
        nb.add(f, text="Exam Assistant")

        # 1. TOP: Compact Collapsible Schema Summary (tables, join keys, row counts before Solve)
        self.schema_sum_frame = ttk.LabelFrame(f, text="Active Schema Summary", padding=6)
        self.schema_sum_frame.pack(side="top", fill="x", pady=(0, 6))

        sum_hdr = ttk.Frame(self.schema_sum_frame)
        sum_hdr.pack(fill="x")
        self.schema_sum_lbl = ttk.Label(
            sum_hdr,
            text="No tables selected. Add CSV, Excel, or .twb/.twbx files in Dataset Explorer.",
            foreground="#5a5a5a", font=("Segoe UI", 9, "bold")
        )
        self.schema_sum_lbl.pack(side="left")
        self.wb_inspect_btn = ttk.Button(
            sum_hdr, text="Workbook Details...",
            command=self.show_workbook_inspector, state="disabled"
        )
        self.wb_inspect_btn.pack(side="right", padx=(4, 0))
        self.schema_toggle_btn = ttk.Button(
            sum_hdr, text="Hide", width=8,
            command=self._toggle_schema_summary
        )
        self.schema_toggle_btn.pack(side="right", padx=4)

        self.schema_sum_body = ttk.Frame(self.schema_sum_frame)
        self.schema_sum_body.pack(fill="x", pady=(4, 0))

        tv_wrap = ttk.Frame(self.schema_sum_body)
        tv_wrap.pack(fill="x")
        sum_cols = ("table", "role", "rows", "cols", "keys", "joins")
        self.schema_tv = ttk.Treeview(tv_wrap, columns=sum_cols, show="headings", height=3)
        self.schema_tv.heading("table", text="Table")
        self.schema_tv.heading("role", text="Role")
        self.schema_tv.heading("rows", text="Rows")
        self.schema_tv.heading("cols", text="Cols")
        self.schema_tv.heading("keys", text="Primary / Foreign Keys")
        self.schema_tv.heading("joins", text="Detected Join Keys & Cardinality")

        self.schema_tv.column("table", width=135, anchor="w")
        self.schema_tv.column("role", width=90, anchor="w")
        self.schema_tv.column("rows", width=70, anchor="e")
        self.schema_tv.column("cols", width=44, anchor="e")
        self.schema_tv.column("keys", width=190, anchor="w")
        self.schema_tv.column("joins", width=310, anchor="w")

        sum_ysb = ttk.Scrollbar(tv_wrap, orient="vertical", command=self.schema_tv.yview)
        self.schema_tv.configure(yscrollcommand=sum_ysb.set)
        sum_ysb.pack(side="right", fill="y")
        self.schema_tv.pack(side="left", fill="x", expand=True)
        self.schema_tv.bind("<Double-1>", self._on_schema_row_dblclick)

        self.schema_hint_lbl = ttk.Label(
            self.schema_sum_body,
            text="Double-click a table row to inspect columns and insert [Field] names.",
            foreground="#605e5c", font=(UI_FONT, 8)
        )
        self.schema_hint_lbl.pack(anchor="w", pady=(2, 0))

        # 2. BOTTOM: Pack ChatGPT/Claude-style Prompt Composer FIRST so it is ALWAYS visible
        self.composer_outer = tk.Frame(
            f, background="#ffffff", highlightbackground="#b8c0cc",
            highlightthickness=1, bd=0
        )
        self.composer_outer.pack(side="bottom", fill="x", pady=(6, 0))

        self.q_txt = tk.Text(
            self.composer_outer, height=3, wrap="word", font=(UI_FONT, 10),
            background="#ffffff", foreground="#1f2328", relief="flat",
            borderwidth=0, highlightthickness=0, padx=10, pady=8
        )
        self.q_txt.pack(fill="x")
        self.q_txt.bind("<Return>", self._on_chat_enter)
        self.q_txt.bind("<Control-Return>", lambda _e: (self.solve(), "break")[1])
        if sys.platform == "darwin":
            self.q_txt.bind("<Command-Return>", lambda _e: (self.solve(), "break")[1])

        self.composer_bar = tk.Frame(self.composer_outer, background="#f6f8fa", padx=8, pady=5)
        self.composer_bar.pack(fill="x")
        self.composer_sep = tk.Frame(self.composer_outer, background="#e5e7eb", height=1)
        self.composer_sep.pack(fill="x", before=self.composer_bar)

        quick_prompts = [
            ("Shelf Placement", "Where exactly do I drag each field on the Tableau canvas?"),
            ("Formula", "What is the exact Calculated Field formula for this task?"),
            ("Fix Error", "I got an error in Tableau while following these steps. How do I fix it?"),
            ("Explain", "Can you explain the steps, LOD/table calc settings, and filter order in detail?"),
        ]
        for label, q_text in quick_prompts:
            ttk.Button(
                self.composer_bar, text=label,
                command=lambda qt=q_text: self._send_quick_prompt(qt)
            ).pack(side="left", padx=(0, 4))

        self.composer_hint = ttk.Label(
            self.composer_bar, text="Enter to send | Shift+Enter for newline",
            foreground="#605e5c", background="#f6f8fa", font=(UI_FONT, 8)
        )
        self.composer_hint.pack(side="left", padx=6)

        self.solve_btn = ttk.Button(self.composer_bar, text="Send / Solve", width=13, command=self.solve)
        self.solve_btn.pack(side="right")
        self.stop_btn = ttk.Button(self.composer_bar, text="Stop", width=7, command=self.stop, state="disabled")
        self.stop_btn.pack(side="right", padx=(0, 6))
        self.pbar = ttk.Progressbar(self.composer_bar, maximum=1000, mode="determinate", length=140)
        self.pbar.pack(side="right", padx=(0, 8))

        # 3. MIDDLE: ChatGPT/Claude-style Conversation Stream (expands to fill remaining space)
        chat_wrap = ttk.Frame(f)
        chat_wrap.pack(fill="both", expand=True)

        tb_bar = ttk.Frame(chat_wrap)
        tb_bar.pack(fill="x", pady=(0, 4))
        ttk.Button(tb_bar, text="New Chat", command=self.clear_chat).pack(side="left")
        ttk.Button(tb_bar, text="Copy Answer", command=lambda: self._copy(self._answer_text())).pack(side="left", padx=(6, 0))
        ttk.Button(tb_bar, text="Copy Steps", command=self._copy_steps).pack(side="left", padx=4)
        ttk.Button(tb_bar, text="Copy Formula", command=self._copy_formula).pack(side="left", padx=4)
        self.build_twbx_chat_btn = ttk.Button(
            tb_bar, text="Build .twbx (Tableau)...", command=self.build_and_open_twbx
        )
        self.build_twbx_chat_btn.pack(side="left", padx=4)
        ttk.Button(tb_bar, text="Save...", command=self.save_chat).pack(side="right")
        ttk.Button(tb_bar, text="Verified Facts...", command=self.show_facts).pack(side="right", padx=4)

        self.text_cont = tk.Frame(chat_wrap, background="#ffffff", highlightbackground="#d1d5db", highlightthickness=1)
        self.text_cont.pack(fill="both", expand=True)

        self.ans_txt = tk.Text(
            self.text_cont, wrap="word", font=(UI_FONT, 10), state="disabled",
            background="#ffffff", foreground="#1f2328", relief="flat",
            borderwidth=0, highlightthickness=0, padx=16, pady=12
        )
        exam_formatter.configure_exam_tags(self.ans_txt, dark_mode=self.dark_mode)
        ans_sb = ttk.Scrollbar(self.text_cont, orient="vertical", command=self.ans_txt.yview)
        self.ans_txt.configure(yscrollcommand=ans_sb.set)
        ans_sb.pack(side="right", fill="y")
        self.ans_txt.pack(side="left", fill="both", expand=True)

        self.ans_txt.config(state="normal")
        self.ans_txt.insert("end", "Tableau Practical Exam Assistant\n\n", ("h_task",))
        self.ans_txt.insert(
            "end",
            "Ask any Tableau practical exam question below (charts, LOD expressions, table calculations, filters, or joins).\n"
            "All numbers and fields are verified against your active tables with pandas before answering.\n\n"
            + "─" * 72 + "\n",
            ("base",)
        )
        self.ans_txt.config(state="disabled")

        self.check_lbl = ttk.Label(chat_wrap, text="", wraplength=900, font=(UI_FONT, 9))
        self.check_lbl.pack(fill="x", pady=(4, 0))

    def _tab_settings(self, nb):
        f = ttk.Frame(nb, padding=14)
        nb.add(f, text="Settings")
        self.v_url = tk.StringVar(value=self.cfg["base_url"])
        self.v_model = tk.StringVar(value=self.cfg["model"])
        self.v_key = tk.StringVar(value=self.cfg["api_key"])
        self.v_max = tk.StringVar(value=str(self.cfg["max_tokens"]))
        self.v_facts = tk.StringVar(value=str(self.cfg["facts_budget"]))
        self.v_to = tk.StringVar(value=str(self.cfg["timeout"]))
        self.v_theme = tk.StringVar(value=str(self.cfg.get("theme", "light")).title())

        grp = ttk.LabelFrame(f, text="Local LM Studio Connection & Appearance", padding=12)
        grp.pack(fill="x", anchor="n")
        rows = [
            ("LM Studio API URL", self.v_url, "Default: http://localhost:1234/v1"),
            ("Model Name", self.v_model, "Use 'Auto-detect model' to pick the loaded model"),
            ("API Key", self.v_key, "Optional for local LM Studio servers"),
            ("Max Output Tokens", self.v_max, "Recommended: 1800+ for reasoning models"),
            ("Facts Budget (chars)", self.v_facts, "Lower if the model context window is small"),
            ("Request Timeout (sec)", self.v_to, "Maximum wait time per query"),
        ]
        for i, (label, var, hint) in enumerate(rows):
            ttk.Label(grp, text=label).grid(row=i, column=0, sticky="w", pady=5)
            ttk.Entry(grp, textvariable=var, width=44).grid(row=i, column=1, padx=10, pady=5)
            ttk.Label(grp, text=hint, style="Muted.TLabel").grid(row=i, column=2, sticky="w")

        theme_row = len(rows)
        ttk.Label(grp, text="Appearance Theme").grid(row=theme_row, column=0, sticky="w", pady=5)
        theme_cb = ttk.Combobox(
            grp, textvariable=self.v_theme, values=["Light", "Dark", "System"],
            state="readonly", width=41
        )
        theme_cb.grid(row=theme_row, column=1, padx=10, pady=5, sticky="w")
        theme_cb.bind("<<ComboboxSelected>>", lambda _e: (
            self.apply_theme(self.v_theme.get()),
            self._save_cfg(),
            self.after_idle(theme_cb.selection_clear)
        ))
        ttk.Label(grp, text="Switch between Light, Dark, or OS System theme", style="Muted.TLabel").grid(row=theme_row, column=2, sticky="w")

        bf = ttk.Frame(grp)
        bf.grid(row=theme_row + 1, column=0, columnspan=3, sticky="w", pady=(12, 4))
        ttk.Button(bf, text="Test Connection", command=self.test_connection).pack(side="left")
        ttk.Button(bf, text="Save Settings", command=self._save_cfg).pack(side="left", padx=8)
        self.conn_lbl = ttk.Label(grp, text="", wraplength=880)
        self.conn_lbl.grid(row=theme_row + 2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # Hardware-aware LM Studio Recommendations
        hw_grp = ttk.LabelFrame(f, text="Recommended Models & LM Studio Settings (Based on Laptop Resources)", padding=10)
        hw_grp.pack(fill="both", expand=True, pady=(12, 0))

        hw_top = ttk.Frame(hw_grp)
        hw_top.pack(fill="x", pady=(0, 6))
        self.hw_specs = None
        self.hw_tier_labels = ["Auto (Detected)"] + [HARDWARE_TIERS[k]["label"] for k in HARDWARE_TIER_ORDER]
        self.v_hw_tier = tk.StringVar(value="Auto (Detected)")
        ttk.Label(hw_top, text="Hardware Profile:").pack(side="left")
        hw_cb = ttk.Combobox(hw_top, textvariable=self.v_hw_tier, values=self.hw_tier_labels, state="readonly", width=52)
        hw_cb.pack(side="left", padx=(6, 8))
        hw_cb.bind("<<ComboboxSelected>>", lambda _e: (
            self._render_hw_guide(),
            self.after_idle(hw_cb.selection_clear)
        ))
        ttk.Button(hw_top, text="Re-Detect PC/Mac", command=self._detect_hw_async).pack(side="left")
        ttk.Button(hw_top, text="Apply App Preset", command=self._apply_hw_preset).pack(side="left", padx=6)
        ttk.Button(hw_top, text="Copy Guide", command=lambda: self._copy(self.hw_guide_txt.get("1.0", "end"))).pack(side="left")

        self.hw_status_lbl = ttk.Label(hw_grp, text="Detecting system RAM & GPU VRAM...", style="Muted.TLabel")
        self.hw_status_lbl.pack(fill="x", pady=(0, 6))

        hw_txt_wrap = ttk.Frame(hw_grp)
        hw_txt_wrap.pack(fill="both", expand=True)
        self.hw_guide_txt = tk.Text(
            hw_txt_wrap, wrap="word", height=12, font=(MONO_FONT, 9),
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=self.palette["border"], highlightcolor=self.palette["accent"],
            padx=10, pady=8, state="disabled"
        )
        hw_sb = ttk.Scrollbar(hw_txt_wrap, orient="vertical", command=self.hw_guide_txt.yview)
        self.hw_guide_txt.configure(yscrollcommand=hw_sb.set)
        hw_sb.pack(side="right", fill="y")
        self.hw_guide_txt.pack(side="left", fill="both", expand=True)
        self._configure_hw_guide_tags(self.dark_mode)
        self._detect_hw_async()

    def _selected_hw_tier_key(self):
        sel = self.v_hw_tier.get() if hasattr(self, "v_hw_tier") else "Auto (Detected)"
        for k in HARDWARE_TIER_ORDER:
            if HARDWARE_TIERS[k]["label"] == sel:
                return k
        if self.hw_specs and self.hw_specs.get("tier") in HARDWARE_TIERS:
            return self.hw_specs["tier"]
        return "mid"

    def _configure_hw_guide_tags(self, dark=False):
        if not hasattr(self, "hw_guide_txt"):
            return
        acc = "#60a5fa" if dark else "#0969da"
        ok = "#4ade80" if dark else "#116329"
        warn = "#fbbf24" if dark else "#9a6700"
        self.hw_guide_txt.tag_configure("hw_head", font=(UI_FONT, 10, "bold"), foreground=acc)
        self.hw_guide_txt.tag_configure("hw_tier", font=(UI_FONT, 10, "bold"), foreground=ok)
        self.hw_guide_txt.tag_configure("hw_tip", font=(UI_FONT, 9, "bold"), foreground=warn)

    def _render_hw_guide(self):
        if not hasattr(self, "hw_guide_txt"):
            return
        tier_key = self._selected_hw_tier_key()
        specs_to_show = self.hw_specs if self.v_hw_tier.get() == "Auto (Detected)" else None
        text = format_hardware_recommendation(tier_key, specs=specs_to_show)
        self.hw_guide_txt.config(state="normal")
        self.hw_guide_txt.delete("1.0", "end")
        for line in text.splitlines():
            tag = ()
            if line.startswith("TIER:"):
                tag = ("hw_tier",)
            elif line.startswith(("1. ", "2. ", "3. ")):
                tag = ("hw_head",)
            elif line.startswith(("TIP:", "Heads up:")):
                tag = ("hw_tip",)
            self.hw_guide_txt.insert("end", line + "\n", tag)
        self.hw_guide_txt.config(state="disabled")

    def _detect_hw_async(self):
        if hasattr(self, "hw_status_lbl"):
            self.hw_status_lbl.config(text="Detecting system RAM & GPU VRAM...")

        def work():
            specs = detect_hardware_specs()
            def apply_ui():
                try:
                    if not self.winfo_exists():
                        return
                    self.hw_specs = specs
                    tier_lbl = HARDWARE_TIERS[specs["tier"]]["label"]
                    vram_txt = (
                        f"~{specs['vram_gb']:.1f} GB Metal"
                        if specs.get("is_apple_silicon")
                        else (f"{specs['vram_gb']:.1f} GB VRAM" if specs.get("vram_gb", 0) > 0 else "No dGPU detected")
                    )
                    if hasattr(self, "hw_status_lbl"):
                        self.hw_status_lbl.config(
                            text=f"Detected: {specs['os']} | {specs['ram_gb']:.1f} GB RAM | {specs['gpu_name']} ({vram_txt})  ->  {tier_lbl}"
                        )
                    self._render_hw_guide()
                except tk.TclError:
                    pass
            self.post(apply_ui)

        threading.Thread(target=work, daemon=True).start()

    def _apply_hw_preset(self):
        tier_key = self._selected_hw_tier_key()
        info = HARDWARE_TIERS[tier_key]
        preset = info["app_preset"]
        self.v_max.set(str(preset["max_tokens"]))
        self.v_facts.set(str(preset["facts_budget"]))
        self.v_to.set(str(preset["timeout"]))
        self._save_cfg()
        if hasattr(self, "conn_lbl"):
            self.conn_lbl.config(
                text=f"Applied {tier_key.title()} app preset (Max tokens={preset['max_tokens']}, Facts={preset['facts_budget']}, Timeout={preset['timeout']}s).",
                foreground=self.palette["ok_fg"]
            )

    def _open_hw_guide(self):
        self.nb.select(2)
        self._detect_hw_async()

    def _tab_cheats(self, nb):
        f = ttk.Frame(nb, padding=8)
        nb.add(f, text="Formula Reference")

        top = ttk.Frame(f)
        top.pack(fill="x", pady=(0, 8))

        ttk.Label(top, text="Filter:", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.cheat_search_var = tk.StringVar()
        self.cheat_search_var.trace_add("write", lambda *_: self._refresh_cheats())
        s_entry = ttk.Entry(top, textvariable=self.cheat_search_var, width=24)
        s_entry.pack(side="left", padx=(4, 12))

        ttk.Label(top, text="Category:", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.cheat_cat_var = tk.StringVar(value=exam_formatter.FORMULA_CATEGORIES[0])
        cat_cb = ttk.Combobox(
            top, textvariable=self.cheat_cat_var, values=exam_formatter.FORMULA_CATEGORIES,
            state="readonly", width=26
        )
        cat_cb.pack(side="left", padx=(4, 12))
        cat_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_cheats())

        self.cheat_active_tbl_lbl = ttk.Label(
            top, text="Active dataset: None", foreground="#5a5a5a", font=("Segoe UI", 9)
        )
        self.cheat_active_tbl_lbl.pack(side="left", padx=4)

        ttk.Button(top, text="Validate Fields", command=self._refresh_cheats).pack(side="right")

        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True)

        tree_frame = ttk.Frame(pw)
        pw.add(tree_frame, weight=3)

        cols = ("category", "name", "formula", "status", "purpose")
        self.cheat_tv = ttk.Treeview(tree_frame, columns=cols, show="headings", height=9)
        self.cheat_tv.heading("category", text="Category")
        self.cheat_tv.heading("name", text="Formula Name")
        self.cheat_tv.heading("formula", text="Tableau Formula")
        self.cheat_tv.heading("status", text="Dataset Status / Compute Using")
        self.cheat_tv.heading("purpose", text="Usage")

        self.cheat_tv.column("category", width=150, anchor="w")
        self.cheat_tv.column("name", width=190, anchor="w")
        self.cheat_tv.column("formula", width=280, anchor="w")
        self.cheat_tv.column("status", width=240, anchor="w")
        self.cheat_tv.column("purpose", width=360, anchor="w")

        ysb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.cheat_tv.yview)
        xsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.cheat_tv.xview)
        self.cheat_tv.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

        ysb.pack(side="right", fill="y")
        xsb.pack(side="bottom", fill="x")
        self.cheat_tv.pack(fill="both", expand=True)

        self.cheat_tv.bind("<<TreeviewSelect>>", self._on_cheat_select)
        self.cheat_tv.bind("<Double-1>", lambda _e: self._copy_selected_formula())

        card = ttk.LabelFrame(pw, text="Formula Details", padding=8)
        pw.add(card, weight=2)

        self.cf_name_lbl = ttk.Label(
            card, text="Select a formula above to preview and copy.",
            font=("Segoe UI", 10, "bold"), foreground="#1f2328"
        )
        self.cf_name_lbl.pack(anchor="w")

        self.cf_box = tk.Text(
            card, height=2, wrap="none", font=(MONO_FONT, 10, "bold"),
            background=self.palette["surface_alt"], foreground=self.palette["fg"],
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=self.palette["border"], highlightcolor=self.palette["accent"],
            padx=8, pady=4
        )
        self.cf_box.pack(fill="x", pady=(4, 4))

        self.cf_purpose_lbl = ttk.Label(card, text="", wraplength=920, font=("Segoe UI", 9))
        self.cf_purpose_lbl.pack(anchor="w", pady=(0, 2))

        self.cf_status_lbl = ttk.Label(card, text="", font=("Segoe UI", 9, "bold"))
        self.cf_status_lbl.pack(anchor="w", pady=(0, 6))

        c_btn_row = ttk.Frame(card)
        c_btn_row.pack(fill="x")
        ttk.Button(c_btn_row, text="Copy Formula", command=self._copy_selected_formula).pack(side="left")
        ttk.Button(c_btn_row, text="Copy with Steps", command=self._copy_formula_with_steps).pack(side="left", padx=8)
        self.cheat_hint_lbl = ttk.Label(
            c_btn_row, text="Double-click any row to copy formula syntax.",
            foreground="#605e5c", font=(UI_FONT, 8)
        )
        self.cheat_hint_lbl.pack(side="right")

    def _refresh_cheats(self):
        if not hasattr(self, "cheat_tv"):
            return
        query = self.cheat_search_var.get().strip().lower()
        cat_filter = self.cheat_cat_var.get()
        sel_tables = self.selected_tables()

        active_cols = set()
        active_tbl_names = list(sel_tables.keys())
        if active_tbl_names:
            tbl_str = ", ".join(active_tbl_names[:2])
            self.cheat_active_tbl_lbl.config(text=f"Active Table: {tbl_str}", foreground=self.palette["ok_fg"])
            for df in sel_tables.values():
                for c in df.columns:
                    active_cols.add(str(c))
        else:
            self.cheat_active_tbl_lbl.config(text="Active dataset: None (Select table on left)", foreground=self.palette["fg_muted"])

        for item in self.cheat_tv.get_children():
            self.cheat_tv.delete(item)

        matched_first = None
        for idx, item in enumerate(exam_formatter.FORMULAS):
            if cat_filter != "All Categories" and item["category"] != cat_filter:
                continue
            if query:
                full_text = f"{item['name']} {item['formula']} {item['purpose']} {item['category']}".lower()
                if query not in full_text:
                    continue

            _status_code, status_badge = exam_formatter.validate_formula_fields(item, active_cols)
            row_id = self.cheat_tv.insert("", "end", iid=str(idx), values=(
                item["category"],
                item["name"],
                item["formula"].replace("\n", " "),
                status_badge,
                item["purpose"],
            ))
            if matched_first is None:
                matched_first = row_id

        if matched_first:
            self.cheat_tv.selection_set(matched_first)
            self._on_cheat_select(None)
        else:
            self.cf_name_lbl.config(text="No formulas matched your search/filter.")
            self.cf_box.delete("1.0", "end")
            self.cf_purpose_lbl.config(text="")
            self.cf_status_lbl.config(text="")

    def _on_cheat_select(self, _e):
        sel = self.cheat_tv.selection()
        if not sel:
            return
        idx = int(sel[0])
        item = exam_formatter.FORMULAS[idx]
        sel_tables = self.selected_tables()
        active_cols = set()
        for df in sel_tables.values():
            for c in df.columns:
                active_cols.add(str(c))
        _status_code, status_badge = exam_formatter.validate_formula_fields(item, active_cols)

        self.cf_name_lbl.config(text=f"{item['name']}   [{item['category']}]")
        self.cf_box.delete("1.0", "end")
        self.cf_box.insert("1.0", item["formula"])
        self.cf_purpose_lbl.config(text=f"Purpose: {item['purpose']}")

        fg = self.palette["ok_fg"] if status_badge.startswith("Ready") else (
            self.palette["warn_fg"] if status_badge.startswith("Needs") else self.palette["accent"]
        )
        self.cf_status_lbl.config(text=f"Dataset Compatibility: {status_badge}", foreground=fg)

    def _copy_selected_formula(self):
        formula = ""
        name = "Formula"
        sel = self.cheat_tv.selection()
        if sel:
            idx = int(sel[0])
            formula = exam_formatter.FORMULAS[idx]["formula"]
            name = exam_formatter.FORMULAS[idx]["name"]
        elif hasattr(self, "cf_box"):
            formula = self.cf_box.get("1.0", "end").strip()

        if formula:
            self._copy(formula)
            self.status_lbl.config(text=f"Copied '{name}' formula to clipboard.", foreground=self.palette["ok_fg"])
        else:
            messagebox.showinfo(APP_NAME, "Select a formula in the table first.")

    def _copy_formula_with_steps(self):
        item = None
        sel = self.cheat_tv.selection()
        if sel:
            idx = int(sel[0])
            item = exam_formatter.FORMULAS[idx]

        if item:
            text = (
                f"FIELD NAME: {item['name']}\n\n"
                f"FORMULA:\n{item['formula']}\n\n"
                "STEPS IN TABLEAU:\n"
                "1. Right-click anywhere in the Data pane.\n"
                "2. Select Create Calculated Field.\n"
                f"3. Enter the field name: {item['name']}\n"
                f"4. Paste the formula:\n{item['formula']}\n"
                "5. Click OK.\n"
                "6. Drag the new field into the appropriate shelf (Rows, Columns, Marks, etc.).\n"
            )
            if item.get("compute_using"):
                text += f"\nTABLE CALCULATION CONFIGURATION:\n• {item['compute_using']}\n"
            self._copy(text)
            self.status_lbl.config(text=f"Copied '{item['name']}' with step-by-step instructions.", foreground=self.palette["ok_fg"])
        elif hasattr(self, "cf_box") and self.cf_box.get("1.0", "end").strip():
            self._copy(self.cf_box.get("1.0", "end").strip())
        else:
            messagebox.showinfo(APP_NAME, "Select a formula in the table first.")

    # ------------------------------------------------------------------ helpers
    def _copy(self, text):
        if not text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            self.update()  # Critical for Windows Tkinter clipboard commit
            self.status_lbl.config(text="Copied to clipboard.", foreground=self.palette["ok_fg"])
        except Exception:  # noqa: BLE001
            pass

    def _save_text(self, text, default):
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile=default,
                                            filetypes=[("Text", "*.txt"), ("Markdown", "*.md"), ("All files", "*.*")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

    def _answer_text(self):
        # Extract plain text of the latest assistant response
        raw = ""
        if hasattr(self, "chat_history") and self.chat_history:
            for m in reversed(self.chat_history):
                if m.get("role") == "assistant":
                    raw = m.get("content", "")
                    break
        if not raw:
            raw = getattr(self, "raw_answer", "")
        clean = exam_formatter.extract_clean_text(raw)
        return clean or self.ans_txt.get("1.0", "end").strip()

    def _set_answer(self, text):
        self.raw_answer = text
        exam_formatter.render_exam_answer(self.ans_txt, text, clear=True)

    def _copy_steps(self):
        raw = ""
        if hasattr(self, "chat_history") and self.chat_history:
            for m in reversed(self.chat_history):
                if m.get("role") == "assistant":
                    raw = m.get("content", "")
                    break
        if not raw:
            raw = getattr(self, "raw_answer", "")

        steps = exam_formatter.extract_steps(raw)
        if steps:
            self._copy(steps)
            self.status_lbl.config(text=f"Copied {len(steps.splitlines())} steps to clipboard.", foreground=self.palette["ok_fg"])
        else:
            messagebox.showinfo(APP_NAME, "No numbered steps found in the latest answer yet.")

    def _copy_formula(self):
        # 1. If user highlighted any text in the chatbox, copy it directly
        try:
            sel = self.ans_txt.get("sel.first", "sel.last").strip()
            if sel:
                self._copy(sel)
                self.status_lbl.config(text="Copied highlighted text to clipboard.", foreground=self.palette["ok_fg"])
                return
        except tk.TclError:
            pass

        # 2. Extract formula from the latest assistant response
        raw = ""
        if hasattr(self, "chat_history") and self.chat_history:
            for m in reversed(self.chat_history):
                if m.get("role") == "assistant":
                    raw = m.get("content", "")
                    break
        if not raw:
            raw = getattr(self, "raw_answer", "")

        formula = exam_formatter.extract_formula(raw)
        if formula:
            self._copy(formula)
            self.status_lbl.config(text=f"Copied formula to clipboard: {formula[:35]}...", foreground=self.palette["ok_fg"])
        else:
            messagebox.showinfo(
                APP_NAME,
                "No calculated field formula found in the latest answer (or not required).\n\n"
                "Tip: You can highlight any formula or text in the chat and click 'Copy Formula' to copy it."
            )

    def clear_chat(self):
        """Reset conversation history so user can start a completely fresh exam task."""
        self.chat_history = []
        self.raw_answer = ""
        self.last_facts = ""
        self.ans_txt.config(state="normal")
        self.ans_txt.delete("1.0", "end")
        self.ans_txt.insert("end", "Conversation cleared. Enter a new exam question below.\n\n" + "─" * 72 + "\n", ("base",))
        self.ans_txt.config(state="disabled")
        self.check_lbl.config(text="")
        self.metrics_lbl.config(text="")
        self.status_lbl.config(text="Conversation cleared. Ready.", foreground=self.palette["ok_fg"])

    def save_chat(self):
        """Export full conversation transcript to a text or markdown file."""
        text = self.ans_txt.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo(APP_NAME, "Conversation is empty.")
            return
        self._save_text(text, "tableau_exam_chat.md")

    def _on_chat_enter(self, event):
        # Shift+Enter inserts a newline; plain Enter submits like ChatGPT/Claude
        if event.state & 0x0001:
            return None
        self.solve()
        return "break"

    def _send_quick_prompt(self, text):
        """Clickable quick chip: populate question box and send immediately."""
        self.q_txt.delete("1.0", "end")
        self.q_txt.insert("1.0", text)
        self.solve()

    def _toggle_schema_summary(self):
        if self.schema_summary_visible:
            self.schema_sum_body.pack_forget()
            self.schema_toggle_btn.config(text="Show")
            self.schema_summary_visible = False
        else:
            self.schema_sum_body.pack(fill="x", pady=(4, 0))
            self.schema_toggle_btn.config(text="Hide")
            self.schema_summary_visible = True

    def _active_workbook_infos(self):
        infos = []
        seen = set()
        for name in self.selected_tables():
            wb = self.table_meta.get(name, {}).get("workbook_info")
            if wb:
                key = wb.get("source_path") or wb.get("workbook_name")
                if key not in seen:
                    seen.add(key)
                    infos.append(wb)
        return infos

    def _refresh_schema_summary(self):
        if not hasattr(self, "schema_tv"):
            return
        for item in self.schema_tv.get_children():
            self.schema_tv.delete(item)

        sel_tables = self.selected_tables()
        if not sel_tables:
            self.schema_sum_lbl.config(
                text="No tables selected. Add CSV, Excel, or .twb/.twbx files on the left.",
                foreground=self.palette["fg_muted"]
            )
            self.wb_inspect_btn.config(state="disabled")
            return

        analysis = self.model_cache.get("analysis") or {}
        rows = engine.build_schema_summary_rows(sel_tables, analysis, self.table_meta)
        total_rows = sum(r["rows"] for r in rows)
        join_count = len(analysis.get("tree", []))
        wbs = self._active_workbook_infos()
        wb_note = f" | {len(wbs)} Tableau workbook(s)" if wbs else ""

        self.schema_sum_lbl.config(
            text=f"{len(rows)} table(s) ready | {join_count} detected join(s) | {total_rows:,} total rows{wb_note}",
            foreground=self.palette["ok_fg"]
        )
        self.wb_inspect_btn.config(state="normal" if wbs else "disabled")

        for r in rows:
            self.schema_tv.insert("", "end", iid=r["table"], values=(
                r["table"],
                r["role"],
                r["rows_display"],
                r["cols"],
                r["keys"],
                r["joins"],
            ))

    def _on_schema_row_dblclick(self, _event=None):
        sel = self.schema_tv.selection()
        if not sel:
            return
        tname = sel[0]
        df = self.all_tables.get(tname)
        if df is None:
            return
        win = tk.Toplevel(self)
        win.title(f"Columns & Types - {tname}")
        win.geometry("620x420")
        self._style_popup(win)
        ttk.Label(
            win,
            text=f"{tname} ({len(df):,} rows x {len(df.columns)} cols) — Double-click a field to insert into question:",
            font=(UI_FONT, 10, "bold"), padding=8
        ).pack(anchor="w")
        tv = ttk.Treeview(win, columns=("field", "type", "unique"), show="headings")
        tv.heading("field", text="Exact Field Name")
        tv.heading("type", text="Tableau Role / Type")
        tv.heading("unique", text="Unique Values")
        tv.column("field", width=230, anchor="w")
        tv.column("type", width=180, anchor="w")
        tv.column("unique", width=110, anchor="e")
        for c in df.columns:
            nun = df[c].nunique(dropna=True) if len(df) else 0
            tv.insert("", "end", values=(str(c), engine._ttype(df[c]), f"{nun:,}"))
        tv.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        def insert_field(_e):
            fsel = tv.selection()
            if fsel:
                fname = tv.item(fsel[0], "values")[0]
                self.q_txt.insert("end", f"[{fname}] ")
                win.destroy()

        tv.bind("<Double-1>", insert_field)

    def show_workbook_inspector(self):
        wbs = self._active_workbook_infos()
        if not wbs:
            messagebox.showinfo(APP_NAME, "No .twb or .twbx workbook metadata loaded.")
            return
        win = tk.Toplevel(self)
        win.title("Tableau Workbook Inspector (.twb / .twbx)")
        win.geometry("860x540")
        txt = tk.Text(win, wrap="word", font=(MONO_FONT, 10), padx=10, pady=10)
        txt.pack(fill="both", expand=True)
        self._style_popup(win, [txt])
        lines = []
        for wb in wbs:
            lines.append("=" * 72)
            lines.append(f"WORKBOOK: {wb.get('workbook_name')}")
            if wb.get("worksheets"):
                lines.append("Worksheets: " + ", ".join(wb["worksheets"]))
            if wb.get("embedded_data_files"):
                lines.append("Embedded Data Files: " + ", ".join(wb["embedded_data_files"]))
            for ds in wb.get("datasources", []):
                lines.append("-" * 72)
                lines.append(f"Data Source: {ds.get('caption')}")
                for r in ds.get("logical_relationships", []):
                    on_txt = ", ".join(f"[{a}] = [{b}]" for a, b in r.get("on", []))
                    lines.append(f"  [Logical Noodle] {r['left_table']} <-> {r['right_table']} on {on_txt}")
                for j in ds.get("joins", []):
                    on_txt = ", ".join(f"[{a}] = [{b}]" for a, b in j.get("on", []))
                    lines.append(f"  [Physical {j['join_type']} Join] {j['left_table']} <-> {j['right_table']} on {on_txt}")
                for u in ds.get("unions", []):
                    lines.append(f"  [Union] {u.get('name')}: {', '.join(u.get('tables', []))}")
                if ds.get("calculated_fields"):
                    lines.append("  Calculated Fields:")
                    for cf in ds["calculated_fields"]:
                        lines.append(f"    • [{cf['name']}] ({cf.get('role') or cf.get('datatype')}): {cf['formula']}")
            if wb.get("parameters"):
                lines.append("  Parameters:")
                for p in wb["parameters"]:
                    lines.append(f"    • [{p['name']}] ({p.get('datatype')}): {p.get('value')}")
            lines.append("")
        txt.insert("1.0", "\n".join(lines))
        txt.config(state="disabled")

    def _style_popup(self, win, text_widgets=None):
        p = self.palette
        win.configure(background=p["bg"])
        self._set_win_titlebar_dark(win, self.dark_mode)
        for tw in (text_widgets or []):
            tw.configure(
                background=p["surface"], foreground=p["fg"], insertbackground=p["fg"],
                selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                font=(MONO_FONT, 10)
            )

    def _on_table_select(self, _event=None):
        sel_tables = self.selected_tables()
        if sel_tables:
            self._auto_model(sel_tables)
        self._refresh_schema_summary()
        self._refresh_cheats()

    def _set_progress(self, frac, text):
        self.pbar["value"] = max(0.0, min(1.0, frac)) * 1000
        self.status_lbl.config(text=text, foreground=self.palette["fg"])

    def _cfg(self):
        def num(v, d, lo, hi):
            try:
                return max(lo, min(hi, int(float(v.get()))))
            except ValueError:
                return d
        theme_val = self.v_theme.get().strip().lower() if hasattr(self, "v_theme") else self.theme_var.get()
        if theme_val not in ("light", "dark", "system"):
            theme_val = "light"
        return {
            "base_url": self.v_url.get().strip().rstrip("/") or DEFAULT_CFG["base_url"],
            "model": self.v_model.get().strip() or "Auto-detect model",
            "api_key": self.v_key.get(),
            "max_tokens": num(self.v_max, 1800, 300, 8000),
            "facts_budget": num(self.v_facts, 9000, 3000, 24000),
            "timeout": num(self.v_to, 300, 30, 1800),
            "theme": theme_val,
        }

    def _save_cfg(self):
        try:
            self.cfg = self._cfg()
            with open(CFG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f)
            if hasattr(self, "conn_lbl"):
                self.conn_lbl.config(text="Settings saved.", foreground=self.palette["ok_fg"])
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ tables
    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Select data or Tableau workbook files",
            filetypes=[
                ("Data & Tableau files", "*.csv *.xlsx *.xlsm *.xls *.twb *.twbx"),
                ("CSV & Excel files", "*.csv *.xlsx *.xlsm *.xls"),
                ("Tableau workbooks", "*.twb *.twbx"),
                ("All files", "*.*"),
            ])
        if not paths:
            return
        self.load_lbl.config(text=f"Loading {len(paths)} file(s)...", foreground=self.palette["fg_muted"])
        threading.Thread(target=self._load_worker, args=(list(paths),), daemon=True).start()

    def _load_worker(self, paths):
        ok, bad = [], []
        for p in paths:
            try:
                tables = loader.smart_load_file(p)
                for t in tables:
                    if t.get("error"):
                        bad.append(f"{t['name']}: {t['error']}")
                    else:
                        ok.append(t)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{os.path.basename(p)}: {e}")
        self.post(lambda: self._after_load(ok, bad, len(paths)))

    def _after_load(self, ok, bad, file_count):
        cleaned_count = 0
        for item in ok:
            name = item["name"]
            df = item["df"]
            report = item.get("report", [])
            base, i = name, 2
            while name in self.all_tables:
                name = f"{base} ({i})"
                i += 1
            self.all_tables[name] = df
            self.cleaning_reports[name] = report
            self.table_meta[name] = {
                "source_path": item["source_path"],
                "sheet_name": item.get("sheet_name"),
                "raw_shape": item.get("raw_shape", df.shape),
                "clean_shape": df.shape,
                "is_schema_only": item.get("is_schema_only", False),
                "workbook_info": item.get("workbook_info"),
            }
            self.tbl_list.insert("end", name)
            if not engine.is_doc_file(name):
                self.tbl_list.selection_set("end")
            rep_str = " ".join(report).lower()
            if any(w in rep_str for w in ("skipped", "removed", "dropped", "parsed", "renamed")):
                cleaned_count += 1

        if ok:
            msg = f"{len(ok)} table(s) loaded from {file_count} file(s)."
            if cleaned_count > 0:
                msg += f" {cleaned_count} table(s) cleaned (headers/title rows fixed)."
        else:
            msg = "Nothing loaded."

        if bad:
            msg += " Problems: " + " | ".join(bad)
            messagebox.showwarning(APP_NAME, "Some files or sheets could not be read:\n\n" + "\n".join(bad))
        self.load_lbl.config(text=msg + " Documentation files (data dictionary) are unticked automatically.")

        # Automatically fit the diagram when adding tables
        sel_tables = self.selected_tables()
        if sel_tables:
            self._auto_model(sel_tables)
            self.model_lbl.config(
                text=f"{len(sel_tables)} table(s) loaded. Relationships mapped automatically.",
                foreground=self.palette["ok_fg"]
            )
        self._refresh_schema_summary()
        self._refresh_cheats()

    def selected_tables(self):
        return {self.tbl_list.get(i): self.all_tables[self.tbl_list.get(i)] for i in self.tbl_list.curselection()}

    def remove_selected(self):
        for i in reversed(self.tbl_list.curselection()):
            name = self.tbl_list.get(i)
            self.all_tables.pop(name, None)
            self.cleaning_reports.pop(name, None)
            self.table_meta.pop(name, None)
            self.tbl_list.delete(i)
        sel_tables = self.selected_tables()
        if sel_tables:
            self._auto_model(sel_tables)
        else:
            self.current_model = None
            self.canvas.delete("all")
            self.guide_txt.delete("1.0", "end")
            self.model_lbl.config(text="")
            self._update_model_warnings([])
        self._refresh_schema_summary()
        self._refresh_cheats()


    def preview(self):
        sel = self.tbl_list.curselection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Select a table in the list first.")
            return
        name = self.tbl_list.get(sel[0])
        df = self.all_tables[name].head(100)
        win = tk.Toplevel(self)
        win.title(f"Preview - {name}")
        win.geometry("1050x580")
        self._style_popup(win)

        # Top banner with metadata and cleaning summary
        meta = self.table_meta.get(name, {})
        report = self.cleaning_reports.get(name, [])
        src = os.path.basename(meta.get("source_path", "Unknown"))
        sheet = meta.get("sheet_name")
        src_info = f"Source: {src}" + (f"  |  Sheet: {sheet}" if sheet else "")

        top_f = ttk.Frame(win, padding=8)
        top_f.pack(fill="x")
        ttk.Label(top_f, text=f"Table: {name}   ({len(self.all_tables[name]):,} rows x {len(self.all_tables[name].columns)} columns)",
                  font=(UI_FONT, 11, "bold")).pack(anchor="w")
        ttk.Label(top_f, text=src_info, style="Muted.TLabel").pack(anchor="w", pady=(2, 4))

        if report:
            rep_text = " • " + "  • ".join(report)
            is_cleaned = any(w in rep_text.lower() for w in ("skipped", "removed", "dropped", "parsed", "renamed"))
            ttk.Label(top_f, text=f"Cleaning applied:\n{rep_text}",
                      foreground=self.palette["ok_fg"] if is_cleaned else self.palette["fg_muted"],
                      wraplength=1000).pack(anchor="w", pady=(0, 4))

        cols = [str(c) for c in df.columns][:30]
        tv = ttk.Treeview(win, columns=cols, show="headings")
        for c in cols:
            tv.heading(c, text=c)
            tv.column(c, width=120, anchor="w")
        for _, row in df.iterrows():
            tv.insert("", "end", values=[str(row[c]) for c in df.columns[:30]])
        xs = ttk.Scrollbar(win, orient="horizontal", command=tv.xview)
        tv.configure(xscrollcommand=xs.set)
        xs.pack(side="bottom", fill="x")
        tv.pack(fill="both", expand=True)

    def show_cleaning_log(self):
        if not self.all_tables:
            messagebox.showinfo(APP_NAME, "No tables loaded yet. Add files to see the cleaning report.")
            return
        win = tk.Toplevel(self)
        win.title("Data Cleaning & Audit Report")
        win.geometry("850x550")

        top = ttk.Frame(win, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Data Cleaning & Audit Report", font=(UI_FONT, 12, "bold")).pack(anchor="w")
        ttk.Label(top, text="Every action performed to clean messy sheets, find headers, and format columns is recorded below.",
                  style="Muted.TLabel").pack(anchor="w")

        txt = tk.Text(win, wrap="word", font=(MONO_FONT, 10), padx=8, pady=8)
        txt.pack(fill="both", expand=True, padx=8, pady=4)
        self._style_popup(win, [txt])

        lines = []
        for name, report in self.cleaning_reports.items():
            meta = self.table_meta.get(name, {})
            src = os.path.basename(meta.get("source_path", "Unknown"))
            sheet = meta.get("sheet_name")
            raw_s = meta.get("raw_shape", ("?", "?"))
            clean_s = meta.get("clean_shape", ("?", "?"))
            lines.append("=" * 72)
            lines.append(f"TABLE: {name}")
            lines.append(f"  Source file  : {src}")
            if sheet:
                lines.append(f"  Sheet name   : {sheet}")
            lines.append(f"  Raw layout   : {raw_s[0]:,} rows x {raw_s[1]} columns")
            lines.append(f"  Clean layout : {clean_s[0]:,} rows x {clean_s[1]} columns")
            lines.append("-" * 72)
            for item in report:
                lines.append(f"  • {item}")
            lines.append("")

        full_log = "\n".join(lines)
        txt.insert("1.0", full_log)
        txt.config(state="disabled")

        bf = ttk.Frame(win, padding=8)
        bf.pack(fill="x")
        ttk.Button(bf, text="Copy log", command=lambda: self._copy(full_log)).pack(side="left")
        ttk.Button(bf, text="Save log...", command=lambda: self._save_text(full_log, "cleaning_log.txt")).pack(side="left", padx=6)
        ttk.Button(bf, text="Close", command=win.destroy).pack(side="right")

    # ------------------------------------------------------------------ data model
    def _auto_model(self, sel_tables):
        """Rebuild schema + guide after tables are added/removed (same output as the button)."""
        try:
            pairs, tree = self._ensure_model(sel_tables)
            self._show_model(sel_tables, pairs, tree)
        except Exception as e:  # noqa: BLE001 - show the problem instead of a stale/wrong schema
            self.model_lbl.config(text=f"Could not build the data model: {e}")

    def _ensure_model(self, tables):
        # id(d) changes when a table is reloaded, so edited files never reuse an old schema
        sig = tuple((n, id(d), len(d), tuple(d.columns)) for n, d in tables.items())
        if self.model_cache.get("sig") != sig:
            analysis = engine.get_model_analysis(tables) if len(tables) > 1 else {
                "pairs": [], "tree": [], "profiles": {}, "union_candidates": {}, "disconnected": {}
            }
            self.model_cache = {
                "sig": sig,
                "pairs": analysis.get("pairs", []),
                "tree": analysis.get("tree", []),
                "analysis": analysis,
            }
        return self.model_cache["pairs"], self.model_cache["tree"]

    def generate_schema(self):
        """Generate schema and copyable drag guide instantly from opened files using deterministic rules."""
        tables = self.selected_tables()
        if not tables:
            messagebox.showinfo(APP_NAME, "Add files and select at least one table first.")
            return
        self.model_lbl.config(text="Building schema & drag guide...", foreground=self.palette["fg_muted"])
        try:
            pairs, tree = self._ensure_model(tables)
            self._show_model(tables, pairs, tree)
            self.model_lbl.config(
                text=f"Schema ready: {len(tree)} relationship(s) mapped.",
                foreground=self.palette["ok_fg"]
            )
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, f"Could not generate schema:\n{e}")

    # ------------------------------------------------------------------ zoom & view controls
    def fit_to_screen(self):
        """Automatically scale and position diagram so all nodes fit inside canvas."""
        self.is_fit_mode = True
        if not self.current_model or not self.current_model[0]:
            return
        tables, tree = self.current_model
        names = list(tables)
        if not names:
            return

        cw0, ch0, gx0, gy0, mx0, my0 = 250, 150, 220, 50, 30, 30
        lay = engine.layout(tables, tree)
        max_d = max((d for d, _r in lay.values()), default=0)
        max_r = max((r for _d, r in lay.values()), default=0)
        diag_w0 = mx0 * 2 + (max_d + 1) * cw0 + max_d * gx0
        diag_h0 = my0 * 2 + (max_r + 1) * ch0 + max_r * gy0

        self.canvas.update_idletasks()
        cw_avail = self.canvas.winfo_width()
        ch_avail = self.canvas.winfo_height()
        if cw_avail < 50:
            cw_avail = 800
        if ch_avail < 50:
            ch_avail = 450

        # Margin around diagram
        pad_x, pad_y = 50, 50
        scale_x = (cw_avail - pad_x) / max(diag_w0, 1)
        scale_y = (ch_avail - pad_y) / max(diag_h0, 1)
        scale = min(scale_x, scale_y)
        self.zoom_scale = max(0.20, min(scale, 1.25))
        self._render_current_model()

    def zoom_in(self):
        """Zoom in by 20%."""
        self.is_fit_mode = False
        self.zoom_scale = min(self.zoom_scale * 1.20, 3.0)
        self._render_current_model()

    def zoom_out(self):
        """Zoom out by 20%."""
        self.is_fit_mode = False
        self.zoom_scale = max(self.zoom_scale / 1.20, 0.20)
        self._render_current_model()

    def reset_view(self):
        """Reset zoom to 100%."""
        self.is_fit_mode = False
        self.zoom_scale = 1.0
        self._render_current_model()

    def _render_current_model(self):
        if self.current_model and self.current_model[0]:
            self._draw_model(self.current_model[0], self.current_model[1])
            pct = int(round(self.zoom_scale * 100))
            if hasattr(self, "zoom_lbl"):
                self.zoom_lbl.config(text=f"{pct}%" + (" (Fit)" if self.is_fit_mode else ""))

    def _on_canvas_press(self, event):
        self.canvas.scan_mark(event.x, event.y)

    def _on_canvas_drag(self, event):
        self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_canvas_mousewheel(self, event):
        # Ctrl/Cmd + Wheel = zoom in/out; regular wheel = vertical scroll (Windows +-120 and macOS +-1 safe)
        if (event.state & 0x0004) or (sys.platform == "darwin" and (event.state & 0x0008)):
            if event.delta > 0:
                self.zoom_in()
            else:
                self.zoom_out()
        else:
            step = -1 if event.delta > 0 else 1
            if abs(event.delta) >= 120:
                step = int(-1 * (event.delta / 120))
            self.canvas.yview_scroll(step, "units")

    def _on_canvas_resize(self, event):
        if self.is_fit_mode and self.current_model and self.current_model[0]:
            self.after_idle(self.fit_to_screen)

    def _refresh_guide_only(self):
        if not self.current_model or not self.current_model[0]:
            return
        tables, tree = self.current_model
        analysis = self.model_cache.get("analysis", {})
        disconnected = analysis.get("disconnected", {})
        junction_tables = analysis.get("junction_tables", {})
        detailed = bool(getattr(self, "detailed_guide_var", None) and self.detailed_guide_var.get())
        guide = (
            engine.guide_text(tree, disconnected, junction_tables, detailed=detailed)
            if len(tables) > 1
            else "Only one table selected. No relationship is needed."
        )
        self.guide_txt.delete("1.0", "end")
        self.guide_txt.insert("1.0", guide)

    def _bridge_candidates(self, tables=None, tree=None, analysis=None):
        """Return multi-ID relationship edges paired with the owning table's unique object key."""
        if tables is None or tree is None:
            if not self.current_model or not self.current_model[0]:
                return []
            tables, tree = self.current_model
        if analysis is None:
            analysis = self.model_cache.get("analysis", {})
        profiles = analysis.get("profiles", {})
        cands = []
        seen = set()
        for e in tree:
            if not e.get("Needs bridge table"):
                continue
            for tbl, col, other in (
                (e["Table A"], e["Field A"], e["Table B"]),
                (e["Table B"], e["Field B"], e["Table A"]),
            ):
                df = tables.get(tbl)
                if df is None or col not in df.columns:
                    continue
                tprof = profiles.get(tbl, {})
                cprof = tprof.get("columns", {}).get(col, {})
                is_multi = bool(cprof.get("is_multi_valued"))
                if not is_multi and not pd.api.types.is_numeric_dtype(df[col]):
                    is_multi, _, _ = relationship_engine._detect_multi_valued(df[col].dropna())
                if not is_multi:
                    continue
                pks = [k for k in (tprof.get("single_pks") or tprof.get("primary_keys") or []) if k != col and k in df.columns]
                if not pks:
                    pks = [
                        c for c in df.columns
                        if c != col and df[c].dropna().nunique() == len(df[c].dropna()) and len(df[c].dropna()) > 0
                    ]
                if not pks:
                    continue
                key = (tbl, pks[0], col)
                if key in seen:
                    continue
                seen.add(key)
                cands.append({
                    "table": tbl,
                    "object_col": pks[0],
                    "multi_col": col,
                    "other_table": other,
                    "warnings": list(e.get("Warnings", [])),
                })
        return cands

    def _update_model_warnings(self, tree):
        warnings_list = []
        for e in (tree or []):
            for w in e.get("Warnings", []):
                if w not in warnings_list:
                    warnings_list.append(w)
        cands = self._bridge_candidates(tree=tree) if tree else []
        if hasattr(self, "export_bridge_btn"):
            self.export_bridge_btn.config(state="normal" if cands else "disabled")
        if hasattr(self, "model_warn_bar") and hasattr(self, "model_warn_lbl"):
            if warnings_list:
                self.model_warn_lbl.config(text="\n".join(f"! {w}" for w in warnings_list))
                if self.model_warn_bar.winfo_manager() != "pack":
                    self.model_warn_bar.pack(fill="x", pady=(0, 6), before=self.guide_txt)
            else:
                self.model_warn_lbl.config(text="")
                if self.model_warn_bar.winfo_manager():
                    self.model_warn_bar.pack_forget()

    def export_bridge_table(self, out_path=None, candidate_index=0):
        """Build and save a 2-column bridge table CSV for multi-valued ID columns."""
        cands = self._bridge_candidates()
        if not cands:
            messagebox.showinfo(
                APP_NAME,
                "No multi-valued ID columns needing a bridge table were detected in the active model."
            )
            return None

        cand = cands[min(candidate_index, len(cands) - 1)]
        if len(cands) > 1 and out_path is None:
            chosen = self._pick_bridge_candidate(cands)
            if chosen is None:
                return None
            cand = chosen

        tables = self.current_model[0]
        df = tables[cand["table"]]
        bridge_df = relationship_engine.build_bridge_table(df, cand["object_col"], cand["multi_col"])

        save_path = out_path
        if save_path is None:
            default_name = f"{cand['table']}_{cand['multi_col']}_bridge.csv".replace(" ", "_")
            save_path = filedialog.asksaveasfilename(
                title="Save bridge table as CSV",
                initialfile=default_name,
                defaultextension=".csv",
                filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            )
        if not save_path:
            return None

        bridge_df.to_csv(save_path, index=False, encoding="utf-8")
        log_msg = (
            f"Exported bridge table '{os.path.basename(save_path)}' "
            f"({len(bridge_df):,} rows from [{cand['object_col']}] and [{cand['multi_col']}])."
        )
        self.cleaning_reports.setdefault(cand["table"], []).append(log_msg)
        if hasattr(self, "model_lbl"):
            self.model_lbl.config(text=log_msg, foreground=self.palette["ok_fg"])
        return save_path

    def build_and_open_twbx(self, out_path=None, auto_open=None):
        """Build a packaged .twbx (schema + calcs + worksheets + dashboard) and optionally open it."""
        tables = self.selected_tables()
        if not tables:
            messagebox.showinfo(APP_NAME, "Add files and select at least one table first.")
            return None
        non_empty = {n: df for n, df in tables.items() if len(df) > 0 and len(df.columns) > 0}
        if not non_empty:
            messagebox.showinfo(
                APP_NAME,
                "Selected tables only contain schema metadata (0 rows). Load CSV/Excel data to build a .twbx."
            )
            return None

        self._ensure_model(tables)
        analysis = self.model_cache.get("analysis", {})
        question = ""
        answer_md = getattr(self, "raw_answer", "") or ""
        for msg in reversed(getattr(self, "chat_history", [])):
            if not answer_md and msg.get("role") == "assistant":
                answer_md = msg.get("content", "")
            if not question and msg.get("role") == "user":
                question = msg.get("content", "")
            if question and answer_md:
                break
        if not question and hasattr(self, "q_txt"):
            question = self.q_txt.get("1.0", "end").strip()

        save_path = out_path
        if save_path is None:
            save_path = filedialog.asksaveasfilename(
                title="Save Tableau Packaged Workbook",
                initialfile="TableauOfflineAI_Workbook.twbx",
                defaultextension=".twbx",
                filetypes=[("Tableau Packaged Workbook", "*.twbx"), ("Tableau Workbook XML", "*.twb")],
            )
        if not save_path:
            return None

        wb_infos = self._active_workbook_infos()
        try:
            res = twbx_builder.generate_twbx(
                save_path, tables, analysis=analysis, question=question, answer_md=answer_md, wb_infos=wb_infos
            )
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, f"Could not generate Tableau workbook:\n{e}")
            return None

        summary = (
            f"Generated {os.path.basename(save_path)} ({len(res['tables'])} table(s), "
            f"{res['relationships']} relationship(s), {len(res['worksheets'])} sheet(s), "
            f"{len(res['dashboards'])} dashboard)."
        )
        self.status_lbl.config(text=summary, foreground=self.palette["ok_fg"])
        if hasattr(self, "model_lbl"):
            self.model_lbl.config(text=summary, foreground=self.palette["ok_fg"])

        should_open = auto_open
        if should_open is None and out_path is None:
            details = (
                f"{summary}\n\n"
                f"Worksheets: {', '.join(res['worksheets'])}\n"
                f"Dashboard: {', '.join(res['dashboards'])}\n"
                + (f"Calculated Fields: {', '.join(res['calculated_fields'])}\n" if res["calculated_fields"] else "")
                + "\nOpen in Tableau Public / Desktop now?"
            )
            should_open = messagebox.askyesno(APP_NAME, details)

        if should_open:
            ok, msg = twbx_builder.open_in_tableau(save_path)
            if not ok:
                messagebox.showinfo(
                    APP_NAME,
                    f"Saved workbook to:\n{save_path}\n\nCould not auto-launch Tableau ({msg}). "
                    "Open Tableau Public Desktop and use File -> Open."
                )
        return res

    def _pick_bridge_candidate(self, cands):
        win = tk.Toplevel(self)
        win.title("Select Bridge Table to Export")
        win.geometry("540x240")
        self._style_popup(win)
        ttk.Label(win, text="Multiple multi-valued relationships detected. Choose one to export:", padding=10).pack(anchor="w")
        lb = tk.Listbox(win, height=6, font=(UI_FONT, 9))
        lb.pack(fill="both", expand=True, padx=10)
        for c in cands:
            lb.insert("end", f"{c['table']} ([{c['object_col']}] <-> [{c['multi_col']}])  ->  {c['other_table']}")
        lb.selection_set(0)
        selected = [None]
        def on_ok():
            sel = lb.curselection()
            if sel:
                selected[0] = cands[sel[0]]
            win.destroy()
        bf = ttk.Frame(win, padding=10)
        bf.pack(fill="x")
        ttk.Button(bf, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(bf, text="Export...", command=on_ok).pack(side="right", padx=6)
        win.grab_set()
        win.wait_window()
        return selected[0]

    def _show_model(self, tables, pairs, tree):
        self.current_model = (tables, tree)
        analysis = self.model_cache.get("analysis", {})
        disconnected = analysis.get("disconnected", {})
        junction_tables = analysis.get("junction_tables", {})
        self._refresh_guide_only()
        self._update_model_warnings(tree)

        conf_count = sum(1 for p in tree if p.get("Status") == "Confirmed" or p.get("Confidence", 1.0) >= 0.70)
        unc_count = sum(1 for p in tree if p.get("Status") != "Confirmed" and p.get("Confidence", 1.0) < 0.70)
        union_cand = analysis.get("union_candidates", {})
        disc_count = len([t for t in disconnected if t not in union_cand])

        note_parts = []
        if conf_count:
            note_parts.append(f"{conf_count} confirmed relationship(s)")
        if unc_count:
            note_parts.append(f"{unc_count} uncertain relationship(s) needing review")
        if disc_count:
            note_parts.append(f"{disc_count} disconnected table(s)")

        if union_cand:
            note_parts.append(f"{len(union_cand)} table(s) to UNION (see guide)")
        bridge_n = sum(1 for p in tree if p.get("Needs bridge table"))
        if bridge_n:
            note_parts.append(f"{bridge_n} bridge warning(s)")
        note = " | ".join(note_parts) if note_parts else f"{len(tree)} relationship(s) found."
        self.model_lbl.config(text=note)
        self.fit_to_screen()

    def _draw_model(self, tables, tree):
        c = self.canvas
        c.delete("all")
        names = list(tables)
        if not names:
            return

        analysis = self.model_cache.get("analysis", {})
        union_cand = analysis.get("union_candidates", {})
        disconnected = analysis.get("disconnected", {})
        junction_tables = analysis.get("junction_tables", {})
        profiles = analysis.get("profiles", {})

        scale = self.zoom_scale
        cw0, ch0, gx0, gy0, mx0, my0 = 250, 150, 220, 50, 30, 30
        cw = cw0 * scale
        ch = ch0 * scale
        gx = gx0 * scale
        gy = gy0 * scale

        lay = engine.layout(tables, tree)
        max_d = max((d for d, _r in lay.values()), default=0)
        max_r = max((r for _d, r in lay.values()), default=0)
        total_w = mx0 * 2 * scale + (max_d + 1) * cw + max_d * gx
        total_h = my0 * 2 * scale + (max_r + 1) * ch + max_r * gy

        # Canvas visible size to center diagram
        cw_avail = max(self.canvas.winfo_width(), 100)
        ch_avail = max(self.canvas.winfo_height(), 100)

        offset_x = max(0.0, (cw_avail - total_w) / 2.0)
        offset_y = max(0.0, (ch_avail - total_h) / 2.0)

        mx = mx0 * scale + offset_x
        my = my0 * scale + offset_y

        pos = {n: (mx + lay[n][0] * (cw + gx), my + lay[n][1] * (ch + gy)) for n in names}

        scroll_w = max(cw_avail, total_w + offset_x)
        scroll_h = max(ch_avail, total_h + offset_y)
        c.configure(scrollregion=(0, 0, scroll_w, scroll_h))
        if self.is_fit_mode:
            c.xview_moveto(0)
            c.yview_moveto(0)

        # Scaled fonts
        p_theme = self.palette
        title_font = (UI_FONT, max(7, int(round(10 * scale))), "bold")
        sub_font = (UI_FONT, max(6, int(round(8 * scale))))
        body_font = (UI_FONT, max(6, int(round(9 * scale))))
        rel_font = (UI_FONT, max(6, int(round(8 * scale))))
        badge_font = (UI_FONT, max(6, int(round(7.5 * scale))), "bold")
        head_h = max(18.0, 32.0 * scale)

        # Draw relationship lines and labels
        for p in tree:
            a, b = p["Table A"], p["Table B"]
            if a not in pos or b not in pos:
                continue
            left, right = (a, b) if lay[a][0] <= lay[b][0] else (b, a)
            sx, sy = pos[left][0] + cw, pos[left][1] + ch / 2
            ex, ey = pos[right][0], pos[right][1] + ch / 2
            mid = (sx + ex) / 2
            line_w = max(1.5, 2.5 * scale)

            is_confirmed = p.get("Status") == "Confirmed" or p.get("Confidence", 1.0) >= 0.70
            has_warn = bool(p.get("Needs bridge table") or p.get("Warnings"))
            line_color = p_theme["line_ok"] if (is_confirmed and not has_warn) else p_theme["line_warn"]
            dash_pattern = None if is_confirmed else (5, 3)

            if dash_pattern:
                c.create_line(sx, sy, mid, sy, mid, ey, ex, ey, smooth=True, width=line_w, fill=line_color, dash=dash_pattern)
            else:
                c.create_line(sx, sy, mid, sy, mid, ey, ex, ey, smooth=True, width=line_w, fill=line_color)

            # Pill label
            ly = (sy + ey) / 2
            if p.get("is_composite"):
                col_a = " & ".join(p.get("Fields A", []))
                col_b = " & ".join(p.get("Fields B", []))
            else:
                col_a = str(p.get("Field A", ""))
                col_b = str(p.get("Field B", ""))

            card_short = p.get("Optional Cardinality") or p.get("Directional Cardinality") or (
                "1:1" if p.get("Cardinality") == "ONE-to-ONE" else ("1:M" if p.get("Cardinality") == "ONE-to-MANY" else "M:M")
            )
            if left != a:
                col_a, col_b = col_b, col_a
                if card_short == "1:M":
                    card_short = "M:1"
                elif card_short == "M:1":
                    card_short = "1:M"
            lbl_txt = f"{col_a} = {col_b} ({card_short})"
            if len(lbl_txt) > 42:
                lbl_txt = lbl_txt[:39] + "..."

            pill_hw = max(38 * scale, min(140 * scale, (len(lbl_txt) * 3.8 + 10) * scale))
            pill_hh = max(9 * scale, 13 * scale)

            if is_confirmed and not has_warn:
                pill_bg = p_theme["pill_bg"]
                pill_outline = p_theme["pill_outline"]
                pill_txt_color = p_theme["pill_fg"]
            else:
                pill_bg = p_theme["pill_warn_bg"]
                pill_outline = p_theme["pill_warn_outline"]
                pill_txt_color = p_theme["pill_warn_fg"]

            c.create_rectangle(mid - pill_hw, ly - pill_hh, mid + pill_hw, ly + pill_hh,
                               fill=pill_bg, outline=pill_outline, width=max(1.0, 1.0 * scale))
            c.create_text(mid, ly, text=lbl_txt, font=rel_font, fill=pill_txt_color)

        # Draw table cards
        for n in names:
            x, y = pos[n]
            df = tables[n]
            prof = profiles.get(n, {})
            pks = prof.get("primary_keys", [])
            key = pks[0] if pks else None

            is_union = n in union_cand
            is_disc = n in disconnected
            is_bridge = n in junction_tables

            if is_union:
                head_bg = p_theme["union_bg"]
                head_text_color = p_theme["union_fg"]
                border_color = p_theme["union_border"]
                badge = "[Union]"
            elif is_disc:
                head_bg = p_theme["disc_bg"]
                head_text_color = p_theme["disc_fg"]
                border_color = p_theme["disc_border"]
                badge = "[Disconnected]"
            elif is_bridge:
                head_bg = p_theme["bridge_bg"]
                head_text_color = p_theme["bridge_fg"]
                border_color = p_theme["bridge_border"]
                badge = "[Bridge]"
            else:
                head_bg = p_theme["card_head_bg"]
                head_text_color = p_theme["card_head_fg"]
                border_color = p_theme["card_border"]
                badge = ""

            card_border_w = max(1.0, 1.0 * scale)
            c.create_rectangle(x, y, x + cw, y + ch, fill=p_theme["card_bg"], outline=border_color, width=card_border_w)
            c.create_rectangle(x, y, x + cw, y + head_h, fill=head_bg, outline=border_color, width=card_border_w)

            # Header text & Badge
            c.create_text(x + 10 * scale, y + head_h / 2, text=n[:24], anchor="w",
                          font=title_font, fill=head_text_color)
            if badge:
                c.create_text(x + cw - 10 * scale, y + head_h / 2, text=badge, anchor="e",
                              font=badge_font, fill=head_text_color)

            # Header subtitle: row & col counts
            c.create_text(x + 10 * scale, y + head_h + 12 * scale,
                          text=f"{len(df):,} rows - {len(df.columns)} columns", anchor="w",
                          font=sub_font, fill=p_theme["card_sub"])

            # Field list
            fi_step = max(10 * scale, 15 * scale)
            fi_start_y = y + head_h + 26 * scale
            avail_h_for_fields = ch - head_h - 32 * scale
            max_fields = max(2, min(5, int(avail_h_for_fields / max(fi_step, 1))))

            cols_to_show = list(df.columns)[:max_fields]
            for fi, col in enumerate(cols_to_show):
                is_key = str(col) in pks or str(col).lower().endswith("id")
                bullet = "\u25c6 " if is_key else "\u2022 "
                c.create_text(x + 10 * scale, fi_start_y + fi * fi_step,
                              text=bullet + str(col)[:32], anchor="w",
                              font=body_font, fill=p_theme["card_key"] if is_key else p_theme["card_field"])

            # Footer notice / key
            footer_y = y + ch - 10 * scale
            if is_union:
                target = union_cand[n]
                c.create_text(x + 10 * scale, footer_y,
                              text=f"Union with: {target[:20]}", anchor="w",
                              font=sub_font, fill=p_theme["warn_fg"])
            elif is_disc:
                c.create_text(x + 10 * scale, footer_y,
                              text="No key match found", anchor="w",
                              font=sub_font, fill=p_theme["card_sub"])
            elif is_bridge:
                parents_str = ", ".join(junction_tables[n])
                c.create_text(x + 10 * scale, footer_y,
                              text=f"Bridges: {parents_str[:22]}", anchor="w",
                              font=sub_font, fill=p_theme["ok_fg"])
            elif len(df.columns) > max_fields:
                c.create_text(x + 10 * scale, footer_y,
                              text=f"+ {len(df.columns) - max_fields} more fields", anchor="w",
                              font=sub_font, fill=p_theme["card_sub"])
            elif key:
                c.create_text(x + 10 * scale, footer_y,
                              text=f"\u25c6 key: {key[:24]}", anchor="w",
                              font=sub_font, fill=p_theme["card_key"])

    # ------------------------------------------------------------------ settings
    def test_connection(self):
        cfg = self._cfg()
        self.conn_lbl.config(text="Testing...", foreground=self.palette["fg_muted"])

        def work():
            try:
                models = llm.get_models(cfg["base_url"], cfg["api_key"])
                if models:
                    msg, col = "Connected. Loaded model(s): " + ", ".join(models), self.palette["ok_fg"]
                else:
                    msg, col = "Connected, but no model is loaded. Load one in LM Studio.", self.palette["warn_fg"]
            except Exception as e:  # noqa: BLE001
                msg, col = f"Could not reach LM Studio: {e}", self.palette["err_fg"]
            self.post(lambda: self.conn_lbl.config(text=msg, foreground=col))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ solve
    def solve(self):
        question = self.q_txt.get("1.0", "end").strip()
        tables = self.selected_tables()
        if not tables:
            messagebox.showinfo(APP_NAME, "Add files and select at least one table first.")
            return
        if not question:
            messagebox.showinfo(APP_NAME, "Type the question or follow-up first.")
            return
        self._save_cfg()
        cfg = dict(self.cfg)
        self.solve_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.stopped = False

        # Clear input box and append user message to chat transcript
        self.q_txt.delete("1.0", "end")
        ts = time.strftime("%H:%M")
        exam_formatter.append_user_message(self.ans_txt, question, ts)

        self.check_lbl.config(text="")
        self.metrics_lbl.config(text="")
        self._set_progress(0.02, "Thinking...")
        wb_infos = self._active_workbook_infos()
        history_snapshot = list(self.chat_history)
        threading.Thread(target=self._solve_worker, args=(question, tables, cfg, wb_infos, history_snapshot), daemon=True).start()

    def stop(self):
        self.stopped = True
        if self.current_state is not None:
            self.current_state["stop"] = True

    def _run_stream(self, messages, cfg, model, limit, ptoks):
        state = llm.start(messages, cfg["base_url"], cfg["api_key"], model, limit, cfg["timeout"])
        self.current_state = state
        while not state["done"]:
            frac, text = llm.progress_estimate(state, ptoks, self.perf, limit)
            el = time.time() - state["t_start"]
            self.post(lambda f=frac, t=text, e=el: self._set_progress(f, f"{t} - elapsed {e:.0f}s"))
            time.sleep(0.25)
        return state

    def _solve_worker(self, question, tables, cfg, wb_infos=None, history_snapshot=None):
        try:
            history_snapshot = history_snapshot or []
            is_new_conv = len(history_snapshot) == 0
            if is_new_conv:
                self.post(lambda: self._set_progress(0.05, "Step 1/4 - Checking the table relationships..."))
                _pairs, tree = self._ensure_model(tables)
                self.post(lambda: self._set_progress(0.10, "Step 2/4 - Computing exact numbers from your data..."))
                facts, notes = engine.build_facts(
                    tables, tree, question, max_chars=cfg["facts_budget"], workbook_infos=wb_infos
                )
                self.last_facts = facts
                user_content = llm.build_prompt(question, facts)
            else:
                self.post(lambda: self._set_progress(0.10, "Step 1/2 - Continuing exam conversation..."))
                facts = self.last_facts
                notes = []
                user_content = (
                    f"{question}\n\n"
                    "Remember: Keep the response direct, concise, and focused on helping the student complete the practical exam task in Tableau."
                )

            # Assemble conversation message history
            messages = [{"role": "system", "content": llm.SYSTEM}]
            for turn in history_snapshot:
                messages.append({"role": turn["role"], "content": turn["content"]})
            messages.append({"role": "user", "content": user_content})

            total_chars = sum(len(m.get("content", "")) for m in messages)
            ptoks = int(total_chars / 3.5)
            self.post(lambda: self._set_progress(0.15, f"Connecting to LM Studio (prompt about {ptoks:,} tokens)..."))
            model = llm.choose_model(cfg["base_url"], cfg["api_key"], cfg["model"])
            self.post(lambda: self._set_progress(0.18, f"Asking {model}..."))
            limit = cfg["max_tokens"]
            state = self._run_stream(messages, cfg, model, limit, ptoks)
            if (not self.stopped and not state["error"] and not state["content"].strip()
                    and state["finish"] == "length"):
                limit = min(limit * 2, 8000)
                self.post(lambda: self._set_progress(0.05, f"Model used all tokens while thinking. Retrying once with {limit:,} tokens..."))
                state = self._run_stream(messages, cfg, model, limit, ptoks)
            llm.learn(state, ptoks, self.perf)
            self.post(lambda: self._show_result(state, facts, notes, question, model))
        except Exception as e:  # noqa: BLE001
            msg = self._friendly_error(str(e))
            self.post(lambda: self._show_error(msg))

    @staticmethod
    def _friendly_error(err):
        low = err.lower()
        if "connection" in low and ("refused" in low or "error" in low or "max retries" in low):
            return "LM Studio server is not reachable. Start the local server in LM Studio and load a model."
        if "context" in low or "n_ctx" in low or "too long" in low:
            return ("The prompt is too long for the model's context window. Lower 'Facts size' in Settings, "
                    "or raise the context length when loading the model in LM Studio.\n\n" + err[:400])
        return err[:700]

    def _finish_ui(self):
        self.solve_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.current_state = None

    def _show_error(self, msg):
        self._finish_ui()
        self._set_progress(0, "Failed.")
        self.status_lbl.config(foreground=self.palette["err_fg"])
        exam_formatter.append_assistant_message(self.ans_txt, f"Error: {msg}")

    def _show_result(self, state, facts, notes, question, model):
        self._finish_ui()
        end = state["t_end"] or time.time()
        total = end - state["t_start"]
        if state["error"]:
            self._show_error(self._friendly_error(state["error"]))
            return
        answer = state["content"].strip()
        if self.stopped and not answer:
            self._set_progress(0, "Stopped.")
            exam_formatter.append_assistant_message(self.ans_txt, "Request stopped by user.")
            return
        if not answer:
            self._show_error("The model returned no answer text. Raise 'Max Output Tokens' in Settings (reasoning models need 1500+).")
            return
        self._set_progress(1.0, f"Done in {total:.1f}s" + (" (stopped early)" if self.stopped else ""))
        first = (state["t_first"] or state["t_start"]) - state["t_start"]
        gen = end - (state["t_first"] or state["t_start"])
        tps = f"{state['tokens'] / gen:.1f} tok/s" if gen > 0.5 else "n/a"
        self.metrics_lbl.config(text=f"{total:.1f}s | first token {first:.1f}s | {state['tokens']:,} tok | {tps} | {model}")

        # Update chat transcript and conversation history
        self.raw_answer = answer
        self.chat_history.append({"role": "user", "content": question})
        self.chat_history.append({"role": "assistant", "content": answer})
        exam_formatter.append_assistant_message(self.ans_txt, answer)

        bad = engine.unverified_numbers(answer, facts, question)
        if bad:
            self.check_lbl.config(foreground=self.palette["err_fg"], text="Unverified numbers in answer: "
                                  + ", ".join(f"{b:,.2f}" for b in bad) + ". Confirm in Tableau.")
        else:
            self.check_lbl.config(foreground=self.palette["ok_fg"], text="Verified: large numbers match pandas calculations."
                                  + ("  Note: " + " ".join(notes) if notes else ""))

    def show_facts(self):
        if not self.last_facts:
            messagebox.showinfo(APP_NAME, "Ask a question first.")
            return
        win = tk.Toplevel(self)
        win.title("Exact facts sent to the AI")
        win.geometry("900x600")
        t = tk.Text(win, wrap="none", font=(MONO_FONT, 10))
        t.insert("1.0", self.last_facts)
        t.config(state="disabled")
        t.pack(fill="both", expand=True)
        self._style_popup(win, [t])


def main():
    try:  # sharper text on high-DPI Windows screens & custom taskbar icon
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jdeep17.TableauOfflineAI.1.1.0")
    except Exception:  # noqa: BLE001
        pass
    try:
        App().mainloop()
    except Exception:  # noqa: BLE001
        text = traceback.format_exc()
        log_error(text)
        print(text)
        try:
            messagebox.showerror(APP_NAME, "The program could not start:\n\n" + text[-1500:] + "\nSaved to: " + LOG_PATH)
        except Exception:  # noqa: BLE001
            pass
        input("Press Enter to close...")
        sys.exit(1)


if __name__ == "__main__":
    main()
