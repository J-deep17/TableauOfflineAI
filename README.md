# Tableau Offline AI (Windows)

<p align="left">
  <img src="app_icon.png" alt="Tableau Offline AI Logo" width="72" />
</p>

An offline Windows desktop assistant for Tableau Desktop practical exam prep, data modeling, and workbook analysis using local LLMs via **LM Studio** (`http://localhost:1234/v1`).

All aggregations, LOD checks, table calculations, and relationship metrics are computed locally in `pandas` first—only lightweight schema metadata, max 3 sample rows, and verified aggregated facts are sent to your local model.

---

## Key Features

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

### Option 1: Download Standalone `.exe` (No Python Required)
1. Download `TableauOfflineAI.exe` from the [Releases](https://github.com/J-deep17/TableauOfflineAI/releases) page.
2. **Windows SmartScreen Note**: Because this open-source binary is not signed with a commercial CA/EV code-signing certificate, Windows Defender SmartScreen may show an *"Unknown publisher"* warning on first launch. Click **More info → Run anyway** (or verify the SHA-256 checksum listed on the release page), or run from source using Option 2 below.

### Option 2: Run Without Building (Recommended for Developers)
Double-click `RUN_WITHOUT_BUILDING.bat`, or run in PowerShell/Command Prompt:
```bash
pip install -r requirements.txt
python TableauOfflineAI.py
```

### Option 3: Build `.exe` Locally
1. Double-click `BUILD_EXE.bat` (requires Python 3.10+ and an internet connection for dependencies).
2. The standalone executable is created at `dist\TableauOfflineAI.exe` with `app_icon.ico` and Windows version metadata embedded.

---

## How to Use

1. **Start LM Studio**:
   - Open [LM Studio](https://lmstudio.ai/) (or any OpenAI-compatible local server).
   - Load a model and start the **Local Server** on `http://localhost:1234/v1`.
2. **Load Your Data**:
   - Click **Add Files...** (`Ctrl+O`) to load CSV, Excel, `.twb`, or `.twbx` files.
   - Check the **Data Model** tab for the relationship diagram and concise Tableau Data Source steps.
3. **Solve Exam Questions**:
   - Switch to **Exam Assistant**, review the **Schema Summary**, type your question, and press **Enter** (or click **Send / Solve**).

---

## Requirements

- Windows 10 / 11 with Python 3.10+ (when running from source or building)
- Dependencies in `requirements.txt`:
  - `pandas`
  - `numpy`
  - `openpyxl`
  - `xlrd`
  - `pyinstaller` (for building `.exe`)

---

## Running Offline Tests

```bash
python -m unittest test_regressions.py -v
```

## Troubleshooting & Logs

Errors and LM Studio diagnostics are logged to:
```text
%USERPROFILE%\TableauOfflineAI_error.log
```
