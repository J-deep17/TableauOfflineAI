"""Data-model and facts engine for Tableau Offline AI (no Streamlit imports).

Responsibilities
1. Decide which uploaded files are real tables (skip data dictionaries / readmes).
2. Detect relationships and keep only a loop-free tree (like a Tableau logical model).
3. Merge the tree into one fact table and compute EXACT numbers with pandas,
   so the local LLM copies verified numbers instead of guessing.
4. Check numbers in the model's answer against those facts.
"""
import math
import re
from collections import deque

import pandas as pd

SKIP_FILE_WORDS = ("dictionary", "readme", "data_dict", "metadata", "notes")
# Columns that are different spellings of the same thing.
ALIAS_GROUPS = [
    {"postalcode", "zip", "zipcode", "postcode"},
    {"customerid", "custid", "clientid"},
    {"productid", "prodid", "itemid", "sku"},
    {"employeeid", "empid", "workerid"},
    {"orderid", "ordernum", "ordernumber", "invoicenumber", "invoiceid"},
    {"state", "province", "stateprovince"},
    {"country", "countryregion", "nation"},
    {"categoryid", "catid"},
    {"vendorid", "supplierid"},
    {"storeid", "shopid"},
]
STOP_KEYS = {"", "id", "name", "date", "status", "type", "notes", "description"}
ID_WORDS = ("id", "zip", "postal", "code", "rowid", "lat", "lng", "latitude", "longitude")


def norm(x):
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


def is_doc_file(name):
    n = name.lower()
    return any(w in n for w in SKIP_FILE_WORDS)


def default_selected(names):
    return [n for n in names if not is_doc_file(n)]


import relationship_engine


# --------------------------------------------------------------------------
# Key normalisation (so "06103" == 6103 and "ABC " == "abc")
# --------------------------------------------------------------------------
def norm_series(s):
    return relationship_engine.norm_series(s)


def is_unique(s):
    try:
        clean = s.dropna()
        if len(clean) == 0:
            return False
        return bool(clean.nunique() == len(clean) and (s.isna().mean() < 0.05))
    except Exception:
        return False


def same_family(a, b):
    na, nb = norm(a), norm(b)
    if na == nb:
        return True
    return any(na in g and nb in g for g in ALIAS_GROUPS)


# --------------------------------------------------------------------------
# Relationship detection using robust relationship_engine
# --------------------------------------------------------------------------


def detect_pairs(tables):
    """Return candidate relationships detected and validated by relationship_engine."""
    if not tables or len(tables) < 2:
        return []
    res = relationship_engine.detect_all_relationships(tables)
    return res.get("pairs", [])


def spanning_tree(tables, pairs=None):
    """Loop-free tree of the best relationships (same rules as relationship_engine)."""
    if not tables or len(tables) < 2:
        return []
    if pairs is None:
        return relationship_engine.detect_all_relationships(tables).get("tree", [])
    parent = {n: n for n in tables}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    tree = []
    for p in sorted(pairs, key=lambda p: (p.get("_tier", 0), -p.get("_score", 0))):
        if p.get("Confidence", 0.0) < 0.50 or p["Table A"] not in parent or p["Table B"] not in parent:
            continue
        a, b = find(p["Table A"]), find(p["Table B"])
        if a != b:
            parent[a] = b
            tree.append(p)
    return tree


def get_model_analysis(tables):
    """Full data model analysis: tree, candidate pairs, profiles, union candidates, and disconnected explanations."""
    if not tables:
        return {"pairs": [], "tree": [], "profiles": {}, "union_candidates": {}, "disconnected": {}, "connected_tables": set()}
    return relationship_engine.detect_all_relationships(tables)


def guide_text(tree, disconnected=None, junction_tables=None, detailed=False,
               alternative_links=None, self_joins=None):
    """Generate clear, step-by-step instructions for Tableau Data Source canvas."""
    return relationship_engine.generate_tableau_guide(
        tree, disconnected or {}, junction_tables, detailed=detailed,
        alternative_links=alternative_links, self_joins=self_joins
    )


# --------------------------------------------------------------------------
# Merged model + exact facts
# --------------------------------------------------------------------------
def pick_fact(tables, tree):
    """Fact table = MANY side of the most relationships; ties go to the table that has measures, then size."""
    if not tables:
        return ""
    many = {n: 0 for n in tables}
    for p in tree:
        m = p.get("MANY side")
        if m in many:
            many[m] += 1
    return max(tables, key=lambda n: (many[n], len(_measures(tables[n])) > 0, len(tables[n])))


def layout(tables, tree):
    """Tree layout so connector lines never cross cards. Disconnected tables placed cleanly below.
    Returns {table: (depth, row)}; depth = column, row may be fractional."""
    if not tables:
        return {}
    adj = {n: [] for n in tables}
    for e in tree:
        adj[e["Table A"]].append(e["Table B"])
        adj[e["Table B"]].append(e["Table A"])

    root = pick_fact(tables, tree)
    seen, pos, counter = set(), {}, [0]

    def place(n, depth):
        seen.add(n)
        children = [k for k in adj[n] if k not in seen]
        rows = [place(k, depth + 1) for k in children]
        row = sum(rows) / len(rows) if rows else float(counter[0])
        if not rows:
            counter[0] += 1
        pos[n] = (depth, row)
        return row

    # 1. Place connected components starting with root
    if root in tables:
        place(root, 0)

    # 2. Place any other connected sub-graphs
    for n in tables:
        if n not in seen and adj[n]:
            place(n, 0)

    # 3. Place disconnected tables neatly in column 0 with dedicated row index
    for n in tables:
        if n not in seen:
            seen.add(n)
            row = float(counter[0])
            counter[0] += 1
            pos[n] = (0, row)

    return pos


def _join_key(df, cols):
    """Normalised join key (case/space/'007'==7==7.0 safe); NaN if any part is missing."""
    parts = [norm_series(df[c]) for c in cols]
    key = parts[0]
    for p in parts[1:]:
        key = key + "\x1f" + p
    return key


def build_merged(tables, tree):
    """Left-join tables onto the fact table along the tree (ONE side only, supporting composite keys)."""
    if not tables:
        return None, []
    fact = pick_fact(tables, tree)
    merged = tables[fact].copy()
    visited = {fact}
    queue = deque([fact])

    while queue:
        cur = queue.popleft()
        for p in tree:
            if p["Table A"] == cur:
                other = p["Table B"]
                my_cols = p.get("Fields A", [p["Field A"]])
                other_cols = p.get("Fields B", [p["Field B"]])
            elif p["Table B"] == cur:
                other = p["Table A"]
                my_cols = p.get("Fields B", [p["Field B"]])
                other_cols = p.get("Fields A", [p["Field A"]])
            else:
                continue

            if other in visited or other not in tables:
                continue
            visited.add(other)
            queue.append(other)
            od = tables[other]

            if not all(c in od.columns for c in other_cols) or not all(c in merged.columns for c in my_cols):
                continue
            # only merge a ONE side (unique non-null key) so the row count never changes
            od_valid = od.dropna(subset=other_cols)
            if od_valid.duplicated(subset=other_cols).sum() > 0:
                continue

            right = od_valid.copy()
            right["__key"] = _join_key(right, other_cols)
            right = right.dropna(subset=["__key"])
            merged["__key"] = _join_key(merged, my_cols)
            keep = [c for c in right.columns if c != "__key" and c not in other_cols and c not in merged.columns]
            right = right[["__key"] + keep].drop_duplicates("__key")
            merged = merged.merge(right, on="__key", how="left").drop(columns="__key")

    return merged, [fact] + [t for t in visited if t != fact]


_NON_MEASURE_WORDS = {"zip", "postal", "lat", "lng", "latitude", "longitude", "year", "month", "quarter", "day"}


def _is_date_series(s):
    try:
        return relationship_engine._dtype_kind(s, s.dropna(), str(s.name)) == "date"
    except Exception:
        return False


def _measures(fact_df):
    out = []
    for c in fact_df.columns:
        if not pd.api.types.is_numeric_dtype(fact_df[c]):
            continue
        if relationship_engine.is_key_name(c) or (relationship_engine.tokenize(c) & _NON_MEASURE_WORDS):
            continue
        out.append(c)
    return out


def _tokens(text):
    toks = set()
    for t in re.findall(r"[a-z0-9]+", str(text).lower()):
        if len(t) > 2:
            toks.add(t)
            if t.endswith("ies"):
                toks.add(t[:-3] + "y")
            elif t.endswith("s"):
                toks.add(t[:-1])
    return toks


def _fmt(df):
    return df.to_csv(index=False, float_format="%.2f").strip()


def _primary(measures):
    for key in ("sales", "revenue", "amount"):
        for m in measures:
            if key in m.lower():
                return m
    return measures[0] if measures else None


def _group_table(df, dims, measures, primary, profit):
    agg = {m: "sum" for m in measures}
    g = df.groupby(dims, dropna=False).agg(agg)
    g.insert(0, "Rows", df.groupby(dims, dropna=False).size())
    if primary:
        tot = g[primary].sum()
        g[f"{primary} % of total"] = (g[primary] / tot * 100) if tot else float("nan")
    if profit and primary and profit in g.columns:
        g["Margin %"] = g[profit] / g[primary].replace(0, float("nan")) * 100
    g = g.reset_index().sort_values(primary or "Rows", ascending=False)
    return g


def _compact_sample_rows(df, max_rows=3, max_cols=8):
    """Return lightweight sample rows (never full tables) with truncated strings."""
    if df is None or len(df) == 0:
        return "  (0 data rows - schema metadata only)"
    cols = list(df.columns)[:max_cols]
    lines = []
    for _, row in df[cols].head(max_rows).iterrows():
        cells = []
        for c in cols:
            v = row[c]
            s = "null" if pd.isna(v) else str(v).replace("\n", " ").strip()
            if len(s) > 24:
                s = s[:21] + "..."
            cells.append(f"{c}={s}")
        extra = f" (+{len(df.columns) - max_cols} cols)" if len(df.columns) > max_cols else ""
        lines.append("  Sample: " + "; ".join(cells) + extra)
    return "\n".join(lines)


def _build_workbook_facts(workbook_infos):
    """Summarize parsed .twb/.twbx joins, logical relationships, and calculated fields."""
    if not workbook_infos:
        return ""
    lines = []
    seen = set()
    for wb in workbook_infos:
        wb_name = wb.get("workbook_name", "Workbook")
        if wb_name in seen:
            continue
        seen.add(wb_name)
        lines.append(f"Workbook: {wb_name}")
        for ds in wb.get("datasources", []):
            for r in ds.get("logical_relationships", [])[:10]:
                on_txt = ", ".join(f"[{a}]=[{b}]" for a, b in r.get("on", [])) or "(expr)"
                lines.append(f"  Logical Relationship (Noodle): {r['left_table']} <-> {r['right_table']} on {on_txt}")
            for j in ds.get("joins", [])[:10]:
                on_txt = ", ".join(f"[{a}]=[{b}]" for a, b in j.get("on", [])) or "(clause)"
                lines.append(f"  Physical {j['join_type']} Join: {j['left_table']} <-> {j['right_table']} on {on_txt}")
            for cf in ds.get("calculated_fields", [])[:15]:
                f_one = cf.get("formula", "").replace("\n", " ")
                lines.append(f"  Existing Calc [{cf['name']}]: {f_one[:120]}")
    if not lines:
        return ""
    return "TABLEAU WORKBOOK METADATA (.twb/.twbx):\n" + "\n".join(lines)


def _build_lod_facts(work, fact_df, date_cols, measures, primary, q, qtok):
    """Compute Pandas-verified multi-level LOD metrics (FIXED / INCLUDE / EXCLUDE)."""
    lod_words = {
        "lod", "fixed", "include", "exclude", "cohort", "first", "latest",
        "repeat", "exceed", "average", "avg", "mean", "share", "proportion",
    }
    has_per = bool(re.search(r"\bper\s+[a-z0-9_]+|\beach\s+[a-z0-9_]+", q))
    if not (qtok & lod_words or has_per) or not primary or len(work) == 0:
        return ""

    lines = []
    # Find candidate entity/ID dimensions (e.g. Customer ID, Customer Name, Order ID)
    entity_cols = []
    for c in work.columns:
        if c in measures or c in date_cols:
            continue
        nun = work[c].nunique(dropna=True)
        if 2 <= nun < len(work) and (
            relationship_engine.is_key_name(c) or (_tokens(c) & qtok)
        ):
            # Prioritize columns mentioned in the question
            score = (2 if (_tokens(c) & qtok) else 0) + (1 if relationship_engine.is_key_name(c) else 0)
            entity_cols.append((score, nun, c))
    entity_cols.sort(key=lambda x: (-x[0], x[1]))

    for _sc, nun, ecol in entity_cols[:2]:
        grp = work.groupby(ecol, dropna=True)[primary].sum().sort_values(ascending=False)
        if len(grp) < 2:
            continue
        lines.append(
            f"{{ FIXED [{ecol}] : SUM([{primary}]) }} ({len(grp)} groups): "
            f"AVG of group totals = {grp.mean():.2f}; MEDIAN = {grp.median():.2f}; "
            f"MAX = {grp.max():.2f} ({grp.index[0]}); MIN = {grp.min():.2f} ({grp.index[-1]})"
        )
        top_str = ", ".join(f"{idx}={val:.2f}" for idx, val in grp.head(5).items())
        lines.append(f"  Top 5 [{ecol}] by SUM([{primary}]): {top_str}")

        # Cohort / First-Order Date LOD if date column and cohort/first/new/repeat words present
        if date_cols and (qtok & {"cohort", "first", "new", "repeat", "retention", "latest", "last"}):
            dcol = next((c for c in date_cols if _tokens(c) & qtok), date_cols[0])
            dt = pd.to_datetime(work[dcol], errors="coerce")
            if dt.notna().any():
                first_dt = dt.groupby(work[ecol]).min().dropna()
                if len(first_dt) >= 2:
                    yr_counts = first_dt.dt.year.value_counts().sort_index()
                    yr_str = ", ".join(f"{y}: {cnt}" for y, cnt in yr_counts.items())
                    lines.append(
                        f"  {{ FIXED [{ecol}] : MIN([{dcol}]) }} first-activity year counts: {yr_str}"
                    )

    if not lines:
        return ""
    return "LOD MULTI-LEVEL FACTS (exact Pandas FIXED equivalents):\n" + "\n".join(lines)


def _build_table_calc_facts(work, relevant, measures, primary, q, qtok):
    """Compute Pandas-verified Table Calculations: Rank, % of Total, Running Sum, % Diff, Moving Avg."""
    tc_words = {
        "running", "cumulative", "ytd", "rank", "dense", "top", "bottom",
        "percent", "pct", "yoy", "mom", "growth", "difference", "diff",
        "lookup", "moving", "window", "rolling", "index", "share",
    }
    if not (qtok & tc_words or "%" in q) or not relevant or not primary or len(work) == 0:
        return ""

    dim = relevant[0]
    g = work.groupby(dim, dropna=False)[primary].sum().reset_index()
    is_time_dim = any(dim.endswith(sfx) for sfx in (" Year", " Quarter", " Month"))
    if is_time_dim:
        g = g.sort_values(dim, ascending=True).reset_index(drop=True)
    else:
        g = g.sort_values(primary, ascending=False).reset_index(drop=True)

    tot = g[primary].sum()
    g["Rank"] = g[primary].rank(method="min", ascending=False).astype(int)
    g["Dense_Rank"] = g[primary].rank(method="dense", ascending=False).astype(int)
    g["Pct_of_Total"] = (g[primary] / tot * 100.0) if tot else float("nan")
    g["Running_Sum"] = g[primary].cumsum()
    if is_time_dim and len(g) >= 2:
        prev = g[primary].shift(1)
        g["Pct_Diff_Prev"] = (g[primary] - prev) / prev.abs().replace(0, float("nan")) * 100.0
        g["Moving_Avg_3"] = g[primary].rolling(3, min_periods=1).mean()

    if len(g) > 20:
        body = pd.concat([g.head(12), g.tail(5)])
        note = f" (showing first 12 and last 5 of {len(g)} rows)"
    else:
        body = g
        note = f" (all {len(g)} rows)"
    order_desc = "chronological order" if is_time_dim else f"SUM({primary}) desc"
    return f"TABLE CALCULATION FACTS by [{dim}] ({order_desc}{note}):\n" + _fmt(body)


def _build_filter_ooo_facts(work, relevant, dims, measures, primary, profit, q, qtok):
    """Detect explicit filter values in the question and compute exact filtered Pandas results + Order of Operations."""
    if not primary or len(work) == 0:
        return ""
    # Check if the question names a specific value from a low/medium cardinality dimension
    matched_filters = []
    for c, nun in dims:
        if nun > 80:
            continue
        vals = [v for v in work[c].dropna().unique() if len(str(v).strip()) >= 3]
        for v in vals:
            vs = str(v).strip()
            if re.search(rf"\b{re.escape(vs.lower())}\b", q):
                matched_filters.append((c, v))
                break

    if not matched_filters and not (qtok & {"context", "order", "operations", "top", "bottom"}):
        return ""

    lines = []
    if matched_filters:
        f_df = work
        f_desc = []
        for col, val in matched_filters[:2]:
            f_df = f_df[f_df[col] == val]
            f_desc.append(f"[{col}] = '{val}'")
        if len(f_df) > 0:
            f_sum = pd.to_numeric(f_df[primary], errors="coerce").sum()
            lines.append(
                f"FILTERED CONTEXT ({' AND '.join(f_desc)}): {len(f_df):,} rows; "
                f"SUM([{primary}]) = {f_sum:.2f} (vs unfiltered {pd.to_numeric(work[primary], errors='coerce').sum():.2f})"
            )
            # Show Top 10 on the primary target dimension inside the filtered subset
            target_dim = next((c for c in relevant if c not in [m[0] for m in matched_filters]), None)
            if target_dim:
                fg = _group_table(f_df, [target_dim], measures, primary, profit).head(10)
                lines.append(f"Top 10 [{target_dim}] INSIDE filtered context ({' AND '.join(f_desc)}):\n" + _fmt(fg))

    if qtok & {"context", "order", "operations", "top", "bottom", "fixed"}:
        lines.append(
            "TABLEAU ORDER OF OPERATIONS: Extract Filters -> Data Source Filters -> "
            "Context Filters -> FIXED LOD / Top N / Conditional Filters / Sets -> "
            "Dimension Filters -> INCLUDE / EXCLUDE LOD -> Measure Filters -> "
            "Table Calculations -> Table Calc Filters (Hide)."
        )
    return "\n".join(lines)


def build_facts(tables, tree, question, max_chars=9000, workbook_infos=None):
    """Exact, compact facts for the prompt. Never dumps full tables. Returns (facts_text, notes)."""
    notes = []
    # Tableau-style UNION: same-schema tables (Orders + Orders Add-On) are appended, not related.
    union_map = relationship_engine.detect_union_candidates(tables)
    if union_map:
        tables = relationship_engine.apply_unions(tables, union_map)
        tree = [e for e in tree if e["Table A"] in tables and e["Table B"] in tables]
        notes.append("Unioned: " + "; ".join(f"{m} appended to {t}" for m, t in union_map.items()))
    merged, order = build_merged(tables, tree)
    if merged is None:
        return "No data.", []
    q = question.lower()
    qtok = _tokens(q)
    fact_name = order[0]
    fact_df = tables[fact_name]
    measures = _measures(fact_df)
    primary = _primary(measures)
    profit = next((m for m in measures if "profit" in m.lower()), None)

    guaranteed_sections = []
    agg_sections = []

    # 0. Model summary + Schema + lightweight sample rows (NEVER truncated by max_chars)
    rel_summary = []
    for e in tree:
        if e.get("is_composite"):
            on_txt = " & ".join(f"[{a}]=[{b}]" for a, b in zip(e.get("Fields A", []), e.get("Fields B", [])))
        else:
            on_txt = f"[{e.get('Field A')}]=[{e.get('Field B')}]"
        rel_summary.append(f"{e['Table A']} <-> {e['Table B']} ({e.get('Directional Cardinality', e.get('Cardinality'))}, {on_txt})")

    guaranteed_sections.append(
        "MODEL: fact table = %s (%d rows). Related: %s.%s%s"
        % (fact_name, len(fact_df), ", ".join(order[1:]) or "none",
           (" Joins: " + "; ".join(rel_summary) + ".") if rel_summary else "",
           (" Unioned into a table: " + ", ".join(f"{m} -> {t}" for m, t in union_map.items()) + ".") if union_map else "")
    )

    schema_lines = []
    for tname, tdf in tables.items():
        cols = ", ".join(f"[{c}] ({_ttype(tdf[c])})" for c in tdf.columns)
        schema_lines.append(f"{tname} ({len(tdf):,} rows, {len(tdf.columns)} cols): {cols}")
        schema_lines.append(_compact_sample_rows(tdf, max_rows=3, max_cols=8))
    guaranteed_sections.append("TABLES, FIELDS & SAMPLE ROWS (exact column names; max 3 sample rows):\n" + "\n".join(schema_lines))

    wb_sec = _build_workbook_facts(workbook_infos)
    if wb_sec:
        guaranteed_sections.append(wb_sec)

    # If schema-only (.twb without data rows), return schema + workbook metadata cleanly
    if len(merged) == 0:
        notes.append("Schema-only workbook metadata loaded (0 data rows).")
        return "\n\n".join(guaranteed_sections), notes

    # 1. grand totals (exact)
    tot_lines = [f"Rows: {len(merged):,}"]
    for m in measures:
        s = pd.to_numeric(merged[m], errors="coerce")
        tot_lines.append(f"SUM({m}) = {s.sum():.2f}; AVG({m}) = {s.mean():.4f}; MIN = {s.min():.2f}; MAX = {s.max():.2f}")
    if primary and profit:
        sp = pd.to_numeric(merged[primary], errors="coerce").sum()
        pp = pd.to_numeric(merged[profit], errors="coerce").sum()
        if sp:
            tot_lines.append(f"{profit}/{primary} margin = {pp / sp * 100:.2f}%")
    for c in fact_df.columns:
        if (relationship_engine.is_key_name(c) or relationship_engine.tokenize(c) & {"name", "city", "state", "country", "region", "division", "mode"}) \
                and not pd.api.types.is_float_dtype(fact_df[c]):
            tot_lines.append(f"COUNTD({c}) = {fact_df[c].nunique(dropna=True)}")
    agg_sections.append("GRAND TOTALS (exact):\n" + "\n".join(tot_lines[:40]))

    # 2. dimension candidates in merged model
    date_cols = [c for c in merged.columns if _is_date_series(merged[c])]
    time_words = {"year", "month", "quarter", "trend", "time", "date", "monthly", "yearly", "daily", "week"}
    wants_time = bool(qtok & time_words) or any(w in q for w in ("over time", "per year", "per month"))
    work = merged
    derived = []
    if date_cols and wants_time:
        pick = next((c for c in date_cols if _tokens(c) & qtok), date_cols[0])
        dt = pd.to_datetime(work[pick], errors="coerce", dayfirst=False)
        if dt.notna().mean() < 0.5:
            dt = pd.to_datetime(work[pick], errors="coerce", dayfirst=True)
        work = work.copy()
        work[f"{pick} Year"] = dt.dt.year
        work[f"{pick} Quarter"] = dt.dt.year.astype("Int64").astype(str) + "-Q" + dt.dt.quarter.astype("Int64").astype(str)
        work[f"{pick} Month"] = dt.dt.to_period("M").astype(str)
        derived = [f"{pick} Year", f"{pick} Quarter", f"{pick} Month"]

    dims = []
    for c in work.columns:
        if c in measures or c in date_cols:
            continue
        if norm(c) == "rowid" or relationship_engine.tokenize(c) & {"latitude", "longitude", "lat", "lng"}:
            continue
        # numbers that came from lookup tables (Goal, Target, Quota ...) are measures, not dimensions
        if c not in fact_df.columns and pd.api.types.is_numeric_dtype(work[c]) and not relationship_engine.is_key_name(c):
            continue
        nun = work[c].nunique(dropna=True)
        if 1 < nun <= 400 or c in derived:
            dims.append((c, nun))

    # relevance by question words
    relevant = []
    for c, nun in dims:
        ctoks = _tokens(c)
        if c in derived:
            kind = c.split()[-1].lower()
            if kind in qtok or (kind + "s") in qtok or ("monthly" in qtok and kind == "month") or ("yearly" in qtok and kind == "year") or "trend" in qtok:
                relevant.append(c)
            continue
        if ctoks & qtok:
            relevant.append(c)
    if not relevant:
        small = [c for c, nun in dims if nun <= 12 and c not in derived]
        relevant = small[:3]
        if relevant:
            notes.append("No dimension named in question; showing small dimensions: " + ", ".join(relevant))

    relevant = relevant[:4]
    # single-dimension aggregated tables (compact cap to keep local tokens minimal)
    for c in relevant:
        g = _group_table(work, [c], measures, primary, profit)
        n = len(g)
        if n > 25:
            body = pd.concat([g.head(20), g.tail(5)])
            label = f"BY {c} (exact; top 20 and bottom 5 of {n} groups, sorted by {primary or 'Rows'} desc)"
        else:
            body = g
            label = f"BY {c} (exact; all {n} groups, sorted by {primary or 'Rows'} desc)"
        agg_sections.append(label + ":\n" + _fmt(body))

    # two-dimension cross table when two or more are asked
    if len(relevant) >= 2:
        a, b = relevant[0], relevant[1]
        if work[a].nunique() * work[b].nunique() <= 60:
            g2 = _group_table(work, [a, b], measures, primary, profit)
            agg_sections.append(f"BY {a} x {b} (exact):\n" + _fmt(g2))

    # 2b. LOD multi-level facts, Table Calculations, and Filter Order of Operations
    lod_sec = _build_lod_facts(work, fact_df, date_cols, measures, primary, q, qtok)
    if lod_sec:
        agg_sections.append(lod_sec)

    tc_sec = _build_table_calc_facts(work, relevant, measures, primary, q, qtok)
    if tc_sec:
        agg_sections.append(tc_sec)

    ooo_sec = _build_filter_ooo_facts(work, relevant, dims, measures, primary, profit, q, qtok)
    if ooo_sec:
        agg_sections.append(ooo_sec)

    # 3. targets vs actual - joined through the detected relationship (incl. composite keys)
    for tname, tdf in tables.items():
        tcols = [c for c in tdf.columns if "target" in c.lower() or "goal" in c.lower() or "quota" in c.lower()]
        tcols = [c for c in tcols if pd.api.types.is_numeric_dtype(tdf[c])]
        if not tcols or not primary or tname == fact_name:
            continue
        edge = next((e for e in tree if tname in (e["Table A"], e["Table B"])), None)
        if edge is None:
            continue
        if edge["Table A"] == tname:
            t_cols, o_cols = edge.get("Fields A", [edge["Field A"]]), edge.get("Fields B", [edge["Field B"]])
        else:
            t_cols, o_cols = edge.get("Fields B", [edge["Field B"]]), edge.get("Fields A", [edge["Field A"]])
        if not all(c in merged.columns for c in o_cols) or not all(c in tdf.columns for c in t_cols):
            continue
        act = merged[o_cols + [primary]].copy()
        act["__k"] = _join_key(act, o_cols)
        act = act.groupby("__k")[primary].sum().rename(f"Actual {primary}")
        t = tdf[t_cols + tcols].copy()
        t["__k"] = _join_key(tdf, t_cols)
        cmp_ = t.merge(act, left_on="__k", right_index=True, how="left").drop(columns="__k")
        for tc in tcols:
            cmp_[f"{primary}/{tc} %"] = cmp_[f"Actual {primary}"] / cmp_[tc].replace(0, float("nan")) * 100
            cmp_[f"Gap ({primary}-{tc})"] = cmp_[f"Actual {primary}"] - cmp_[tc]
        agg_sections.append(f"ACTUAL vs TARGET from {tname} joined on {' & '.join(t_cols)} (exact):\n" + _fmt(cmp_))

    # Assemble guaranteed schema/model sections first so schema is NEVER dropped
    text = "\n\n".join(guaranteed_sections)
    for sec in agg_sections:
        if len(text) + len(sec) + 2 > max_chars:
            notes.append("Some aggregated tables were cut to fit the size limit; raise it in Settings if needed.")
            continue
        text += "\n\n" + sec
    return text.strip(), notes


def _ttype(s):
    col_name = str(s.name) if hasattr(s, "name") else ""
    if _is_date_series(s):
        return "Dimension (date)"
    if pd.api.types.is_numeric_dtype(s):
        if relationship_engine.is_key_name(col_name) or (relationship_engine.tokenize(col_name) & _NON_MEASURE_WORDS):
            return "Dimension (ID/numeric)"
        return "Measure (number)"
    return "Dimension (text)"


def build_schema_summary_rows(tables, analysis=None, table_meta=None):
    """Build structured rows for the UI schema summary view before clicking Solve."""
    if not tables:
        return []
    analysis = analysis or {}
    table_meta = table_meta or {}
    tree = analysis.get("tree", [])
    profiles = analysis.get("profiles", {})
    union_cand = analysis.get("union_candidates", {})
    junction_tables = analysis.get("junction_tables", {})
    fact_name = pick_fact(tables, tree) if len(tables) > 1 else next(iter(tables))

    rows = []
    for name, df in tables.items():
        prof = profiles.get(name) or relationship_engine.profile_table(name, df)
        meta = table_meta.get(name, {})
        is_schema_only = bool(meta.get("is_schema_only")) or (len(df) == 0 and len(df.columns) > 0)

        if name in union_cand:
            role = f"Union -> {union_cand[name]}"
        elif name in junction_tables:
            role = "Bridge"
        elif is_schema_only:
            role = "TWB Schema"
        elif name == fact_name and len(tables) > 1:
            role = "Fact"
        elif len(tables) > 1:
            role = "Dimension"
        else:
            role = "Single Table"

        pks = prof.get("primary_keys", [])
        fks = prof.get("foreign_keys", [])
        key_parts = []
        if pks:
            key_parts.append("PK: " + ", ".join(pks[:2]))
        if fks:
            key_parts.append("FK: " + ", ".join(fks[:2]))
        keys_str = " | ".join(key_parts) if key_parts else "—"

        joins_for_tbl = []
        for e in tree:
            if e["Table A"] == name:
                fa = " & ".join(e.get("Fields A", [e.get("Field A", "")]))
                fb = " & ".join(e.get("Fields B", [e.get("Field B", "")]))
                dcard = e.get("Directional Cardinality") or e.get("Cardinality", "")
                joins_for_tbl.append(f"→ {e['Table B']} ([{fa}]=[{fb}], {dcard})")
            elif e["Table B"] == name:
                fa = " & ".join(e.get("Fields A", [e.get("Field A", "")]))
                fb = " & ".join(e.get("Fields B", [e.get("Field B", "")]))
                dcard = e.get("Directional Cardinality") or e.get("Cardinality", "")
                if dcard == "1:M":
                    dcard = "M:1"
                elif dcard == "M:1":
                    dcard = "1:M"
                joins_for_tbl.append(f"→ {e['Table A']} ([{fb}]=[{fa}], {dcard})")

        # Include explicit .twb/.twbx joins/relationships if no data-based joins exist
        wb = meta.get("workbook_info")
        if not joins_for_tbl and wb:
            for ds in wb.get("datasources", []):
                for r in ds.get("logical_relationships", []):
                    if name in (r["left_table"], r["right_table"]):
                        other = r["right_table"] if r["left_table"] == name else r["left_table"]
                        on_txt = ", ".join(f"[{a}]=[{b}]" for a, b in r.get("on", []))
                        joins_for_tbl.append(f"→ {other} ({on_txt}, TWB Logical)")
                for j in ds.get("joins", []):
                    if name in (j["left_table"], j["right_table"]):
                        other = j["right_table"] if j["left_table"] == name else j["left_table"]
                        on_txt = ", ".join(f"[{a}]=[{b}]" for a, b in j.get("on", []))
                        joins_for_tbl.append(f"→ {other} ({on_txt}, TWB {j['join_type']} Join)")

        join_str = "; ".join(joins_for_tbl) if joins_for_tbl else ("No join needed" if len(tables) == 1 else "Disconnected")
        row_disp = f"{len(df):,}" if not is_schema_only else "0 (Schema)"
        rows.append({
            "table": name,
            "role": role,
            "rows": len(df),
            "rows_display": row_disp,
            "cols": len(df.columns),
            "keys": keys_str,
            "joins": join_str,
        })
    return rows


# --------------------------------------------------------------------------
# Answer checking
# --------------------------------------------------------------------------
_NUM_PLAIN = re.compile(r"-?\d+(?:\.\d+)?")
_NUM_THOUSANDS = re.compile(r"-?\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|-?\d+(?:\.\d+)?")


def _numbers(text, thousands=False):
    """thousands=True: treat 1,234.5 as one number (answers). False: commas separate CSV cells (facts)."""
    rx = _NUM_THOUSANDS if thousands else _NUM_PLAIN
    vals = []
    for m in rx.findall(text):
        try:
            vals.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return vals


def unverified_numbers(answer, facts_text, question):
    """Numbers in the answer that appear nowhere in facts or question (possible invention)."""
    known = _numbers(facts_text) + _numbers(question, True) + _numbers(question)
    bad = []
    for v in _numbers(answer, True):
        if abs(v) < 10 or (1990 <= v <= 2100 and float(v).is_integer()):
            continue
        ok = False
        for k in known:
            tol = max(0.0051, abs(k) * 0.0006)
            if abs(v - k) <= tol or abs(round(v) - k) <= 0.51 and abs(v) >= 1000:
                ok = True
                break
        if not ok:
            bad.append(v)
    return bad[:5]
