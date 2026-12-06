# Tableau Offline AI v1.0.0 (Windows & macOS)

An offline desktop assistant (Windows & MacBook) for Tableau Desktop practical exam prep, data modeling, and workbook analysis using local LLMs via **LM Studio** (`http://localhost:1234/v1`).

All aggregations, LOD checks, table calculations, and relationship metrics are computed locally in `pandas` first—only compact schema metadata and Pandas-verified facts are sent to your local model.

---

## Highlights

### 1. Native Desktop UI, Dark Mode & Cross-Platform Support
- **Windows & MacBook Downloads**: Standalone `TableauOfflineAI.exe` for Windows and `TableauOfflineAI-macOS.zip` (`TableauOfflineAI.app`) for macOS, plus `RUN_WITHOUT_BUILDING.bat` and `RUN_MACOS.command` source launchers.
- **Light, Dark & Match System Themes**: Switch themes anytime via `View -> Dark Mode`, `View -> Theme`, or `Settings -> Appearance Theme`.
- **ChatGPT/Claude-Style Exam Workspace**: Bottom prompt composer (`Enter` to send, `Shift+Enter` for newline), quick follow-up chips (`Shelf Placement`, `Formula`, `Fix Error`, `Explain`), multi-turn history, **New Chat**, and 1-click **Copy Answer**, **Copy Steps**, and **Copy Formula**.
- **Interactive Schema Summary & Concise Drag Guide**: Pre-flight schema table before solving (double-click any table to inspect columns and insert `[Field]` names) and clean canvas-ordered **Tableau Data Source Steps** (with optional **Show detailed reasons** toggle).

### 2. Hardware-Aware LM Studio Model & Settings Recommendations
- Automatically detects system RAM, CPU cores, and GPU VRAM (Windows / macOS Apple Silicon / Linux) inside **Settings -> Recommended Models & LM Studio Settings** (and **Help -> Recommended Models & LM Studio Guide...**).
- Recommends the fastest local models (`Q4_K_M`) and optimal LM Studio settings (`Context Length`, `Max Concurrent Predictions = 1`, `GPU Offload`, `Reasoning / Thinking` guidance) for your hardware, with a 1-click **Apply App Preset** button.

### 3. Tableau Workbook (`.twb` / `.twbx`) Import, Auto-Builder & Smart Spreadsheet Support
- **Auto-Build `.twbx` Workbooks (`Build .twbx (Tableau)...`)**: Packages your active tables, logical relationships (including auto-generated bridge tables when needed), extracted Calculated Fields, solution/starter Worksheets (`Rows`, `Columns`, `Marks`), and an executive Dashboard into a `.twbx` ready to open directly in **Tableau Public Desktop (2024.1.2+)** or Tableau Desktop.
- Parses `.twb` XML and `.twbx` archives for data source schemas, physical joins, logical relationships (`<object-graph>`), parameters, calculated fields, and embedded data files, plus multi-sheet Excel/CSV cleaning and **Workbook Details...** inspection.
- **Strict Relationship Accuracy, Bridge Table Warnings & CSV Export**:
  - Measures real row-level match coverage, labels partial 1:1 relationships as `1:0..1` (subset extensions), avoids double-counting snapshot subsets as Unions, prioritizes real fact-to-parent links (e.g. Maven `order_items` -> `orders`), and flags multi-valued ID cells (e.g. `"6969, 8134"`) with UI warnings and a 1-click **Export Bridge Table...** CSV button in the **Data Model** tab.
  - Smart loader preserves mixed-text date columns and real records starting with `"Total..."` while still removing verified summary rows.
- Strict PK/FK detection (`1:1`, `1:0..1`, `1:M`, `M:1`, `M:M`), union/bridge detection, and Formula Reference validation against active dataset columns.

---

## Downloads & First Launch

### Windows
- Download **`TableauOfflineAI.exe`** (and optional `TableauOfflineAI.exe.sha256`).
- *SmartScreen Note*: Because this open-source binary does not use a commercial code-signing certificate, Windows Defender SmartScreen may prompt *"Windows protected your PC"* on first run. Click **More info -> Run anyway**.

### MacBook (macOS)
- Download **`TableauOfflineAI-macOS.zip`**, double-click to unzip, and drag **`TableauOfflineAI.app`** into **Applications**.
- *Gatekeeper Note*: Because the `.app` is unsigned (no Apple Developer ID), on first launch **Right-click** `TableauOfflineAI.app` -> **Open** (or run `xattr -cr /Applications/TableauOfflineAI.app` in Terminal).
