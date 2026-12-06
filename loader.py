"""Smart loader and cleaner for Tableau Offline AI.

Handles:
1. Multi-sheet Excel files (.xlsx, .xlsm, .xls): Reads every sheet as its own table.
2. Tableau Workbooks (.twb, .twbx): Extracts data source schemas, physical joins,
   logical relationships, calculated fields, parameters, and embedded CSV/Excel data.
3. Header detection: Finds real headers below title rows (e.g., 'SuperStore Report 1-1-2019')
   and skips banner, blank, and metadata rows.
4. Data cleaning: Drops empty rows/columns, removes summary/total rows at the bottom,
   cleans column names (no 'Unnamed: X', no duplicate names), and parses numeric currency/percent formats.
5. Detailed audit reporting: Records exactly what changed for each table.
"""
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from relationship_engine import is_key_name, tokenize

# Keywords that commonly appear in table header rows
HEADER_KEYWORDS = {
    "id", "name", "date", "time", "sales", "profit", "amount", "qty", "quantity",
    "discount", "cost", "price", "total", "category", "subcategory", "sub-category",
    "segment", "region", "state", "city", "country", "postal", "zip", "zipcode",
    "customer", "product", "order", "status", "type", "mode", "address", "code",
    "year", "month", "quarter", "day", "rate", "ratio", "margin", "target", "revenue",
    "value", "number", "num", "percent", "pct", "department", "dept", "manager",
    "person", "group", "unit", "units", "ship", "shipping", "return", "returned",
    "description", "desc", "key", "brand", "item", "row", "rowid", "vendor",
    "latitude", "longitude", "lat", "lng", "store", "quota", "budget", "actual"
}

# Words indicating a bottom summary row to remove
SUMMARY_ROW_WORDS = ("grand total", "total", "subtotal", "summary", "average", "overall")

# Currency and number formatting regex
_CURRENCY_RE = re.compile(r"^\s*[$€£¥₹]?\s*\(?-?\s*[$€£¥₹]?\s*\d{1,3}(?:,\d{3})*(?:\.\d+)?\s*\)?\s*$")


def _is_empty_cell(val: Any) -> bool:
    if val is None or pd.isna(val):
        return True
    s = str(val).strip()
    return s == "" or s.lower() in ("nan", "none", "null", "nat")


def _is_number_like(val: Any) -> bool:
    if isinstance(val, (int, float)) and not pd.isna(val):
        return True
    s = str(val).strip()
    if not s:
        return False
    # Clean currency/thousands/percent formatting
    if s.endswith("%"):
        s = s[:-1].strip()
    s = re.sub(r"[\$,€£¥₹\s]", "", s)
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        float(s)
        return True
    except ValueError:
        return False


def _to_clean_number(val: Any) -> Any:
    if isinstance(val, (int, float)):
        return val
    s = str(val).strip()
    if not s:
        return None
    is_pct = False
    if s.endswith("%"):
        is_pct = True
        s = s[:-1].strip()
    is_neg = False
    if s.startswith("(") and s.endswith(")"):
        is_neg = True
        s = s[1:-1]
    s = re.sub(r"[\$,€£¥₹\s]", "", s)
    try:
        n = float(s)
        if is_neg:
            n = -n
        return n / 100.0 if is_pct else n
    except ValueError:
        return val


def find_header_row(raw_df: pd.DataFrame) -> Tuple[int, List[str]]:
    """Scan the top rows of raw_df to determine the real header row index.

    Returns (best_row_index, list_of_reasons_or_notes).
    """
    if raw_df.empty:
        return 0, ["Empty table"]

    max_scan = min(30, len(raw_df))
    num_cols = raw_df.shape[1]
    if num_cols == 0:
        return 0, ["No columns"]

    scores = []
    notes_per_row = {}

    for r in range(max_scan):
        row_vals = [raw_df.iat[r, c] for c in range(num_cols)]
        non_empty = [v for v in row_vals if not _is_empty_cell(v)]
        count = len(non_empty)

        if count == 0:
            scores.append(-9999.0)
            notes_per_row[r] = "Completely empty row"
            continue

        fill_ratio = count / num_cols
        # Check string vs numeric/date
        str_cells = [str(v).strip() for v in non_empty if not isinstance(v, (int, float)) or isinstance(v, bool)]
        # Check how many are numbers
        num_cells = [v for v in non_empty if _is_number_like(v)]
        str_ratio = len(str_cells) / count
        num_ratio = len(num_cells) / count

        # Uniqueness of values (headers should be unique)
        lower_vals = [s.lower() for s in str_cells]
        unique_ratio = len(set(lower_vals)) / max(len(lower_vals), 1)

        # Keyword match
        matched_kw = 0
        for s in lower_vals:
            norm_word = re.sub(r"[^a-z0-9]", "", s)
            if any(kw == norm_word or norm_word.endswith(kw) or norm_word.startswith(kw) for kw in HEADER_KEYWORDS):
                matched_kw += 1

        # Average cell character length (headers are usually short; titles or disclaimers are long)
        avg_len = sum(len(s) for s in str_cells) / max(len(str_cells), 1)

        score = 0.0
        score += fill_ratio * 45.0
        score += str_ratio * 35.0
        score += unique_ratio * 25.0
        score += min(matched_kw, 10) * 8.0

        # Title/metadata row penalties:
        if count <= 1 and num_cols >= 3:
            # Single non-empty cell in wide row: classic title row (e.g. "SuperStore Report 1-1-2019")
            score -= 300.0
            notes_per_row[r] = f"Title row ('{str_cells[0][:50]}')"
        elif fill_ratio < 0.25 and num_cols >= 4:
            score -= 150.0
            notes_per_row[r] = "Sparse row (< 25% filled)"
        elif avg_len > 60:
            score -= 80.0
            notes_per_row[r] = "Long text banner / disclaimer"

        # Check raw float cells in header candidate
        float_count = sum(1 for v in non_empty if isinstance(v, float) and not pd.isna(v) and not v.is_integer())
        score -= float_count * 20.0

        # Contrast with subsequent rows:
        if r + 1 < len(raw_df):
            next_vals = [raw_df.iat[r + 1, c] for c in range(num_cols)]
            next_non_empty = [v for v in next_vals if not _is_empty_cell(v)]
            next_nums = [v for v in next_non_empty if _is_number_like(v)]
            # If this row is mostly strings, but next row has real numbers or dates, strong header signal
            if str_ratio >= 0.7 and len(next_nums) >= 1:
                score += 40.0
            if len(next_non_empty) >= count * 0.8:
                score += 15.0

        scores.append(score)
        if r not in notes_per_row:
            notes_per_row[r] = f"Candidate (fill={fill_ratio:.0%}, strings={str_ratio:.0%}, kw={matched_kw})"

    best_r = int(pd.Series(scores).idxmax()) if scores else 0
    return best_r, [notes_per_row.get(r, "") for r in range(best_r)]


NULL_TOKENS = {"-", "--", "n/a", "na", "null", "none", "nan", "#n/a", "?"}


def _looks_like_summary_row(data_df: pd.DataFrame, label_pos: int) -> bool:
    """True only if the last row really is a total/average row.

    A real record can start with 'Total' or 'Overall' ('Total Eclipse', 'Overall Winner'). A genuine
    summary row has only the label plus numbers, and those numbers equal the column sum / mean / count.
    """
    last = data_df.iloc[-1]
    above = data_df.iloc[:-1]
    others = [(i, v) for i, v in enumerate(last) if i != label_pos and not _is_empty_cell(v)]
    if not others:
        return True                         # just the label ('Grand Total') and nothing else
    matched = 0
    for i, v in others:
        if not _is_number_like(v):
            return False                    # text in another cell => a real record
        col_vals = pd.to_numeric(above.iloc[:, i].map(_to_clean_number), errors="coerce").dropna()
        if col_vals.empty:
            continue
        x = _to_clean_number(v)
        if x is None:
            continue
        targets = (float(col_vals.sum()), float(col_vals.mean()), float(len(col_vals)))
        if any(abs(x - t) <= 1e-6 + 1e-4 * abs(t) for t in targets):
            matched += 1
    return matched >= max(1, (len(others) + 1) // 2)


def clean_dataframe(
    raw_df: pd.DataFrame,
    table_label: str = "Table",
    sheet_name: Optional[str] = None,
    file_name: Optional[str] = None
) -> Tuple[pd.DataFrame, List[str]]:
    """Clean a raw DataFrame (loaded with header=None).

    Detects headers, removes title/metadata rows, strips whitespace, drops empty
    columns/rows, removes summary rows, and parses numeric columns.
    Returns (cleaned_df, cleaning_actions_log).
    """
    log: List[str] = []
    raw_rows, raw_cols = raw_df.shape

    if raw_df.empty or raw_rows == 0 or raw_cols == 0:
        return pd.DataFrame(), [f"Table '{table_label}' is completely empty."]

    # Step 1: Detect header row
    header_idx, skipped_notes = find_header_row(raw_df)

    if header_idx > 0:
        skipped_titles = []
        for r in range(header_idx):
            non_empty = [str(raw_df.iat[r, c]).strip() for c in range(raw_cols) if not _is_empty_cell(raw_df.iat[r, c])]
            if non_empty:
                skipped_titles.append(f"'{non_empty[0][:45]}'")
        titles_str = f" (including {', '.join(skipped_titles)})" if skipped_titles else ""
        log.append(f"Found real header at row {header_idx + 1}; skipped {header_idx} title/metadata row(s){titles_str}.")
    else:
        log.append("Header found at row 1 (standard layout).")

    # Step 2: Extract header names and data slice
    header_raw = [raw_df.iat[header_idx, c] for c in range(raw_cols)]
    data_df = raw_df.iloc[header_idx + 1:].copy()

    # Step 3: Column name normalization & unnamed handling
    new_cols = []
    col_counts: Dict[str, int] = {}
    dropped_empty_cols = []
    renamed_unnamed = []

    for c_idx, h_val in enumerate(header_raw):
        s_val = "" if _is_empty_cell(h_val) else str(h_val).strip()
        # Clean newlines and consecutive whitespace
        s_val = re.sub(r"\s+", " ", s_val)

        # Check if the column is entirely empty
        col_series = data_df.iloc[:, c_idx]
        is_all_empty = col_series.apply(_is_empty_cell).all()

        if is_all_empty and (not s_val or s_val.lower().startswith("unnamed:")):
            dropped_empty_cols.append(c_idx)
            continue

        if not s_val or s_val.lower().startswith("unnamed:"):
            # Has data, but no header name
            s_val = f"Column_{c_idx + 1}"
            renamed_unnamed.append(s_val)

        # De-duplicate column names
        base_name = s_val
        if base_name in col_counts:
            col_counts[base_name] += 1
            s_val = f"{base_name} ({col_counts[base_name]})"
            log.append(f"Renamed duplicate column '{base_name}' to '{s_val}'.")
        else:
            col_counts[base_name] = 1

        new_cols.append((c_idx, s_val))

    if dropped_empty_cols:
        log.append(f"Dropped {len(dropped_empty_cols)} completely empty column(s) without headers.")
    if renamed_unnamed:
        log.append(f"Assigned names to unnamed columns with data: {', '.join(renamed_unnamed[:5])}.")

    # Apply kept columns
    keep_indices = [c[0] for c in new_cols]
    final_cols = [c[1] for c in new_cols]
    data_df = data_df.iloc[:, keep_indices]
    data_df.columns = final_cols

    # Step 4: Drop completely empty rows
    before_rows = len(data_df)
    data_df = data_df.dropna(how="all")
    # Also drop rows where all values are empty strings
    data_df = data_df[~data_df.apply(lambda r: all(_is_empty_cell(v) for v in r), axis=1)]
    dropped_empty_rows = before_rows - len(data_df)
    if dropped_empty_rows > 0:
        log.append(f"Dropped {dropped_empty_rows} empty row(s).")

    # Step 5: Check and remove trailing summary / total row(s)
    # E.g. row at bottom starting with 'Total', 'Grand Total', 'Summary'
    removed_summary_rows = 0
    while len(data_df) > 0:
        last_row = data_df.iloc[-1]
        first_non_empty = None
        label_pos = 0
        for pos, v in enumerate(last_row):
            if not _is_empty_cell(v):
                first_non_empty = str(v).strip()
                label_pos = pos
                break
        if first_non_empty:
            low_fne = first_non_empty.lower()
            if any(low_fne == w or low_fne.startswith(w + " ") or low_fne.startswith(w + ":") for w in SUMMARY_ROW_WORDS):
                if _looks_like_summary_row(data_df, label_pos):
                    data_df = data_df.iloc[:-1]
                    removed_summary_rows += 1
                    log.append(f"Removed summary/total row from bottom: '{first_non_empty}'.")
                    continue
                log.append(f"Kept last row '{first_non_empty[:40]}': it starts like a total row but holds real "
                           f"data (its values are not column totals).")
        break

    # Step 6: Clean values in string columns and detect formatted numeric columns
    converted_numeric = []
    trimmed_cols = 0
    for col in data_df.columns:
        s = data_df[col]
        non_null = s.dropna()
        if len(non_null) == 0:
            continue

        # Check if values are strings that need trimming
        if non_null.apply(lambda x: isinstance(x, str)).any():
            data_df[col] = s.apply(lambda x: x.strip() if isinstance(x, str) else x)
            trimmed_cols += 1

        # Check for currency or numbers stored as strings (e.g., "$1,234.56" or "(450.00)")
        # word based (not substring): "Candidate" / "Amount Paid" must not count as ID columns
        is_id_field = is_key_name(col) or bool(tokenize(col) & {"zip", "postal", "phone", "mobile", "pin", "pincode"})
        if not is_id_field and not pd.api.types.is_numeric_dtype(data_df[col]):
            sample = [v for v in non_null if not _is_empty_cell(v)][:100]
            if sample:
                num_matches = sum(1 for v in sample if _is_number_like(v))
                if num_matches / len(sample) >= 0.80:
                    # The first 100 rows can mislead (years first, then '1976-77', 'c. 1964' ...).
                    # Check EVERY value; blank tokens (N/A, -) may become nulls, real text may not.
                    real_vals = [v for v in non_null
                                 if not _is_empty_cell(v) and str(v).strip().lower() not in NULL_TOKENS]
                    n_ok = sum(1 for v in real_vals if _is_number_like(v))
                    if real_vals and n_ok / len(real_vals) >= 0.99:
                        cleaned_num = s.apply(_to_clean_number)
                        data_df[col] = pd.to_numeric(cleaned_num, errors="coerce")
                        converted_numeric.append(col)
                        lost = len(real_vals) - n_ok
                        if lost:
                            log.append(f"Converted '{col}' to numbers; {lost} non-numeric value(s) became blank.")
                    else:
                        log.append(f"Kept '{col}' as text: only {n_ok / max(len(real_vals), 1):.0%} of its values are "
                                   f"numbers (the rest, e.g. ranges like '1976-77', would be erased by a conversion).")

    # Step 7: Auto-derive business metrics if missing
    # E.g. When a table has quantity and unit price, but lacks a Total Sales/Revenue column
    has_sales_col = any(
        re.search(r"\b(sales|revenue|total_amount|total_sales|total_bill|line_total|amount)\b", re.sub(r"[^a-z0-9]", " ", str(c).lower()))
        for c in data_df.columns
    )
    if not has_sales_col:
        qty_col = next((c for c in data_df.columns if pd.api.types.is_numeric_dtype(data_df[c]) and re.search(r"\b(qty|quantity|units|unit_count)\b", re.sub(r"[^a-z0-9]", " ", str(c).lower()))), None)
        price_col = next((c for c in data_df.columns if pd.api.types.is_numeric_dtype(data_df[c]) and re.search(r"\b(unit_price|unit price|price|selling_price)\b", re.sub(r"[^a-z0-9]", " ", str(c).lower()))), None)
        if qty_col and price_col and qty_col != price_col:
            data_df["Total Sales"] = (data_df[qty_col].fillna(0) * data_df[price_col].fillna(0)).round(2)
            log.append(f"Auto-calculated 'Total Sales' from '{qty_col}' * '{price_col}' for accurate financial analysis.")

    final_rows, final_cols_count = data_df.shape
    log.append(f"Result: {final_rows:,} rows and {final_cols_count} columns ready.")
    return data_df.reset_index(drop=True), log


# --------------------------------------------------------------------------
# Tableau Workbook (.twb / .twbx) XML Parser
# --------------------------------------------------------------------------
def _strip_brackets(name: str) -> str:
    s = (name or "").strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    return s.strip()


def _clean_tableau_table_name(raw: str) -> str:
    s = _strip_brackets(raw)
    if s.endswith("$"):
        s = s[:-1]
    # Remove trailing #csv / #txt / schema prefixes like [dbo].[Orders]
    if "].[" in raw:
        s = raw.split("].[")[-1].strip("[]$")
    s = re.sub(r"#(csv|txt|xlsx)$", "", s, flags=re.IGNORECASE)
    return s.strip()


def _extract_join_pairs(expr_elem: Optional[ET.Element]) -> List[Tuple[str, str]]:
    """Extract (left_field, right_field) pairs from a Tableau join/relationship <expression> tree."""
    if expr_elem is None:
        return []
    pairs: List[Tuple[str, str]] = []
    op = (expr_elem.attrib.get("op") or "").strip()
    children = [c for c in expr_elem if c.tag.endswith("expression")]
    if op == "=" and len(children) >= 2:
        lhs = (children[0].attrib.get("op") or "").strip()
        rhs = (children[1].attrib.get("op") or "").strip()
        if lhs and rhs:
            pairs.append((lhs, rhs))
    else:
        for ch in children:
            pairs.extend(_extract_join_pairs(ch))
    return pairs


def _collect_relation_tables(rel_elem: Optional[ET.Element]) -> List[str]:
    if rel_elem is None:
        return []
    rtype = (rel_elem.attrib.get("type") or "").lower()
    if rtype == "table":
        t = rel_elem.attrib.get("name") or rel_elem.attrib.get("table") or ""
        cleaned = _clean_tableau_table_name(t)
        return [cleaned] if cleaned else []
    names: List[str] = []
    for ch in rel_elem:
        if ch.tag.endswith("relation"):
            names.extend(_collect_relation_tables(ch))
    return names


def _walk_physical_joins(rel_elem: Optional[ET.Element], joins: List[Dict[str, Any]], unions: List[Dict[str, Any]]) -> None:
    if rel_elem is None:
        return
    rtype = (rel_elem.attrib.get("type") or "").lower()
    child_rels = [ch for ch in rel_elem if ch.tag.endswith("relation")]

    if rtype == "join" and len(child_rels) >= 2:
        join_type = (rel_elem.attrib.get("join") or "inner").upper()
        left_tables = _collect_relation_tables(child_rels[0])
        right_tables = _collect_relation_tables(child_rels[1])
        clause = next((ch for ch in rel_elem if ch.tag.endswith("clause")), None)
        on_pairs: List[Tuple[str, str]] = []
        if clause is not None:
            for expr in clause:
                if expr.tag.endswith("expression"):
                    on_pairs.extend(_extract_join_pairs(expr))
        joins.append({
            "model": "Physical Join",
            "join_type": join_type,
            "left_table": left_tables[-1] if left_tables else "Left",
            "right_table": right_tables[0] if right_tables else "Right",
            "on": [( _strip_brackets(l.split(".")[-1]), _strip_brackets(r.split(".")[-1]) ) for l, r in on_pairs],
        })
    elif rtype == "union":
        u_tables = _collect_relation_tables(rel_elem)
        if u_tables:
            unions.append({
                "name": rel_elem.attrib.get("name") or "Union",
                "tables": u_tables,
            })

    for ch in child_rels:
        _walk_physical_joins(ch, joins, unions)


def parse_tableau_workbook(path: str) -> Dict[str, Any]:
    """Parse a .twb or .twbx Tableau workbook for schemas, joins, relationships, and calculated fields."""
    ext = os.path.splitext(path)[1].lower()
    wb_name = os.path.basename(path)
    xml_bytes: Optional[bytes] = None
    embedded_data_files: List[str] = []

    if ext == ".twbx":
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            twb_candidates = [n for n in names if n.lower().endswith(".twb")]
            if not twb_candidates:
                raise ValueError(f"No .twb workbook XML found inside archive '{wb_name}'.")
            # Prefer root-level .twb if multiple exist
            twb_candidates.sort(key=lambda n: (n.count("/"), len(n)))
            xml_bytes = zf.read(twb_candidates[0])
            embedded_data_files = [
                n for n in names
                if os.path.splitext(n)[1].lower() in (".csv", ".xlsx", ".xlsm", ".xls")
            ]
    elif ext == ".twb":
        with open(path, "rb") as f:
            xml_bytes = f.read()
    else:
        raise ValueError(f"Unsupported Tableau workbook extension '{ext}'.")

    root = ET.fromstring(xml_bytes)

    datasources: List[Dict[str, Any]] = []
    parameters: List[Dict[str, Any]] = []

    for ds in root.findall("./datasources/datasource"):
        ds_name = ds.attrib.get("name", "")
        ds_caption = ds.attrib.get("caption") or ds_name or "Data Source"

        if ds_name.lower() == "parameters":
            for col in ds.findall("./column"):
                p_name = col.attrib.get("caption") or _strip_brackets(col.attrib.get("name", ""))
                if not p_name:
                    continue
                parameters.append({
                    "name": p_name,
                    "datatype": col.attrib.get("datatype", ""),
                    "domain": col.attrib.get("param-domain-type", ""),
                    "value": col.attrib.get("value", ""),
                })
            continue

        # Map internal calc ID -> human caption for resolving formula references
        calc_id_map: Dict[str, str] = {}
        calculated_fields: List[Dict[str, Any]] = []
        ds_columns: List[Dict[str, Any]] = []

        for col in ds.findall("./column"):
            raw_name = col.attrib.get("name", "")
            if "__tableau_internal_object_id__" in raw_name:
                continue
            caption = col.attrib.get("caption") or _strip_brackets(raw_name)
            if raw_name and caption:
                calc_id_map[raw_name] = f"[{caption}]"

            col_entry = {
                "name": caption,
                "internal_name": raw_name,
                "datatype": col.attrib.get("datatype", ""),
                "role": col.attrib.get("role", ""),
                "type": col.attrib.get("type", ""),
            }
            calc_el = col.find("./calculation")
            if calc_el is not None and (calc_el.attrib.get("formula") or "").strip():
                raw_formula = calc_el.attrib.get("formula", "").strip()
                calculated_fields.append({
                    "name": caption,
                    "internal_name": raw_name,
                    "formula": raw_formula,
                    "datatype": col.attrib.get("datatype", ""),
                    "role": col.attrib.get("role", ""),
                    "datasource": ds_caption,
                })
            else:
                ds_columns.append(col_entry)

        # Resolve internal calculation IDs inside formulas (e.g. [Calculation_123] -> [Profit Margin])
        for cf in calculated_fields:
            resolved = cf["formula"]
            for cid, cname in calc_id_map.items():
                if cid in resolved and cid != cname:
                    resolved = resolved.replace(cid, cname)
            cf["formula"] = resolved

        # Extract tables & columns from metadata-records
        tables_cols: Dict[str, List[Dict[str, str]]] = {}
        for mr in ds.findall(".//metadata-records/metadata-record"):
            if mr.attrib.get("class") != "column":
                continue
            local_name = _strip_brackets(mr.findtext("local-name") or "")
            remote_name = _strip_brackets(mr.findtext("remote-name") or "")
            local_type = (mr.findtext("local-type") or "").strip()
            parent_raw = mr.findtext("parent-name") or ""
            parent_tbl = _clean_tableau_table_name(parent_raw) or ds_caption
            col_label = local_name or remote_name
            if not col_label or "__tableau_internal_object_id__" in col_label:
                continue
            tables_cols.setdefault(parent_tbl, [])
            if not any(c["name"] == col_label for c in tables_cols[parent_tbl]):
                tables_cols[parent_tbl].append({
                    "name": col_label,
                    "datatype": local_type,
                    "remote_name": remote_name,
                })

        # Physical joins & unions inside <connection>
        joins: List[Dict[str, Any]] = []
        unions: List[Dict[str, Any]] = []
        table_names_from_rels: List[str] = []
        for conn in ds.findall("./connection"):
            for rel in conn:
                if rel.tag.endswith("relation"):
                    _walk_physical_joins(rel, joins, unions)
                    for tn in _collect_relation_tables(rel):
                        if tn not in table_names_from_rels:
                            table_names_from_rels.append(tn)

        # Logical relationships (Tableau 2020.2+ object-graph)
        logical_rels: List[Dict[str, Any]] = []
        for elem in ds.iter():
            if elem.tag.endswith("object-graph"):
                obj_map: Dict[str, str] = {}
                for obj in elem.findall(".//objects/object"):
                    oid = obj.attrib.get("id", "")
                    ocap = obj.attrib.get("caption") or ""
                    if not ocap:
                        rel_t = obj.find(".//relation")
                        if rel_t is not None:
                            ocap = _clean_tableau_table_name(rel_t.attrib.get("name") or rel_t.attrib.get("table") or "")
                    if oid:
                        obj_map[oid] = ocap or oid
                    # Also collect physical joins nested inside an object's properties
                    for prop_rel in obj.findall("./properties/relation"):
                        _walk_physical_joins(prop_rel, joins, unions)

                for rel in elem.findall(".//relationships/relationship"):
                    ep1 = rel.find("./first-end-point")
                    ep2 = rel.find("./second-end-point")
                    t1 = obj_map.get(ep1.attrib.get("object-id", "") if ep1 is not None else "", "Left")
                    t2 = obj_map.get(ep2.attrib.get("object-id", "") if ep2 is not None else "", "Right")
                    expr = rel.find("./expression")
                    on_pairs = _extract_join_pairs(expr)
                    logical_rels.append({
                        "model": "Logical Relationship (Noodle)",
                        "join_type": "LOGICAL",
                        "left_table": t1,
                        "right_table": t2,
                        "on": [(_strip_brackets(l.split(".")[-1]), _strip_brackets(r.split(".")[-1])) for l, r in on_pairs],
                    })

        # Ensure tables discovered via relations or columns are represented
        for tn in table_names_from_rels:
            tables_cols.setdefault(tn, [])
        if not tables_cols and ds_columns:
            tables_cols[ds_caption] = [{"name": c["name"], "datatype": c["datatype"]} for c in ds_columns]

        datasources.append({
            "name": ds_name,
            "caption": ds_caption,
            "tables": tables_cols,
            "joins": joins,
            "logical_relationships": logical_rels,
            "unions": unions,
            "calculated_fields": calculated_fields,
            "columns": ds_columns,
        })

    worksheets = [
        ws.attrib.get("name", "")
        for ws in root.findall("./worksheets/worksheet")
        if ws.attrib.get("name")
    ]

    return {
        "workbook_name": wb_name,
        "source_path": path,
        "datasources": datasources,
        "parameters": parameters,
        "worksheets": worksheets,
        "embedded_data_files": embedded_data_files,
    }


def _workbook_summary_lines(wb: Dict[str, Any]) -> List[str]:
    lines = [f"Workbook: {wb['workbook_name']}"]
    for ds in wb.get("datasources", []):
        lines.append(f"Data source '{ds['caption']}': {len(ds['tables'])} table(s), "
                     f"{len(ds['logical_relationships'])} logical relationship(s), "
                     f"{len(ds['joins'])} physical join(s), {len(ds['calculated_fields'])} calculated field(s).")
        for r in ds.get("logical_relationships", []):
            on_txt = ", ".join(f"[{a}] = [{b}]" for a, b in r["on"]) or "(expression)"
            lines.append(f"  Logical Relationship (Noodle): {r['left_table']} <-> {r['right_table']} on {on_txt}")
        for j in ds.get("joins", []):
            on_txt = ", ".join(f"[{a}] = [{b}]" for a, b in j["on"]) or "(clause)"
            lines.append(f"  Physical {j['join_type']} Join: {j['left_table']} <-> {j['right_table']} on {on_txt}")
        for cf in ds.get("calculated_fields", [])[:15]:
            f_one = cf["formula"].replace("\n", " ")
            lines.append(f"  Calculated Field [{cf['name']}]: {f_one[:120]}")
    if wb.get("parameters"):
        lines.append("Parameters: " + ", ".join(f"[{p['name']}] ({p['datatype']})" for p in wb["parameters"][:10]))
    return lines


def smart_load_file(path: str) -> List[Dict[str, Any]]:
    """Load an Excel or CSV file.

    For Excel (.xlsx, .xlsm, .xls), loads EVERY sheet as its own table.
    For CSV, loads the file with encoding fallbacks and auto-cleaning.

    Returns a list of table dictionaries:
    [
        {
            "name": table_name,
            "df": cleaned_df,
            "report": list_of_log_strings,
            "source_path": path,
            "sheet_name": sheet_name or None,
            "raw_shape": (r, c),
            "clean_shape": (r, c),
        },
        ...
    ]
    """
    results: List[Dict[str, Any]] = []
    file_name = os.path.basename(path)
    file_stem, ext = os.path.splitext(file_name)
    low_ext = ext.lower()

    if low_ext in (".xlsx", ".xlsm", ".xls"):
        # Excel: inspect sheets
        excel_engine = "openpyxl" if low_ext in (".xlsx", ".xlsm") else None
        excel = None
        try:
            try:
                excel = pd.ExcelFile(path, engine=excel_engine)
            except Exception:
                excel = pd.ExcelFile(path)

            sheet_names = excel.sheet_names
            multi_sheet = len(sheet_names) > 1

            for sheet in sheet_names:
                try:
                    # Read with header=None to preserve raw title rows for smart detection
                    try:
                        raw_df = pd.read_excel(excel, sheet_name=sheet, header=None, engine=excel_engine)
                    except Exception:
                        raw_df = pd.read_excel(excel, sheet_name=sheet, header=None)

                    # Skip completely blank sheets
                    if raw_df.empty or raw_df.dropna(how="all").empty:
                        continue

                    # Determine table name
                    if multi_sheet:
                        table_name = str(sheet).strip()
                    else:
                        low_sheet = str(sheet).strip().lower()
                        if low_sheet in ("sheet1", "sheet 1", "feuil1", "tabelle1", "hoja1", "data", "table1"):
                            table_name = file_stem
                        else:
                            table_name = str(sheet).strip()

                    cleaned_df, report = clean_dataframe(
                        raw_df,
                        table_label=f"{file_name} [{sheet}]",
                        sheet_name=sheet,
                        file_name=file_name
                    )

                    if cleaned_df.empty:
                        continue

                    results.append({
                        "name": table_name,
                        "df": cleaned_df,
                        "report": report,
                        "source_path": path,
                        "sheet_name": sheet,
                        "raw_shape": raw_df.shape,
                        "clean_shape": cleaned_df.shape,
                    })
                except Exception as e:
                    # If one sheet fails, record error but continue loading other sheets
                    results.append({
                        "name": f"{file_stem} - {sheet}",
                        "df": pd.DataFrame(),
                        "report": [f"Failed to read sheet '{sheet}': {e}"],
                        "source_path": path,
                        "sheet_name": sheet,
                        "raw_shape": (0, 0),
                        "clean_shape": (0, 0),
                        "error": str(e),
                    })
        finally:
            if excel is not None:
                try:
                    excel.close()
                except Exception:
                    pass

    elif low_ext == ".csv":
        # CSV loading with encoding fallbacks
        raw_df = None
        last_err = None
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                # Load with header=None to allow smart header detection
                df_candidate = pd.read_csv(path, header=None, encoding=enc)
                if df_candidate.shape[1] == 1:
                    # Might be semicolon or tab delimited
                    df_candidate = pd.read_csv(path, header=None, encoding=enc, sep=None, engine="python")
                raw_df = df_candidate
                break
            except Exception as e:
                last_err = e

        if raw_df is None:
            raise last_err or ValueError(f"Could not decode CSV: {file_name}")

        cleaned_df, report = clean_dataframe(
            raw_df,
            table_label=file_name,
            sheet_name=None,
            file_name=file_name
        )

        results.append({
            "name": file_stem,
            "df": cleaned_df,
            "report": report,
            "source_path": path,
            "sheet_name": None,
            "raw_shape": raw_df.shape,
            "clean_shape": cleaned_df.shape,
        })
    elif low_ext in (".twb", ".twbx"):
        wb = parse_tableau_workbook(path)
        wb_lines = _workbook_summary_lines(wb)

        # If .twbx contains embedded CSV/Excel data files, extract and load them
        if low_ext == ".twbx" and wb.get("embedded_data_files"):
            with tempfile.TemporaryDirectory() as tmpdir:
                with zipfile.ZipFile(path, "r") as zf:
                    for member in wb["embedded_data_files"]:
                        safe_name = os.path.basename(member)
                        if not safe_name:
                            continue
                        dest = os.path.join(tmpdir, safe_name)
                        with zf.open(member) as src, open(dest, "wb") as dst:
                            dst.write(src.read())
                        try:
                            sub_tables = smart_load_file(dest)
                            for st in sub_tables:
                                st["source_path"] = f"{path}::{member}"
                                st["workbook_info"] = wb
                                st["report"] = list(st.get("report", [])) + [
                                    f"Extracted from Tableau packaged workbook '{file_name}' ({member})."
                                ] + wb_lines[:4]
                                results.append(st)
                        except Exception as e:
                            results.append({
                                "name": os.path.splitext(safe_name)[0],
                                "df": pd.DataFrame(),
                                "report": [f"Failed to read embedded data '{member}': {e}"],
                                "source_path": f"{path}::{member}",
                                "sheet_name": None,
                                "raw_shape": (0, 0),
                                "clean_shape": (0, 0),
                                "workbook_info": wb,
                                "error": str(e),
                            })

        # If .twb (XML-only) or .twbx had no CSV/Excel data (e.g. .hyper extract only), build schema-only tables
        loaded_names_lower = {r["name"].lower() for r in results if not r.get("error")}
        for ds in wb.get("datasources", []):
            for tname, tcols in ds.get("tables", {}).items():
                if tname.lower() in loaded_names_lower:
                    continue
                if not tcols:
                    continue
                col_dict: Dict[str, pd.Series] = {}
                for c in tcols:
                    cname = c["name"]
                    dt = (c.get("datatype") or "").lower()
                    if dt in ("integer", "int"):
                        col_dict[cname] = pd.Series(dtype="int64")
                    elif dt in ("real", "float", "double", "number"):
                        col_dict[cname] = pd.Series(dtype="float64")
                    elif dt in ("date", "datetime"):
                        col_dict[cname] = pd.Series(dtype="datetime64[ns]")
                    elif dt == "boolean":
                        col_dict[cname] = pd.Series(dtype="bool")
                    else:
                        col_dict[cname] = pd.Series(dtype="object")
                schema_df = pd.DataFrame(col_dict)
                results.append({
                    "name": tname,
                    "df": schema_df,
                    "report": [
                        f"Parsed Tableau schema from '{file_name}' (data source: '{ds['caption']}', schema-only metadata)."
                    ] + wb_lines,
                    "source_path": path,
                    "sheet_name": ds["caption"],
                    "raw_shape": (0, len(schema_df.columns)),
                    "clean_shape": (0, len(schema_df.columns)),
                    "is_schema_only": True,
                    "workbook_info": wb,
                })

        if not results:
            results.append({
                "name": file_stem,
                "df": pd.DataFrame(),
                "report": ["Parsed Tableau workbook metadata."] + wb_lines,
                "source_path": path,
                "sheet_name": None,
                "raw_shape": (0, 0),
                "clean_shape": (0, 0),
                "is_schema_only": True,
                "workbook_info": wb,
            })

    else:
        raise ValueError(f"Unsupported file type '{ext}'. Supported: CSV, XLSX, XLSM, XLS, TWB, TWBX")

    return results
