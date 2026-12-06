## Tableau Offline AI v1.1.0 — Windows & macOS, Dark Mode, TWB/TWBX & Exam Engine Upgrade

### What's New in v1.1.0

#### 1. Native Desktop UI, Dark Mode & MacBook Support
- **Windows & macOS Builds**: Release includes standalone `TableauOfflineAI.exe` (Windows) and `TableauOfflineAI-macOS.zip` (`TableauOfflineAI.app` for MacBook), plus `RUN_WITHOUT_BUILDING.bat` and `RUN_MACOS.command`.
- **Light, Dark & Match System Themes**: Switch themes anytime via `View -> Dark Mode` or `Settings -> Appearance Theme` across all tabs, dialogs, ERD diagrams, and chat transcripts.
- **Application Icon & Windows Metadata**: Custom multi-resolution application icon (`app_icon.ico` / `app_icon.png`) for the executable, window title bar, and taskbar, with embedded Windows `1.1.0.0` version metadata.
- **Standard Windows Desktop Styling**: Native `vista`/`aqua` light theme and crisp dark `clam` theme, top menu bar (`File`, `Edit`, `View`, `Help`), resizable horizontal splitter (`Dataset Explorer` + workspace tabs), and persistent bottom status bar.
- **ChatGPT/Claude-Style Prompt Composer**: Fixed bottom message box (`Enter` to send, `Shift+Enter` for newline) with quick follow-up buttons (`Shelf Placement`, `Formula`, `Fix Error`, `Explain`) and clean message blocks.
- **Interactive Schema Summary Before Solve**: Collapsible summary table in **Exam Assistant** showing detected tables, roles (`Fact`, `Dimension`, `Bridge`, `TWB Schema`), row/column counts, primary/foreign keys, and join cardinality before clicking **Send / Solve** (double-click a table to inspect columns and insert `[Field]` names).
- **Concise Data Source Drag Guide**: Simplified default **Tableau Data Source Steps** showing base table, drag order, join keys, cardinality, and noodle/type-cast notes (with an optional **Show detailed reasons** toggle).

#### 2. Tableau Workbook (`.twb` / `.twbx`) Support
- Parses `.twb` XML and `.twbx` packaged archives in `loader.py` to extract data source schemas, physical joins (`INNER`, `LEFT`, `RIGHT`, `FULL`), Tableau 2020.2+ logical relationships (`<object-graph>`), parameters, calculated fields (resolving `[Calculation_...]` references), and embedded CSV/Excel data files.
- Includes a **Workbook Details...** inspector dialog in the UI and feeds workbook metadata into prompt facts.

#### 3. Exam Engine, Relationship Accuracy & Token Efficiency
- **Minimal-Token Facts (`engine.py`)**: Never dumps full raw tables into prompts; guarantees schema metadata, column types, and max 3 compact sample rows stay within `facts_budget`, plus Pandas-verified pre-computations for `{FIXED / INCLUDE / EXCLUDE}` LOD expressions, Table Calculations (`RANK`, `RANK_DENSE`, `RUNNING_SUM`, `% of Total`, `Moving Avg`), and Filter Order of Operations.
- **Strict PK/FK & Join Analysis (`relationship_engine.py`)**: Requires 100% uniqueness for primary keys, exposes `foreign_keys` and directional cardinality (`1:1`, `1:M`, `M:1`, `M:M`), and compares Tableau Logical Relationships (noodles) vs. Physical Joins (`Inner`, `Left`, `Right`, `Full Outer`).
- **LM Studio Reliability (`llm.py`)**: Normalized `/v1` URLs, standard `logging` error logging, wall-clock timeout watchdog with clean stream cancellation, SSE `error` payload handling, and `<think>...</think>` tag stripping.
- **Data Cleaning Fixes (`loader.py`)**: Added percentage string parsing (`"15%"` -> `0.15`) and prevented bogus `"Total Sales"` auto-calculation from `Quantity * Cost` or `Rate`.

---

## 🚀 Tableau Offline AI v1.0.0 — Exam Helper Edition (Windows)

Tableau Offline AI is an offline AI assistant, practical exam guide, and schema relationship builder for Tableau Desktop using local LLMs (LM Studio / Ollama).

### 🎓 What's New in This Release

#### 1. Multi-Turn Exam Chat & Follow-Up Assistant
- **Continuous Conversation**:
  - Ask exam questions and continue chatting if you get stuck on a step, formula, or filter.
  - Full multi-turn context retention allows follow-up questions like *"Where do I drag this in Rows?"*, *"Show the exact formula"*, or *"How do I fix this error?"*.
  - Quick-action follow-up chips for one-click prompts.
- **🗑️ Clear Conversation**:
  - Easily reset conversation history and verified facts with a single click when starting a new exam question.
- **💾 Save Chat Transcript**:
  - Export your entire exam conversation and steps to Markdown/Text.

#### 2. Reliable One-Click Formula Copying
- **Always Copies the Exact Formula**:
  - `🧮 Copy Formula` extracts formulas directly from latest responses across code blocks, inline definitions, or multiline calculations.
  - Also supports highlighting any formula or text in the chatbox and clicking `Copy Formula` to copy the selected text immediately.
  - Guaranteed Windows OLE clipboard registration via forced event pump commits.
- **Formula Cheat Sheet**:
  - 27 curated exam formulas (LOD expressions, Table Calculations, Date functions, Conditional logic).
  - Copy formula syntax or complete step-by-step calculated field creation instructions with one click.

#### 3. Deterministic 100% Offline Schema & Drag Guide
- **Fast, Instant Schema Mapping**:
  - Generates table relationship graphs and Tableau drag guides instantly using deterministic profiling rules without waiting on LLMs.
  - Highlights confirmed vs. uncertain relationships, union candidates, and bridge tables.
  - Interactive diagram with Fit to Screen, Zoom In/Out, and panning.

#### 4. Smart Multi-Sheet Data Cleaning
- Automatically cleans multi-sheet Excel files (.xlsx, .xlsm, .xls) and CSVs.
- Detects genuine header rows below title blocks, drops empty columns/rows, and trims whitespace.
- Filters out summary/total rows to avoid skewing aggregations.
- Audits and displays a full cleaning log for all loaded sheets.

#### 5. Exact Fact Verification & 100% Offline Privacy
- Runs mathematical computations and aggregations in `pandas` first to ensure 0% hallucination.
- 100% offline — works seamlessly with LM Studio or Ollama on your local machine with zero external network access.

---

### 📦 How to Run
1. Download **`TableauOfflineAI.exe`** from the Assets below.
2. Double-click `TableauOfflineAI.exe` (no Python or package installation required).
3. (Optional) Run LM Studio or Ollama on `localhost:1234` for AI-assisted exam guidance.
