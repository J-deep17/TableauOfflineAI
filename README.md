# Tableau Offline AI (Windows & macOS)

<p align="left">
  <img src="app_icon.png" alt="Tableau Offline AI Logo" width="72" />
</p>

An offline desktop assistant (Windows & MacBook) for Tableau Desktop practical exam prep, data modeling, and workbook analysis using local LLMs via **LM Studio** (`http://localhost:1234/v1`).

All aggregations, LOD checks, table calculations, and relationship metrics are computed locally in `pandas` first—only lightweight schema metadata, max 3 sample rows, and verified aggregated facts are sent to your local model.

---

## Key Features

- **Light & Dark Mode (`View -> Dark Mode` / `Settings -> Appearance Theme`)**:
  - Supports **Light**, **Dark**, and **Match System** modes across all tabs, dialogs, ERD diagrams, and chat transcripts.
- **Data Model, Bridge Tables & Concise Tableau Drag Guide**:
  - Automatically detects primary/foreign keys, directional/optional cardinality (`1:1`, `1:0..1`, `1:M`, `M:1`, `M:M`), union candidates (without double-counting snapshot subsets), multi-ID columns (with row-level coverage & in-app **Export Bridge Table...** CSV export), and bridge tables.
  - Compares Tableau Logical Relationships (noodles) vs. Physical Joins (`Inner`, `Left`, `Right`, `Full Outer`).
  - Generates a clean, canvas-ordered **Tableau Data Source Steps** guide (with an optional **Show detailed reasons** toggle).
- **Tableau Workbook (`.twb` / `.twbx`) Import & Auto-Builder**:
  - **Import**: Loads `.twb` / `.twbx` workbooks to inspect data source schemas, physical joins, logical relationships, parameters, calculated fields, and embedded `.twbx` data files.
  - **Export / Auto-Build (`.twbx`)**: Click **Build .twbx (Tableau)...** in **Data Model** or **Exam Assistant** (or **File -> Export Tableau Workbook (.twbx)...**) to auto-generate a packaged `.twbx` containing your related tables (with automatic bridge tables if needed), extracted Calculated Fields, starter/solution Worksheets (`Rows`, `Columns`, `Marks`), and a combined Dashboard ready to open in **Tableau Public Desktop (2024.1.2+)** or Tableau Desktop.
- **Exam Assistant (ChatGPT/Claude-Style Workspace)**:
  - Interactive **Schema Summary** (tables, roles, row/column counts, PK/FK keys, and join cardinality) visible before clicking **Send / Solve**.
  - Multi-turn conversation with `Enter` to send, `Shift+Enter` for newline, quick follow-up buttons, and 1-click **Copy Answer**, **Copy Steps**, and **Copy Formula**.
  - Step-by-step Tableau solutions covering `{FIXED / INCLUDE / EXCLUDE}` LOD expressions, Table Calculations (`Compute Using`), and **Order of Operations** with Pandas-verified numbers.
- **Formula Reference**:
  - Searchable catalog of Tableau exam formulas validated live against your active dataset columns.

---

## Quick Start

### Windows
- **Option 1 (Standalone `.exe`)**: Download `TableauOfflineAI.exe` from the [Releases](https://github.com/J-deep17/TableauOfflineAI/releases) page.
  - *SmartScreen Note*: Because this open-source binary is not signed with a commercial CA/EV code-signing certificate, Windows Defender SmartScreen may show an *"Unknown publisher"* warning on first launch. Click **More info → Run anyway** (or verify the `.sha256` checksum on the release page), or run from source below.
- **Option 2 (Run Without Building)**: Double-click `RUN_WITHOUT_BUILDING.bat` or run:
  ```bash
  pip install -r requirements.txt
  python TableauOfflineAI.py
  ```
- **Option 3 (Build Locally)**: Double-click `BUILD_EXE.bat` (`dist\TableauOfflineAI.exe`).

### MacBook (macOS)
- **Option 1 (Standalone `.app`)**: Download `TableauOfflineAI-macOS.zip` from the [Releases](https://github.com/J-deep17/TableauOfflineAI/releases) page, unzip it, and move `TableauOfflineAI.app` to `Applications`.
  - *Gatekeeper Note*: Because the `.app` is unsigned (no Apple Developer ID), macOS may warn on first launch. Right-click `TableauOfflineAI.app` → **Open** (or run `xattr -cr /Applications/TableauOfflineAI.app` in Terminal), or run from source below.
- **Option 2 (Run From Source)**: Run `./RUN_MACOS.command` or:
  ```bash
  pip3 install -r requirements.txt
  python3 TableauOfflineAI.py
  ```

---

## How to Use

1. **Start LM Studio**:
   - Open [LM Studio](https://lmstudio.ai/) (or any OpenAI-compatible local server).
   - Load a model and start the **Local Server** on `http://localhost:1234/v1`.
2. **Load Your Data**:
   - Click **Add Files...** (`Ctrl+O` on Windows, `Cmd+O` on macOS) to load CSV, Excel, `.twb`, or `.twbx` files.
   - Check the **Data Model** tab for the relationship diagram and concise Tableau Data Source steps.
3. **Solve Exam Questions**:
   - Switch to **Exam Assistant**, review the **Schema Summary**, type your question, and press **Enter** (or click **Send / Solve**).

---

## Recommended LM Studio Models & Settings (By Hardware)

The **Settings** tab inside the app automatically detects your RAM / GPU VRAM and recommends a matching setup (with a 1-click **Apply App Preset** button). General recommendations:

| Hardware Tier | Best Models (`Q4_K_M`) | LM Studio Load & Inference Settings |
|---|---|---|
| **Entry Laptop** (8 GB RAM / CPU or <=4 GB GPU) | `Qwen 2.5 3B Instruct` (~2.0 GB), `Qwen 3.5 4B` / `Qwen 3 4B` (Thinking OFF) | Context `6144`, Concurrent Predictions `1`, Unified KV Cache `OFF`, Reasoning/Thinking `OFF` |
| **Standard Laptop** (6–8 GB GPU VRAM, or 16 GB MacBook M-series) | `Qwen 2.5 7B Instruct` (~4.7 GB, ~5–15s), `Qwen 3.5 4B` (~2.7 GB), `Qwen 2.5 Coder 7B Instruct` | Context `8192`, Concurrent Predictions `1`, **GPU Offload Max (All layers)**, Offload KV Cache `ON`, Flash Attention `ON`, Thinking `OFF`/Low |
| **High-VRAM Laptop / Mac** (12–16 GB VRAM, or 24–36 GB MacBook) | `Qwen 2.5 14B Instruct` (~9.0 GB), `Qwen 3 14B` (Thinking OFF/Low), `Qwen 3.5 9B` | Context `12288` (or `8192`), Concurrent Predictions `1`, **GPU Offload Max**, Offload KV Cache `ON` |
| **Workstation / Max Mac** (24+ GB VRAM, or 48+ GB MacBook Pro/Max) | `Qwen 3.5 27B` / `Qwen 3 32B` (~17–20 GB), `Qwen 2.5 32B Instruct` | Context `16384`, Concurrent Predictions `1`, **GPU Offload Max**, Reasoning `Low`/`Medium` |

> **Performance Tip:** Eject unused embedding models (like `nomic-embed`) from LM Studio, and keep **Max Concurrent Predictions = 1** so all GPU VRAM stays available for fast generation.

---

## Requirements

- Windows 10/11 or macOS with Python 3.10+ (when running from source or building)
- Dependencies in `requirements.txt`:
  - `pandas`
  - `numpy`
  - `openpyxl`
  - `xlrd`
  - `pyinstaller` (for building binaries)

---

## Running Offline Tests

```bash
python -m unittest test_schema_fixes test_regressions -v
```

## Troubleshooting & Logs

Errors and LM Studio diagnostics are logged to:
```text
%USERPROFILE%\TableauOfflineAI_error.log   (Windows)
~/TableauOfflineAI_error.log             (macOS)
```
