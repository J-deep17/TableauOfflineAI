# Tableau Offline AI (Windows & macOS)

<p align="left">
  <img src="app_icon.png" alt="Tableau Offline AI Logo" width="84" />
</p>

An offline desktop assistant (Windows & MacBook) for **Tableau Desktop practical exam prep, automated relational data modeling, and workbook analysis** powered by `pandas` and local LLMs via **LM Studio** (`http://localhost:1234/v1`).

All aggregations, LOD checks, table calculations, key uniqueness checks, and join coverage metrics are computed **locally in `pandas` first**—never raw-dumping entire spreadsheets into prompts. Only compact schema metadata, at most 3 sample rows per table, and Pandas-verified facts are sent to your local model.

---

## Table of Contents

- [How It Works](#how-it-works)
- [Core Features](#core-features)
- [Quick Start & Downloads](#quick-start--downloads)
- [LM Studio Setup & Hardware Performance Guide](#lm-studio-setup--hardware-performance-guide)
- [Keyboard Shortcuts & Controls](#keyboard-shortcuts--controls)
- [Project Architecture](#project-architecture)
- [Running Offline Tests & Building Binaries](#running-offline-tests--building-binaries)
- [Configuration & Logs](#configuration--logs)
- [License](#license)

---

## How It Works

```text
  CSV / Excel (.xlsx/.xlsm/.xls) / Tableau (.twb/.twbx)
                         │
                         ▼
         Smart Loader & Audit Cleaner (loader.py)
     • Detects real headers below title banners
     • Preserves mixed-text date columns & genuine records
     • Cleans currency/percentages & audits every change
                         │
                         ▼
       Deterministic Schema Engine (relationship_engine.py)
     • Computes exact PK/FK uniqueness & row-level match rates
     • Builds a loop-free Tableau logical tree (DAG)
     • Flags multi-ID cells -> 1-click Bridge Table CSV export
                         │
                         ▼
         Pandas Fact Verifier (engine.py)  +  Local LLM (llm.py)
     • Pre-computes exact totals, LODs, & Top-N slices
     • Streams concise step-by-step Tableau exam guidance
```

---

## Core Features

### 1. Data Model Tab & Relationship Engine
- **Interactive Entity-Relationship Canvas**: Visualizes Fact, Dimension, Bridge/Junction, Union, and Disconnected tables with **Fit**, **Zoom +**, **Zoom -**, **100%**, drag-to-pan, and `Ctrl/Cmd + Scroll` zooming.
- **Strict Key & Cardinality Detection**:
  - Understands camelCase, snake_case, ALL-CAPS compact keys (`PEAKID`, `EXPID`, `MEMBID`), abbreviations (`Emp ID` ↔ `Employee ID`), and business aliases (`Postal Code` ↔ `zip`).
  - Guards against common false positives: measures, dates, calendar fields (`Year`/`Month`), generic descriptive columns, and coincidental bare `id = id` integer sequences across unrelated tables.
  - Labels directional cardinality (`1:1`, `1:M`, `M:1`, `M:M`) and partial subset extensions (`1:0..1` when one table is an optional subset of a larger table).
- **Multi-Valued Key Detection & Bridge Table CSV Export**:
  - Detects cells containing packed IDs (e.g., `"6969, 8134"`), computes true row-level match coverage (`Row Match A` / `Row Match B`), surfaces warnings in the UI banner, and provides a 1-click **Export Bridge Table...** button (`[Object Key, Split ID]`) ready for Tableau.
- **Unions, Role-Playing Keys & Self-Joins**:
  - Distinguishes genuine append tables (e.g., `Orders` + `Orders Add-On`) from same-schema subset snapshots so rows are never double-counted.
  - Reports role-playing foreign keys (`Origin Airport ID` / `Dest Airport ID`), loop-omitted diamond paths, and single-table self-joins (`Manager ID` → `Employee ID`).
- **Logical vs. Physical Join Guide**: Compares Tableau **Logical Relationships (noodles)** against Physical Joins (`Inner`, `Left`, `Right`, `Full Outer`), ordered cleanly from the base table outward (**Show detailed reasons** toggle available).

### 2. Exam Assistant Tab (Multi-Turn Chat Workspace)
- **Active Schema Summary**: Collapsible pre-flight table displaying detected roles, row/column counts, primary/foreign keys, and join keys before clicking **Send / Solve**. Double-click any row to inspect its columns and insert `[Field Name]` straight into your question.
- **ChatGPT/Claude-Style Prompt Composer**:
  - Multi-turn conversation with full follow-up context (`New Chat`, `Save...`, `Stop`).
  - One-click quick follow-up buttons: **Shelf Placement**, **Formula**, **Fix Error**, **Explain**.
  - One-click copy tools: **Copy Answer**, **Copy Steps** (numbered actions only), and **Copy Formula** (extracts the calculated field or copies your highlighted selection).
  - Inspect pre-computed numbers anytime via **Verified Facts...**.

### 3. Tableau Workbook (`.twb` / `.twbx`) Support
- Parses `.twb` XML and `.twbx` packaged archives to inspect data sources, tables, physical joins, Tableau 2020.2+ logical relationships (`<object-graph>`), parameters, calculated fields (resolving internal `[Calculation_...]` IDs to readable captions), and embedded CSV/Excel data files via **Workbook Details...**.

### 4. Formula Reference Tab
- Searchable reference library of **34 curated Tableau exam formulas** across **6 categories**:
  - `Aggregation & LOD`
  - `Table Calculations`
  - `Filters & Order of Operations`
  - `Date Functions`
  - `Conditional Logic & Text`
  - `Financial & Business Ratios`
- Validates formula fields live against your selected dataset columns (`Ready`, `Needs [...]`, or `Compute Using` guidance), with **Copy Formula** and **Copy with Steps** buttons.

### 5. Smart Data Cleaning & Audit Trail
- Loads CSVs (UTF-8 / CP1252 / Latin-1, comma/semicolon/tab delimiters) and multi-sheet Excel workbooks (`.xlsx`, `.xlsm`, `.xls`) where every sheet loads as a separate table.
- Automatically locates real headers below report banners/title rows, drops empty columns/rows, converts currency and percentage strings (`"15%"` → `0.15`), protects mixed-text columns (`"1976-77"`, `"c. 1964"`) from accidental NaN coercion, verifies numeric totals before stripping trailing summary rows (keeping real rows like `"Total Eclipse"`), and records every change under **Cleaning Log...**.

### 6. Light, Dark & Match System Appearance
- Toggle themes anytime from **View → Dark Mode**, **View → Theme** (`Light`, `Dark`, `Match System`), or **Settings → Appearance Theme**.
- Automatically themes all tabs, dialogs, ERD diagrams, syntax cards, scrollbars, and native window chrome (including custom dark menu bar and dark titlebar on Windows, and native OS theme detection on Windows/macOS).

---

## Quick Start & Downloads

### Windows
- **Option 1 — Standalone Executable (Recommended)**
  1. Download `TableauOfflineAI.exe` from the [Releases](https://github.com/J-deep17/TableauOfflineAI/releases/tag/v1.0.0) page.
  2. *(Optional)* Verify integrity in PowerShell against `TableauOfflineAI.exe.sha256`:
     ```powershell
     Get-FileHash .\TableauOfflineAI.exe -Algorithm SHA256
     ```
  3. *SmartScreen Note*: Because this open-source binary is not signed with a commercial CA/EV certificate, Windows Defender SmartScreen may show *"Windows protected your PC"* on first launch. Click **More info → Run anyway**, or run from source below.
- **Option 2 — Run From Source**
  - Double-click **`RUN_WITHOUT_BUILDING.bat`**, or run:
    ```powershell
    pip install -r requirements.txt
    python TableauOfflineAI.py
    ```

### MacBook (macOS)
- **Option 1 — Standalone `.app` Bundle**
  1. Download `TableauOfflineAI-macOS.zip` from the [Releases](https://github.com/J-deep17/TableauOfflineAI/releases/tag/v1.0.0) page.
  2. *(Optional)* Verify checksum in Terminal against `TableauOfflineAI-macOS.zip.sha256`:
     ```bash
     shasum -a 256 TableauOfflineAI-macOS.zip
     ```
  3. Unzip `TableauOfflineAI-macOS.zip` and move **`TableauOfflineAI.app`** to **`/Applications`**.
  4. *Gatekeeper Note*: Because the `.app` is unsigned (no Apple Developer ID), macOS may warn on first open. **Right-click** `TableauOfflineAI.app` → **Open** → **Open**, or run once in Terminal:
     ```bash
     xattr -cr /Applications/TableauOfflineAI.app
     ```
- **Option 2 — Run From Source**
  - Run `./RUN_MACOS.command` or:
    ```bash
    pip3 install -r requirements.txt
    python3 TableauOfflineAI.py
    ```

---

## LM Studio Setup & Hardware Performance Guide

1. Install and open [LM Studio](https://lmstudio.ai/) (or any OpenAI-compatible local server).
2. Download a GGUF/MLX model matched to your laptop's GPU VRAM / Apple Silicon memory (see table below).
3. Go to **Local Server** in LM Studio, load the model, and start the server on **`http://localhost:1234/v1`**.
4. Inside **Tableau Offline AI → Settings**, check **Recommended Models & LM Studio Settings**—the app automatically detects your OS, RAM, CPU cores, and GPU VRAM and lets you click **Apply App Preset** to configure optimal `Max Output Tokens`, `Facts Budget`, and `Timeout`.

| Hardware Tier | Best Models (`Q4_K_M`) | Recommended LM Studio Load & Inference Settings |
|---|---|---|
| **Entry Laptop** *(8 GB RAM / CPU or ≤4 GB GPU)* | `Qwen 2.5 3B Instruct` (~2.0 GB), `Qwen 3.5 4B` / `Qwen 3 4B` (Thinking OFF), `Llama 3.2 3B Instruct` | Context `6144`, Max Concurrent Predictions `1`, Unified KV Cache `OFF`, Reasoning/Thinking `OFF` |
| **Standard Laptop** *(6–8 GB GPU VRAM, or 16 GB MacBook M-series)* | `Qwen 2.5 7B Instruct` (~4.7 GB — best speed/accuracy, ~5–15s), `Qwen 3.5 4B` (~2.7 GB), `Qwen 2.5 Coder 7B Instruct` | Context `8192`, Max Concurrent Predictions `1`, **GPU Offload Max (all layers)**, Offload KV Cache `ON`, Flash Attention / Q8_0 `ON`, Thinking `OFF` / Low |
| **High-VRAM Laptop / Mac** *(12–16 GB VRAM, or 24–36 GB MacBook)* | `Qwen 2.5 14B Instruct` (~9.0 GB), `Qwen 3 14B` (Thinking OFF/Low), `Qwen 3.5 9B` (~5.8 GB) | Context `12288` (or `8192`), Max Concurrent Predictions `1`, **GPU Offload Max**, Offload KV Cache `ON`, Flash Attention `ON` |
| **Workstation / Max Mac** *(24+ GB VRAM, or 48+ GB MacBook Pro/Max)* | `Qwen 3.5 27B` / `Qwen 3 32B` (~17–20 GB), `Qwen 2.5 32B Instruct` | Context `16384`, Max Concurrent Predictions `1`, **GPU Offload Max**, Reasoning `Low` / `Medium` |

> [!TIP]
> - Keep **Max Concurrent Predictions = `1`** in LM Studio (`4` quadruples KV cache VRAM usage, while Tableau Offline AI only sends 1 query at a time).
> - **Eject unused embedding models** (e.g., `nomic-embed`)—this app computes relationships locally without embeddings.
> - If answers take 180s+ on a 6–8 GB laptop GPU, your loaded model (such as a 14B–27B file) is spilling into system RAM or spending ~800+ tokens in hidden reasoning. Switch to a `4B`–`8B` `Q4_K_M` model with 100% GPU Offload and turn Reasoning/Thinking **OFF**.

---

## Keyboard Shortcuts & Controls

| Action | Windows | macOS |
|---|---|---|
| Add CSV / Excel / `.twb` / `.twbx` files | `Ctrl+O` | `Cmd+O` |
| Send question in Exam Assistant | `Enter` or `Ctrl+Enter` | `Enter` or `Cmd+Return` |
| Insert newline in question box | `Shift+Enter` | `Shift+Enter` |
| Zoom Data Model canvas | `Ctrl + MouseWheel` | `Cmd + Scroll` |
| Pan Data Model canvas | Click & drag canvas | Click & drag canvas |
| Inspect table columns / insert `[Field]` | Double-click row in Schema Summary | Double-click row in Schema Summary |
| Copy formula syntax | Double-click row in Formula Reference | Double-click row in Formula Reference |

---

## Project Architecture

| File | Purpose |
|---|---|
| [TableauOfflineAI.py](TableauOfflineAI.py) | Native Tkinter desktop GUI (Explorer, Data Model canvas, Exam Assistant chat, Hardware Settings, Formula Reference, Dark/Light theming) |
| [relationship_engine.py](relationship_engine.py) | Column profiling, FK/PK & composite detection, cardinality (`1:1`, `1:0..1`, `1:M`, `M:M`), row-level match rates, bridge tables, unions, role-playing keys, self-joins, and drag guide generator |
| [engine.py](engine.py) | Fact table selection, safe loop-free merging, Pandas verification (`SUM`, `AVG`, `COUNTD`, LODs, Table Calcs, Top-N, Order of Operations), Schema Summary rows, and numeric consistency checks |
| [loader.py](loader.py) | Multi-sheet Excel/CSV loader, header detection, currency/percent cleaning, summary-row verification, audit logging, and `.twb`/`.twbx` XML workbook parser |
| [exam_formatter.py](exam_formatter.py) | Structured markdown chat renderer (Light/Dark), step & formula extractors, and 34-formula exam catalog validator |
| [llm.py](llm.py) | Standard-library HTTP streaming client for LM Studio (`/v1/chat/completions`, `/v1/models`), SSE error handling, `<think>` tag stripping, and timeout watchdog |
| [test_schema_fixes.py](test_schema_fixes.py) | Core schema & loader correctness test suite (13 tests, no GUI required) |
| [test_regressions.py](test_regressions.py) | End-to-end engine, formatter, LLM, hardware profiler, dark mode, and Tkinter UI test suite (27 tests) |
| [TableauOfflineAI.spec](TableauOfflineAI.spec) & [version_info.txt](version_info.txt) | Cross-platform PyInstaller spec (Windows `.exe` + macOS `.app`) and Windows PE metadata |
| [.github/workflows/build.yml](.github/workflows/build.yml) | Multi-OS CI workflow (`windows-latest` & `macos-latest`) that runs all 40 tests, packages binaries, generates `.sha256` checksums, and publishes releases |

---

## Running Offline Tests & Building Binaries

- **Run the full 40-test suite locally:**
  ```bash
  python -m unittest test_schema_fixes test_regressions -v
  ```
- **Run schema & loader logic tests only (headless Linux/no `tkinter`):**
  ```bash
  python -m unittest test_schema_fixes -v
  ```
- **Build Windows executable locally:**
  Double-click **`BUILD_EXE.bat`** (outputs `dist\TableauOfflineAI.exe`) or run:
  ```bash
  pyinstaller --noconfirm --clean TableauOfflineAI.spec
  ```
- **Build macOS `.app` bundle locally:**
  ```bash
  pyinstaller --noconfirm --clean TableauOfflineAI.spec
  ```

---

## Configuration & Logs

Saved user preferences (LM Studio URL, model, token budget, timeout, and theme) and error/LM Studio diagnostics are stored locally in your user directory:

| Purpose | Windows | macOS |
|---|---|---|
| Saved Settings | `%USERPROFILE%\.tableau_offline_ai.json` | `~/.tableau_offline_ai.json` |
| Error & Diagnostics Log | `%USERPROFILE%\TableauOfflineAI_error.log` | `~/TableauOfflineAI_error.log` |

*(You can inspect Data Cleaning logs directly inside the app via **Cleaning Log...** or **View → Data Cleaning Log...**.)*

---

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 J-deep17.
