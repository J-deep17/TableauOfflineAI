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
- **Data Model & Concise Tableau Drag Guide**:
  - Automatically detects primary/foreign keys, directional cardinality (`1:1`, `1:M`, `M:1`, `M:M`), union candidates, and bridge tables.
  - Compares Tableau Logical Relationships (noodles) vs. Physical Joins (`Inner`, `Left`, `Right`, `Full Outer`).
  - Generates a clean, canvas-ordered **Tableau Data Source Steps** guide (with an optional **Show detailed reasons** toggle).
- **Tableau Workbook (`.twb` / `.twbx`) & Spreadsheet Support**:
  - Loads multi-sheet Excel files (`.xlsx`, `.xlsm`, `.xls`), CSVs (smart header detection, currency/percent cleaning, summary-row removal), and `.twb` / `.twbx` workbooks.
  - Inspects workbook data sources, physical joins, logical relationships, parameters, calculated fields, and embedded `.twbx` data files.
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
python -m unittest test_regressions.py -v
```

## Troubleshooting & Logs

Errors and LM Studio diagnostics are logged to:
```text
%USERPROFILE%\TableauOfflineAI_error.log   (Windows)
~/TableauOfflineAI_error.log             (macOS)
```
