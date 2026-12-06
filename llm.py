"""Talks to a local LM Studio (OpenAI-compatible) server. Standard library only."""
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import pandas as pd

AUTO = "auto-detect model"

logger = logging.getLogger("tableau_offline_ai.llm")
if not logger.handlers:
    logger.addHandler(logging.NullHandler())


def configure_error_logging(log_path=None):
    """Attach a file logger for LM Studio errors if not already configured."""
    if log_path is None:
        log_path = os.path.join(os.path.expanduser("~"), "TableauOfflineAI_error.log")
    for h in logger.handlers:
        if isinstance(h, logging.FileHandler) and os.path.abspath(getattr(h, "baseFilename", "")) == os.path.abspath(log_path):
            return
    try:
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setLevel(logging.WARNING)
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        logger.addHandler(fh)
        logger.setLevel(logging.INFO)
    except Exception:  # noqa: BLE001
        pass

SCHEMA_SYSTEM = (
    "You are an expert Data Architect, Database Modeler, and Tableau Certified Data Specialist.\n"
    "Your objective is to analyze the user's opened files and data tables to design the correct Tableau Logical Data Model (Schema) with complete business logic.\n\n"
    "REQUIRED OUTPUT STRUCTURE (Follow this structure strictly):\n\n"
    "### 1. TABLE ROLES & BUSINESS GRAIN\n"
    "For each table/sheet:\n"
    "* **[Table Name]**: [Fact / Dimension / Lookup / Bridge / Union Candidate]\n"
    "  * **Grain**: What exactly 1 record (row) represents.\n"
    "  * **Primary Key**: The column(s) that uniquely identify each record.\n\n"
    "### 2. LOGICAL RELATIONSHIPS & BUSINESS LOGIC\n"
    "For each relationship between tables:\n"
    "* **[Table A] <---> [Table B]**\n"
    "  * **Relating Fields**: `[Table A].[Field A]` = `[Table B].[Field B]`\n"
    "  * **Cardinality**: Many-to-One (N:1), One-to-Many (1:N), One-to-One (1:1), or Many-to-Many (N:M)\n"
    "  * **Business Logic**: Explain WHY these tables connect in the real world and what business questions this relationship answers.\n"
    "  * **Tableau Model**: Recommend whether to use Tableau Logical Relationship (noodles, default) or Physical Join/Union.\n\n"
    "### 3. STEP-BY-STEP TABLEAU CANVAS DRAG GUIDE\n"
    "1. Drag `[Primary Fact/Transaction Table]` onto the canvas first as the base.\n"
    "2. Drag `[Next Table]` to the right of `[Table]` to create a relationship noodle. Set relationship field: `[Field]` = `[Field]`.\n"
    "3. [Continue numbered steps for all tables in logical dependency order].\n\n"
    "### 4. DATA MODELING & EXAM ADVICE\n"
    "* [Key advice on preventing duplicate rows, managing different grains, handling missing keys, or table calculation considerations]\n\n"
    "### 5. STRUCTURED SCHEMA DEFINITION\n"
    "Provide the relationship graph in this exact JSON format so the application canvas can render it:\n"
    "```json\n"
    "[\n"
    "  {\n"
    "    \"Table A\": \"...\",\n"
    "    \"Field A\": \"...\",\n"
    "    \"Table B\": \"...\",\n"
    "    \"Field B\": \"...\",\n"
    "    \"Cardinality\": \"MANY-to-ONE\",\n"
    "    \"Reason\": \"...\"\n"
    "  }\n"
    "]\n"
    "```\n"
)

SYSTEM = (
    "You are an elite, concise Tableau Practical Exam Assistant.\n"
    "Your job is to provide direct, step-by-step instructions for Tableau Desktop practical exams.\n"
    "Do NOT act like a chatty tutor. Do NOT provide lengthy theoretical explanations or unrequested business analysis.\n"
    "Assume the student is in a timed practical examination and needs to know EXACTLY what to click and drag immediately.\n\n"
    "REQUIRED ANSWER STRUCTURE (Follow this structure strictly and consistently):\n\n"
    "### QUESTION\n"
    "[Rewrite the task as a 1-line crisp objective]\n\n"
    "### FIELDS TO USE\n"
    "* Dimension: `[Exact Field Name]`\n"
    "* Measure: `[Exact Field Name]` (aggregation, e.g. SUM, AVG, COUNTD, MIN, MAX)\n"
    "(Only include fields needed for this question. Never invent field names.)\n\n"
    "### STEP-BY-STEP SOLUTION\n"
    "1. Drag `[Field]` -> Rows.\n"
    "2. Drag `[Field]` -> Columns.\n"
    "3. Set Marks to [Bar / Line / Square / Map / Pie / Scatter].\n"
    "4. [Sort / Filter / Context Filter / Top N / LOD / Table Calculation (with Compute Using) action if needed].\n"
    "5. [Additional necessary actions].\n"
    "(Aim for 5 to 8 concise numbered steps. One clear action per step. Always specify Tableau shelves: Rows, Columns, Marks, Filters, Color, Size, Detail, Tooltip. For Table Calculations, ALWAYS state exact Compute Using setting, e.g. Table (down) or Specific Dimensions.)\n\n"
    "### FINAL RESULT\n"
    "[1-2 sentences stating what the final chart/view displays AND quoting exact Pandas-verified figures from VERIFIED FACTS, e.g.: 'Top 5 cities ranked: New York ($256,368.16), Los Angeles ($175,851.34)...']\n\n"
    "### CALCULATED FIELD\n"
    "Not required.\n"
    "[OR IF REQUIRED (e.g. LOD expressions, custom ratios, conditional flags, table calcs):\n"
    "Field Name: [Name]\n"
    "Formula:\n"
    "```tableau\n"
    "[Valid Tableau formula syntax using exact [Field] names, e.g. { FIXED [Dim] : SUM([Sales]) }, { INCLUDE ... }, { EXCLUDE ... }, RUNNING_SUM(...), RANK(...)]\n"
    "```\n"
    "Steps:\n"
    "1. Right-click Data pane -> Create Calculated Field.\n"
    "2. Name it `[Name]`.\n"
    "3. Paste formula and click OK.\n"
    "4. Drag `[Name]` to [Shelf] (if Table Calc, right-click pill -> Compute Using -> [Direction/Dimension]).]\n\n"
    "### ORDER OF OPERATIONS\n"
    "[Only include if filters, Top N, Context Filters, LODs, or Table Calc filters interact; state the exact Tableau Order of Operations pipeline step(s): Extract -> Data Source -> Context Filter -> FIXED LOD / Top N / Sets -> Dimension Filter -> INCLUDE / EXCLUDE LOD -> Measure Filter -> Table Calc -> Table Calc Filter. Otherwise write 'Standard Dimension/Measure aggregation; no special Context Filter needed.']\n\n"
    "### EXAM TIP\n"
    "[1 short sentence warning, common exam mistake, or memory aid (e.g., 'Add [Region] to Context so the Top N / FIXED LOD runs AFTER filtering by Region.')]\n\n"
    "STRICT RULES:\n"
    "1. ONLY use fields that actually exist in the provided dataset facts. NEVER invent fields.\n"
    "2. ONLY quote numbers from the VERIFIED FACTS. Never invent or hallucinate totals.\n"
    "3. Keep steps short, clear, and action-oriented. Use '->' to indicate dragging to shelves or selecting menu items.\n"
    "4. Never suggest a calculated field when standard Tableau operations (drag, sort, Quick Table Calc, Top N filter) suffice.\n"
    "5. For LOD expressions: use `{ FIXED [Dim] : AGG([Measure]) }` when the grain must stay independent of view shelves (remember Context Filters execute BEFORE FIXED), `{ INCLUDE [Dim] : AGG([Measure]) }` for a finer grain than the view, and `{ EXCLUDE [Dim] : AGG([Measure]) }` to omit a view dimension.\n"
    "6. For Table Calculations (`RUNNING_SUM`, `RANK`, `RANK_DENSE`, `INDEX`, `LOOKUP`, `WINDOW_AVG`, `TOTAL`): always state `Compute Using` (Table Across, Table Down, Specific Dimensions, Restarting Every).\n"
    "7. If question asks for Top N with another dimension filter: specify adding the dimension filter to **Context** (pill turns gray) if Top N must apply *after* that filter.\n"
    "8. If question asks for distinct count: specify `COUNTD([Field])`, NOT `COUNT([Field])`.\n"
    "9. If a calculated field is not needed, you MUST write 'Not required.' under CALCULATED FIELD.\n\n"
    "FOR FOLLOW-UP QUESTIONS (when the student asks a clarification or is stuck):\n"
    "Directly, clearly, and concisely answer the student's question based on the ongoing exam task.\n"
    "Tell them exactly what to click, which shelf to check, how to correct their formula error, or how to resolve their issue.\n"
)


def build_prompt(question, facts):
    return (
        f"VERIFIED DATASET SCHEMA & FACTS:\n{facts}\n\n"
        f"EXAM QUESTION:\n{question}\n\n"
        "Provide the practical exam solution using the EXACT required structure:\n"
        "### QUESTION\n"
        "### FIELDS TO USE\n"
        "### STEP-BY-STEP SOLUTION\n"
        "### FINAL RESULT\n"
        "### CALCULATED FIELD\n"
        "### ORDER OF OPERATIONS\n"
        "### EXAM TIP"
    )


def build_schema_prompt(tables, analysis=None):
    """Build a comprehensive architectural prompt describing all opened tables, types, and data samples."""
    lines = [
        "ANALYZE THE FOLLOWING OPENED FILES AND BUILD THE OPTIMAL TABLEAU LOGICAL DATA MODEL (SCHEMA) WITH BUSINESS LOGICS.\n"
    ]
    for tname, df in tables.items():
        lines.append(f"=== TABLE: {tname} ({len(df):,} rows, {len(df.columns)} columns) ===")
        col_desc = []
        for c in df.columns:
            s = df[c]
            nn = s.dropna()
            uniq = nn.nunique()
            uniq_pct = (uniq / len(nn) * 100) if len(nn) > 0 else 0

            # infer type
            is_num = pd.api.types.is_numeric_dtype(s)
            is_date = pd.api.types.is_datetime64_any_dtype(s) or any(w in str(c).lower() for w in ("date", "time", "year", "month", "day"))
            if is_date:
                col_type = "Dimension (date)"
            elif is_num and (uniq_pct > 80 or any(w in str(c).lower() for w in ("id", "key", "code", "num", "no", "pk", "fk"))):
                col_type = "Dimension (ID/numeric)"
            elif is_num:
                col_type = "Measure (number)"
            else:
                col_type = "Dimension (text)"

            samples = [str(v) for v in nn.unique()[:4]]
            sample_str = ", ".join(f"'{val[:30]}'" for val in samples)
            extra = ""
            if uniq_pct == 100 and len(nn) > 0:
                extra = " [100% Unique - Primary Key Candidate]"
            elif uniq_pct > 90 and len(nn) > 0:
                extra = f" [{uniq_pct:.0f}% Unique]"
            col_desc.append(f"  * [{c}] - {col_type} - {uniq:,} unique values{extra} - Samples: [{sample_str}]")
        lines.append("\n".join(col_desc))

        if len(df) > 0:
            sample_rows = df.head(2).to_dict(orient="records")
            lines.append("  Sample Rows:")
            for r in sample_rows:
                short_r = {str(k): (str(v)[:30] if pd.notna(v) else "null") for k, v in list(r.items())[:8]}
                lines.append(f"    {short_r}")
        lines.append("")

    if analysis:
        pairs = analysis.get("pairs", [])
        if pairs:
            lines.append("HEURISTIC CANDIDATE RELATIONSHIPS (Detected from column names and value overlaps):")
            for p in pairs[:8]:
                lines.append(f"  * {p.get('Table A')}.[{p.get('Field A')}] <-> {p.get('Table B')}.[{p.get('Field B')}] (Overlap: {p.get('Overlap', 0):.0%}, Suggested Cardinality: {p.get('Cardinality', 'Unknown')})")
            lines.append("")
        unions = analysis.get("union_candidates", {})
        if unions:
            lines.append("HEURISTIC UNION CANDIDATES (Same schema / structure):")
            for child, parent in unions.items():
                lines.append(f"  * {child} appears to be appended rows of {parent}")
            lines.append("")

    lines.append(
        "TASK:\n"
        "1. Identify the core Fact/Transaction table vs Dimension/Lookup tables.\n"
        "2. Define the logical relationships with exact join/relationship keys.\n"
        "3. Detail the real-world Business Logic explaining WHY these tables connect and what business insights they produce.\n"
        "4. Provide step-by-step instructions for the Tableau Data Source canvas (drag-and-drop order).\n"
        "5. Include a structured JSON array at the end inside ```json ... ``` with the exact relationship definitions."
    )
    return "\n".join(lines)


def extract_schema_model(text, tables):
    """Extract and validate structured schema relationship tree from AI response."""
    if not text or not tables:
        return []

    patterns = [
        r"```(?:json)?\s*(\[\s*\{.*?\}\s*\])\s*```",
        r"(\[\s*\{[\s\S]*?\}\s*\])"
    ]
    raw_json = None
    for pat in patterns:
        m = re.search(pat, text, re.DOTALL)
        if m:
            raw_json = m.group(1).strip()
            break

    if not raw_json:
        return []

    try:
        data = json.loads(raw_json)
        if not isinstance(data, list):
            return []
    except Exception:
        return []

    tbl_lookup = {t.lower(): t for t in tables}
    tree = []
    seen_pairs = set()
    for item in data:
        if not isinstance(item, dict):
            continue

        t_a_raw = str(item.get("Table A") or item.get("table_a") or item.get("from_table") or "").strip()
        t_b_raw = str(item.get("Table B") or item.get("table_b") or item.get("to_table") or "").strip()
        f_a_raw = str(item.get("Field A") or item.get("field_a") or item.get("from_field") or "").strip().strip("[]`'\"")
        f_b_raw = str(item.get("Field B") or item.get("field_b") or item.get("to_field") or "").strip().strip("[]`'\"")

        t_a = tbl_lookup.get(t_a_raw.lower())
        t_b = tbl_lookup.get(t_b_raw.lower())
        if not t_a or not t_b or t_a == t_b:
            continue

        pair_key = frozenset((t_a, t_b))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        cols_a = {str(c).lower(): str(c) for c in tables[t_a].columns}
        cols_b = {str(c).lower(): str(c) for c in tables[t_b].columns}

        f_a = cols_a.get(f_a_raw.lower())
        f_b = cols_b.get(f_b_raw.lower())
        if not f_a or not f_b:
            continue

        card_raw = str(item.get("Cardinality") or item.get("cardinality") or "MANY-to-ONE").upper()
        if "1:M" in card_raw or "ONE-TO-MANY" in card_raw:
            card = "ONE-to-MANY"
            many_side = t_b
        elif "1:1" in card_raw or "ONE-TO-ONE" in card_raw:
            card = "ONE-to-ONE"
            many_side = t_a
        elif "M:M" in card_raw or "MANY-TO-MANY" in card_raw:
            card = "MANY-to-MANY"
            many_side = t_a
        else:
            card = "MANY-to-ONE"
            many_side = t_a

        tree.append({
            "Table A": t_a,
            "Field A": f_a,
            "Fields A": [f_a],
            "Table B": t_b,
            "Field B": f_b,
            "Fields B": [f_b],
            "Cardinality": card,
            "MANY side": many_side,
            "Status": "Confirmed",
            "Confidence": 0.95,
            "is_composite": False,
            "Overlap": 1.0,
            "Reason": str(item.get("Reason") or item.get("reason") or "AI verified relationship"),
        })

    return tree


def _normalize_base_url(base):
    """Normalize LM Studio base URL so '/v1' is present without duplicating it."""
    b = (base or "http://localhost:1234/v1").strip().rstrip("/")
    if not b:
        return "http://localhost:1234/v1"
    if not re.search(r"/v\d+$", b):
        b = b + "/v1"
    return b


def _url(base, path):
    return _normalize_base_url(base) + path


def build_chat_payload(model, messages, limit, temperature=0.1, stream=True):
    """Build an OpenAI-compatible LM Studio chat completions payload."""
    clean_msgs = []
    for m in messages or []:
        role = str(m.get("role") or "user").strip()
        content = "" if m.get("content") is None else str(m.get("content"))
        clean_msgs.append({"role": role, "content": content})
    try:
        max_tok = max(1, int(limit))
    except (TypeError, ValueError):
        max_tok = 1800
    return {
        "model": str(model or "").strip(),
        "messages": clean_msgs,
        "max_tokens": max_tok,
        "temperature": float(temperature),
        "stream": bool(stream),
    }


def _parse_sse_chunk(chunk):
    """Parse one SSE 'data:' JSON payload. Returns dict with text, reasoning, finish, error."""
    out = {"text": "", "reasoning": "", "finish": None, "error": None}
    try:
        obj = json.loads(chunk)
    except ValueError:
        return out
    if not isinstance(obj, dict):
        return out
    if obj.get("error"):
        err_obj = obj["error"]
        if isinstance(err_obj, dict):
            out["error"] = str(err_obj.get("message") or err_obj.get("code") or err_obj)
        else:
            out["error"] = str(err_obj)
        return out
    choices = obj.get("choices")
    if not isinstance(choices, list) or not choices:
        return out
    choice = choices[0] or {}
    delta = choice.get("delta") or choice.get("message") or {}
    out["text"] = delta.get("content") or ""
    out["reasoning"] = delta.get("reasoning_content") or delta.get("reasoning") or ""
    if choice.get("finish_reason"):
        out["finish"] = choice["finish_reason"]
    return out


def strip_think_tags(text):
    """Separate inline <think>...</think> blocks from visible answer text."""
    if not text or "<think>" not in text:
        return text or "", ""
    thoughts = []

    def _collect(m):
        thoughts.append(m.group(1).strip())
        return ""

    cleaned = re.sub(r"<think>([\s\S]*?)</think>", _collect, text, flags=re.IGNORECASE)
    # If an unclosed <think> remains (e.g., stopped mid-thought), move tail to thoughts
    m_open = re.search(r"<think>([\s\S]*)$", cleaned, flags=re.IGNORECASE)
    if m_open:
        thoughts.append(m_open.group(1).strip())
        cleaned = cleaned[:m_open.start()]
    return cleaned.strip(), "\n".join(t for t in thoughts if t)


def _request(url, api_key, data=None, timeout=15):
    headers = {"Content-Type": "application/json"}
    if api_key and str(api_key).strip():
        headers["Authorization"] = f"Bearer {str(api_key).strip()}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req_timeout = max(1.0, float(timeout or 15))
    return urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=req_timeout)


def get_models(base_url, api_key, timeout=15):
    url = _url(base_url, "/models")
    try:
        with _request(url, api_key, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [
            m["id"] for m in data.get("data", [])
            if isinstance(m, dict) and m.get("id") and "embed" not in m["id"].lower()
        ]
    except Exception as e:
        logger.error("LM Studio get_models failed (%s): %s", url, e)
        raise


def choose_model(base_url, api_key, wanted):
    if wanted and wanted.strip().lower() != AUTO:
        return wanted.strip()
    models = get_models(base_url, api_key)
    if not models:
        raise RuntimeError("No model is loaded in LM Studio. Load one and start the local server.")
    return models[0]


def start(messages, base_url, api_key, model, limit, timeout):
    """Start streaming in a background thread; returns a state dict that the UI polls."""
    configure_error_logging()
    timeout_sec = max(5.0, float(timeout or 300))
    state = {"content": "", "reasoning": "", "tokens": 0, "done": False, "error": None,
             "finish": None, "stop": False, "t_start": time.time(), "t_first": None, "t_end": None,
             "_raw_content": "", "_resp": None}

    def close_active_resp():
        resp = state.get("_resp")
        if resp is not None:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass

    def on_timeout():
        if not state["done"] and not state["stop"] and not state["error"]:
            msg = f"LM Studio request timed out after {timeout_sec:.0f}s."
            logger.error("LM Studio timeout (model=%s, url=%s): %s", model, _url(base_url, "/chat/completions"), msg)
            state["error"] = msg
            close_active_resp()

    watchdog = threading.Timer(timeout_sec, on_timeout)
    watchdog.daemon = True
    watchdog.start()

    def work():
        url = _url(base_url, "/chat/completions")
        try:
            payload = build_chat_payload(model, messages, limit, temperature=0.1, stream=True)
            with _request(url, api_key, payload, timeout=min(timeout_sec, 60.0)) as r:
                state["_resp"] = r
                for raw in r:
                    if state["stop"]:
                        close_active_resp()
                        break
                    if time.time() - state["t_start"] > timeout_sec:
                        raise TimeoutError(f"LM Studio request timed out after {timeout_sec:.0f}s.")
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        break
                    parsed = _parse_sse_chunk(chunk)
                    if parsed["error"]:
                        raise RuntimeError(f"LM Studio stream error: {parsed['error']}")
                    text, think = parsed["text"], parsed["reasoning"]
                    if text or think:
                        if state["t_first"] is None:
                            state["t_first"] = time.time()
                        state["tokens"] += 1
                        state["_raw_content"] += text
                        vis_text, inline_think = strip_think_tags(state["_raw_content"])
                        state["content"] = vis_text
                        if think:
                            state["reasoning"] += think
                        elif inline_think and not state["reasoning"]:
                            state["reasoning"] = inline_think
                    if parsed["finish"]:
                        state["finish"] = parsed["finish"]
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")[:500]
            except Exception:  # noqa: BLE001
                detail = ""
            err_msg = f"HTTP {e.code}: {detail}"
            logger.error("LM Studio HTTP error (%s, model=%s): %s", url, model, err_msg)
            if not state["error"]:
                state["error"] = err_msg
        except (TimeoutError, socket.timeout) as e:
            err_msg = f"LM Studio request timed out after {timeout_sec:.0f}s ({e})."
            logger.error("LM Studio socket timeout (%s, model=%s): %s", url, model, err_msg)
            if not state["error"]:
                state["error"] = err_msg
        except urllib.error.URLError as e:
            err_msg = f"LM Studio connection error ({url}): {e.reason}"
            logger.error("LM Studio URL error: %s", err_msg)
            if not state["error"]:
                state["error"] = err_msg
        except Exception as e:  # noqa: BLE001
            if state["stop"]:
                logger.info("LM Studio stream stopped by user.")
            else:
                logger.error("LM Studio unexpected error (%s, model=%s): %s", url, model, e)
                if not state["error"]:
                    state["error"] = str(e)
        finally:
            watchdog.cancel()
            state["_resp"] = None
            state["t_end"] = time.time()
            state["done"] = True

    threading.Thread(target=work, daemon=True).start()
    return state


def progress_estimate(state, prompt_tokens, perf, limit):
    now = time.time()
    el = now - state["t_start"]
    if state["t_first"] is None:
        pre = perf.get("prefill_tps")
        eta = prompt_tokens / pre if pre else 20.0
        return min(0.18 + 0.2 * el / max(eta, 1.0), 0.38), "Reading the facts"
    expected = min(perf.get("avg_out") or 600, limit)
    frac = 0.4 + 0.58 * min(state["tokens"] / max(expected, 1), 1.0)
    return min(frac, 0.98), ("Thinking" if not state["content"] else "Writing answer")


def learn(state, prompt_tokens, perf):
    if state["error"] or not state["t_end"] or not state["t_first"]:
        return
    pre, gen = state["t_first"] - state["t_start"], state["t_end"] - state["t_first"]
    if pre > 0.2:
        perf["prefill_tps"] = prompt_tokens / pre
    if gen > 0.5 and state["tokens"] > 5:
        perf["gen_tps"] = state["tokens"] / gen
    if state["tokens"]:
        perf["avg_out"] = int(0.5 * perf.get("avg_out", 600) + 0.5 * state["tokens"])
