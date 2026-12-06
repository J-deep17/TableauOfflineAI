"""Generate real packaged Tableau Workbooks (.twbx) from active data, schema & AI answers.

Produces a valid Tableau 2020.2+ .twb XML + packaged Data/*.csv archive (.twbx)
that opens directly in Tableau Public Desktop 2024.1.2+ and Tableau Desktop, with:
- Multi-table Federated Data Source + <object-graph> logical relationships (noodles)
- Automatic Bridge Table generation/wiring when multi-valued ID keys are detected
- Calculated Fields extracted from Exam Assistant answers or workbook metadata
- Auto-generated Worksheets (<worksheet>) with Rows, Columns, Marks, Encodings
- Auto-generated Dashboard (<dashboard>) combining the generated sheets cleanly
"""
import hashlib
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

import exam_formatter
import relationship_engine


def _safe_filename(name: str, fallback: str = "Table") -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()).strip("._-")
    return s or fallback


def _short_id(prefix: str, seed: str) -> str:
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}.{digest}"


def _tableau_datatype_and_role(series: pd.Series, col_name: str) -> Tuple[str, str, str, str, str]:
    """Return (datatype, role, type_attr, remote_type, aggregation) for a pandas Series."""
    if pd.api.types.is_bool_dtype(series):
        return "boolean", "dimension", "nominal", "11", "Count"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime", "dimension", "ordinal", "7", "Year"

    kind = "string"
    try:
        kind = relationship_engine._dtype_kind(series, series.dropna(), str(col_name))
    except Exception:  # noqa: BLE001
        pass

    if kind == "date":
        return "date", "dimension", "ordinal", "7", "Year"
    if kind == "numeric" or pd.api.types.is_numeric_dtype(series):
        is_int = pd.api.types.is_integer_dtype(series)
        if not is_int:
            nn = pd.to_numeric(series.dropna(), errors="coerce").dropna()
            if len(nn) > 0 and ((nn % 1) == 0).all():
                is_int = True
        is_key_or_geo = relationship_engine.is_key_name(col_name) or bool(
            relationship_engine.tokenize(col_name)
            & {"zip", "postal", "lat", "lng", "latitude", "longitude", "year", "month", "quarter", "day"}
        )
        dtype = "integer" if is_int else "real"
        rtype = "20" if is_int else "5"
        if is_key_or_geo:
            return dtype, "dimension", "nominal", rtype, "Count"
        return dtype, "measure", "quantitative", rtype, "Sum"

    return "string", "dimension", "nominal", "130", "Count"


def _field_ref_parts(col_info: Dict[str, Any], agg: str = "") -> Tuple[str, str, str]:
    """Return (instance_name, derivation, type_attr) for a <column-instance>."""
    local_inner = col_info["local_name"][1:-1]  # strip [ ]
    dtype = col_info["datatype"]
    role = col_info["role"]
    if col_info.get("is_calc"):
        formula_up = (col_info.get("formula") or "").upper()
        if any(fn in formula_up for fn in ("SUM(", "AVG(", "COUNTD(", "COUNT(", "MIN(", "MAX(", "FIXED", "INCLUDE", "EXCLUDE", "RANK", "RUNNING_", "WINDOW_")):
            return f"[usr:{local_inner}:qk]", "User", "quantitative"
        return f"[sum:{local_inner}:qk]", "Sum", "quantitative"

    if role == "measure":
        agg_norm = (agg or "SUM").strip().upper()
        code_map = {
            "SUM": ("sum", "Sum"),
            "AVG": ("avg", "Avg"),
            "AVERAGE": ("avg", "Avg"),
            "MEAN": ("avg", "Avg"),
            "COUNTD": ("ctd", "CountD"),
            "COUNT": ("cnt", "Count"),
            "MIN": ("min", "Min"),
            "MAX": ("max", "Max"),
            "MEDIAN": ("med", "Median"),
        }
        pref, deriv = code_map.get(agg_norm, ("sum", "Sum"))
        return f"[{pref}:{local_inner}:qk]", deriv, "quantitative"

    if dtype in ("date", "datetime"):
        return f"[yr:{local_inner}:ok]", "Year", "ordinal"

    if agg and agg.strip().upper() in ("COUNTD", "COUNT"):
        pref, deriv = ("ctd", "CountD") if agg.strip().upper() == "COUNTD" else ("cnt", "Count")
        return f"[{pref}:{local_inner}:qk]", deriv, "quantitative"

    return f"[none:{local_inner}:nk]", "None", "nominal"


def _prepare_model_tables(
    tables: Dict[str, pd.DataFrame],
    analysis: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, pd.DataFrame], List[Dict[str, Any]]]:
    """Prepare packaged tables and logical relationship edges (creating bridge tables if flagged)."""
    non_empty = {
        name: df.copy()
        for name, df in (tables or {}).items()
        if isinstance(df, pd.DataFrame) and len(df.columns) > 0 and len(df) > 0
    }
    if not non_empty:
        raise ValueError("No tables with rows found. Load at least one CSV or Excel table first.")

    if analysis is None:
        analysis = relationship_engine.detect_all_relationships(non_empty) if len(non_empty) > 1 else {
            "tree": [], "union_candidates": {}, "profiles": {}
        }

    # Merge any true union members before packaging
    unions = analysis.get("union_candidates") or {}
    if unions:
        work_tables = relationship_engine.apply_unions(non_empty, unions)
        analysis = relationship_engine.detect_all_relationships(work_tables) if len(work_tables) > 1 else {
            "tree": [], "union_candidates": {}, "profiles": {}
        }
    else:
        work_tables = dict(non_empty)

    edges = [dict(e) for e in analysis.get("tree", [])]
    profiles = analysis.get("profiles") or {}

    # Expand multi-valued keys cleanly using bridge tables so Tableau keeps all rows
    final_edges: List[Dict[str, Any]] = []
    for e in edges:
        if not e.get("Needs bridge table"):
            final_edges.append(e)
            continue

        inserted = False
        for tbl, col, other, other_col in (
            (e["Table A"], e["Field A"], e["Table B"], e["Field B"]),
            (e["Table B"], e["Field B"], e["Table A"], e["Field A"]),
        ):
            tprof = profiles.get(tbl, {})
            cprof = tprof.get("columns", {}).get(col, {})
            if not cprof.get("is_multi_valued"):
                continue
            pks = [k for k in (tprof.get("single_pks") or tprof.get("primary_keys") or []) if k != col and k in work_tables[tbl].columns]
            if not pks:
                continue
            obj_col = pks[0]
            bridge_df = relationship_engine.build_bridge_table(work_tables[tbl], obj_col, col)
            bridge_name = f"{tbl}_{col}_Bridge"
            base = bridge_name
            idx = 2
            while bridge_name in work_tables:
                bridge_name = f"{base}_{idx}"
                idx += 1
            work_tables[bridge_name] = bridge_df
            final_edges.append({
                "Table A": tbl, "Field A": obj_col, "Table B": bridge_name, "Field B": obj_col,
                "is_composite": False, "Fields A": [obj_col], "Fields B": [obj_col],
            })
            final_edges.append({
                "Table A": bridge_name, "Field A": col, "Table B": other, "Field B": other_col,
                "is_composite": False, "Fields A": [col], "Fields B": [other_col],
            })
            inserted = True
            break
        if not inserted:
            final_edges.append(e)

    return work_tables, final_edges


def _extract_calc_name_and_formula(question: str, answer_md: str) -> Optional[Dict[str, str]]:
    formula = exam_formatter.extract_formula(answer_md or "")
    if not formula:
        return None
    name = ""
    for line in (answer_md or "").splitlines():
        m = re.match(r"^\s*(?:\*\*|[-*])?\s*Field\s*Name\s*:\s*`?([^`\r\n]+)`?", line, re.IGNORECASE)
        if m:
            name = m.group(1).strip().strip("[]`*")
            break
    if not name:
        q_clean = re.sub(r"[^A-Za-z0-9 ]+", " ", (question or "")).strip()
        words = [w.title() for w in q_clean.split()[:3] if len(w) > 1]
        name = " ".join(words) + " Calc" if words else "AI Calculation"
    return {"name": name[:64], "formula": formula.strip()}


def _find_matching_field(token: str, col_lookup: Dict[str, str]) -> Optional[str]:
    clean = token.strip().strip("[]`'\"")
    if not clean:
        return None
    low = clean.lower()
    if low in col_lookup:
        return col_lookup[low]
    norm = re.sub(r"[^a-z0-9]", "", low)
    for k, real in col_lookup.items():
        if re.sub(r"[^a-z0-9]", "", k) == norm:
            return real
    return None


def _pick_default_fields(
    work_tables: Dict[str, pd.DataFrame],
    col_catalog: Dict[str, Dict[str, Any]],
) -> Tuple[List[str], List[str], Optional[str]]:
    """Pick top categorical dimensions, top measures, and first date column for automatic charts."""
    dims: List[str] = []
    measures: List[str] = []
    date_col: Optional[str] = None

    # Sort tables by row count descending (skip bridge tables for default picks when possible)
    ordered_tables = sorted(
        work_tables.keys(),
        key=lambda t: (t.endswith("_Bridge"), -len(work_tables[t]))
    )
    for tbl in ordered_tables:
        df = work_tables[tbl]
        for c in df.columns:
            key = f"{tbl}::{c}"
            info = col_catalog.get(key)
            if not info:
                continue
            lname = info["local_name"]
            if info["datatype"] in ("date", "datetime") and date_col is None:
                date_col = lname
            elif info["role"] == "measure" and lname not in measures:
                measures.append(lname)
            elif info["role"] == "dimension" and info["datatype"] == "string" and not relationship_engine.is_key_name(c):
                nunq = df[c].nunique(dropna=True)
                if 2 <= nunq <= 50 and lname not in dims:
                    dims.append(lname)

    if not dims:
        for info in col_catalog.values():
            if info["role"] == "dimension" and not info.get("is_calc"):
                dims.append(info["local_name"])
                break
    return dims, measures, date_col


def build_workbook_spec(
    tables: Dict[str, pd.DataFrame],
    analysis: Optional[Dict[str, Any]] = None,
    question: str = "",
    answer_md: str = "",
    wb_infos: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a structured specification (tables, relations, calculated fields, worksheets, dashboard)."""
    work_tables, final_edges = _prepare_model_tables(tables, analysis)

    # Catalog every physical column across packaged tables, disambiguating collisions
    col_catalog: Dict[str, Dict[str, Any]] = {}
    used_local: Dict[str, int] = {}
    col_name_lookup: Dict[str, str] = {}

    for tbl in work_tables:
        df = work_tables[tbl]
        for idx, col in enumerate(df.columns):
            raw = str(col)
            dtype, role, type_attr, rtype, agg = _tableau_datatype_and_role(df[col], raw)
            if raw not in used_local:
                used_local[raw] = 1
                local_inner = raw
            else:
                used_local[raw] += 1
                local_inner = f"{raw} ({tbl})"
                while local_inner in used_local:
                    local_inner = f"{local_inner}_{used_local[raw]}"
                used_local[local_inner] = 1

            local_name = f"[{local_inner}]"
            entry = {
                "table": tbl,
                "remote_name": raw,
                "caption": raw,
                "local_name": local_name,
                "datatype": dtype,
                "role": role,
                "type_attr": type_attr,
                "remote_type": rtype,
                "aggregation": agg,
                "ordinal": idx,
                "is_calc": False,
            }
            col_catalog[f"{tbl}::{raw}"] = entry
            col_name_lookup.setdefault(raw.lower(), local_name)
            col_name_lookup[local_inner.lower()] = local_name

    # Collect Calculated Fields (from AI answer + any loaded .twb/.twbx)
    calc_fields: List[Dict[str, Any]] = []
    seen_calc_names = set()

    ai_calc = _extract_calc_name_and_formula(question, answer_md)
    candidates_cf = ([ai_calc] if ai_calc else [])
    for wb in (wb_infos or []):
        for ds in wb.get("datasources", []):
            for cf in ds.get("calculated_fields", []):
                candidates_cf.append({"name": cf["name"], "formula": cf["formula"]})

    for cf in candidates_cf:
        cname = (cf.get("name") or "").strip()
        cform = (cf.get("formula") or "").strip()
        if not cname or not cform or cname.lower() in seen_calc_names:
            continue
        seen_calc_names.add(cname.lower())
        calc_id = f"[Calculation_{hashlib.sha1(cname.encode('utf-8')).hexdigest()[:12]}]"
        calc_entry = {
            "caption": cname,
            "local_name": calc_id,
            "formula": cform,
            "datatype": "real",
            "role": "measure",
            "type_attr": "quantitative",
            "aggregation": "Sum",
            "is_calc": True,
        }
        calc_fields.append(calc_entry)
        col_catalog[f"__calc__::{cname}"] = calc_entry
        col_name_lookup[cname.lower()] = calc_id

    dims, measures, date_col = _pick_default_fields(work_tables, col_catalog)
    if ai_calc and col_name_lookup.get(ai_calc["name"].lower()):
        calc_local = col_name_lookup[ai_calc["name"].lower()]
        measures.insert(0, calc_local)

    # Parse Exam Assistant answer for primary sheet shelves & mark type
    sheets: List[Dict[str, Any]] = []
    if answer_md and answer_md.strip():
        rows_fields: List[Tuple[str, str]] = []
        cols_fields: List[Tuple[str, str]] = []
        color_field: Optional[str] = None
        mark = "Automatic"

        for line in answer_md.splitlines():
            low = line.lower()
            if "marks to bar" in low or "bar chart" in low:
                mark = "Bar"
            elif "marks to line" in low or "line chart" in low:
                mark = "Line"
            elif "marks to circle" in low or "scatter" in low:
                mark = "Circle"
            elif "marks to pie" in low or "pie chart" in low:
                mark = "Pie"
            elif "marks to square" in low or "heatmap" in low or "highlight table" in low:
                mark = "Square"

            bracket_refs = re.findall(r"\[([^\]]+)\]", line)
            agg_found = ""
            for ag in ("COUNTD", "AVG", "MIN", "MAX", "MEDIAN", "SUM", "COUNT"):
                if re.search(rf"\b{ag}\s*\(", line, re.IGNORECASE):
                    agg_found = ag
                    break

            if ("->" in line or "→" in line or "to " in low) and bracket_refs:
                resolved = _find_matching_field(bracket_refs[0], col_name_lookup)
                if resolved:
                    if re.search(r"\brows\b", low):
                        if (resolved, agg_found) not in rows_fields:
                            rows_fields.append((resolved, agg_found))
                    elif re.search(r"\bcolumns\b|\bcols\b", low):
                        if (resolved, agg_found) not in cols_fields:
                            cols_fields.append((resolved, agg_found))
                    elif re.search(r"\bcolor\b", low):
                        color_field = resolved

        # Fallback to FIELDS TO USE if steps didn't explicitly place both shelves
        if not rows_fields and not cols_fields:
            if dims:
                rows_fields.append((dims[0], ""))
            if measures:
                cols_fields.append((measures[0], "SUM"))
                if mark == "Automatic":
                    mark = "Bar"

        # Add clean title
        sheet_title = "Solution View"
        m_q = re.search(r"###\s*QUESTION\s*\n([^\n#]+)", answer_md, re.IGNORECASE)
        if m_q:
            q_line = re.sub(r"[^A-Za-z0-9 &_-]+", " ", m_q.group(1)).strip()
            if q_line:
                sheet_title = q_line[:36].strip()
        sheets.append({
            "name": sheet_title,
            "rows": rows_fields,
            "cols": cols_fields,
            "color": color_field,
            "mark": mark,
        })

    # Add clean analytical sheets so the Dashboard is always multi-view and useful
    existing_names = {s["name"] for s in sheets}
    if dims and measures:
        bar_name = "Category Breakdown"
        if bar_name not in existing_names and (
            not sheets or sheets[0]["rows"] != [(dims[0], "")] or sheets[0]["cols"] != [(measures[0], "SUM")]
        ):
            sheets.append({
                "name": bar_name,
                "rows": [(dims[0], "")],
                "cols": [(measures[0], "SUM")],
                "color": dims[1] if len(dims) > 1 else None,
                "mark": "Bar",
            })
            existing_names.add(bar_name)

    if date_col and measures:
        trend_name = "Trend Over Time"
        if trend_name not in existing_names:
            sheets.append({
                "name": trend_name,
                "rows": [(measures[0], "SUM")],
                "cols": [(date_col, "")],
                "color": dims[0] if dims else None,
                "mark": "Line",
            })
            existing_names.add(trend_name)

    if dims and measures and len(sheets) < 3:
        tbl_name = "Summary Table"
        if tbl_name not in existing_names:
            sheets.append({
                "name": tbl_name,
                "rows": [(d, "") for d in dims[:2]],
                "cols": [],
                "text": (measures[0], "SUM"),
                "mark": "Automatic",
            })
            existing_names.add(tbl_name)

    if not sheets:
        # Absolute fallback: first 2 columns from primary table
        first_tbl = next(iter(work_tables))
        first_cols = [col_catalog[f"{first_tbl}::{c}"]["local_name"] for c in list(work_tables[first_tbl].columns)[:2]]
        sheets.append({
            "name": "Overview Sheet",
            "rows": [(first_cols[0], "")] if first_cols else [],
            "cols": [(first_cols[1], "SUM")] if len(first_cols) > 1 else [],
            "mark": "Automatic",
        })

    dash_title = "Tableau Offline AI Dashboard"
    return {
        "work_tables": work_tables,
        "edges": final_edges,
        "col_catalog": col_catalog,
        "calc_fields": calc_fields,
        "sheets": sheets,
        "dashboard": {"name": dash_title, "sheets": [s["name"] for s in sheets]},
    }


def build_twb_xml(spec: Dict[str, Any]) -> str:
    """Render a complete Tableau 2020.2+ .twb XML string from a workbook spec."""
    work_tables: Dict[str, pd.DataFrame] = spec["work_tables"]
    edges: List[Dict[str, Any]] = spec["edges"]
    col_catalog: Dict[str, Dict[str, Any]] = spec["col_catalog"]
    calc_fields: List[Dict[str, Any]] = spec["calc_fields"]
    sheets: List[Dict[str, Any]] = spec["sheets"]
    dashboard: Dict[str, Any] = spec["dashboard"]

    by_local: Dict[str, Dict[str, Any]] = {info["local_name"]: info for info in col_catalog.values()}
    table_col_lookup: Dict[Tuple[str, str], str] = {
        (info["table"], info["remote_name"]): info["local_name"]
        for info in col_catalog.values()
        if not info.get("is_calc")
    }

    root = ET.Element("workbook", {
        "original-version": "18.1",
        "source-build": "2024.1.2 (20241.24.0425.1340)",
        "source-platform": "mac" if sys.platform == "darwin" else "win",
        "version": "18.1",
        "xmlns:user": "http://www.tableausoftware.com/xml/user",
    })
    manifest = ET.SubElement(root, "document-format-change-manifest")
    for flag_tag in (
        "_.fcp.AnimationOnByDefault.true...AnimationOnByDefault",
        "_.fcp.MarkAnimation.true...MarkAnimation",
        "_.fcp.ObjectModelEncapsulateLegacy.true...ObjectModelEncapsulateLegacy",
        "_.fcp.ObjectModelTableType.true...ObjectModelTableType",
        "_.fcp.SchemaViewerObjectModel.true...SchemaViewerObjectModel",
    ):
        ET.SubElement(manifest, flag_tag)

    prefs = ET.SubElement(root, "preferences")
    ET.SubElement(prefs, "preference", {"name": "ui.encoding.shelf.height", "value": "24"})
    ET.SubElement(prefs, "preference", {"name": "ui.shelf.height", "value": "26"})

    # ---------------- Data Source ----------------
    table_names_seed = "|".join(sorted(work_tables.keys()))
    ds_id = _short_id("federated", table_names_seed)
    ds_caption = " + ".join(list(work_tables.keys())[:3])
    if len(work_tables) > 3:
        ds_caption += f" (+{len(work_tables) - 3})"

    datasources_el = ET.SubElement(root, "datasources")
    ds_el = ET.SubElement(datasources_el, "datasource", {
        "caption": ds_caption,
        "inline": "true",
        "name": ds_id,
        "version": "18.1",
    })
    conn_el = ET.SubElement(ds_el, "connection", {"class": "federated"})
    named_conns_el = ET.SubElement(conn_el, "named-connections")

    csv_files: Dict[str, str] = {}
    obj_ids: Dict[str, str] = {}
    conn_ids: Dict[str, str] = {}

    for tbl in work_tables:
        safe = _safe_filename(tbl)
        fname = f"{safe}.csv"
        while fname in csv_files.values():
            fname = f"{safe}_{len(csv_files) + 1}.csv"
        csv_files[tbl] = fname
        cid = _short_id("textscan", tbl)
        oid = f"{safe}_{hashlib.sha1(tbl.encode('utf-8')).hexdigest()[:12]}"
        conn_ids[tbl] = cid
        obj_ids[tbl] = oid

        nc = ET.SubElement(named_conns_el, "named-connection", {"caption": tbl, "name": cid})
        ET.SubElement(nc, "connection", {
            "class": "textscan",
            "directory": "Data",
            "filename": fname,
            "password": "",
            "server": "",
        })

    def _append_relation_columns(rel_el: ET.Element, tbl_name: str, df: pd.DataFrame) -> None:
        cols_el = ET.SubElement(rel_el, "columns", {
            "character-set": "UTF-8",
            "header": "yes",
            "locale": "en_US",
            "separator": ",",
        })
        for idx, col in enumerate(df.columns):
            info = col_catalog[f"{tbl_name}::{col}"]
            ET.SubElement(cols_el, "column", {
                "datatype": info["datatype"],
                "name": str(col),
                "ordinal": str(idx),
            })

    # Legacy fallback relation points to the primary table
    first_tbl = next(iter(work_tables))
    first_fname = csv_files[first_tbl]
    first_stem = os.path.splitext(first_fname)[0]
    rel_top = ET.SubElement(conn_el, "_.fcp.ObjectModelEncapsulateLegacy.false...relation", {
        "connection": conn_ids[first_tbl],
        "name": first_tbl,
        "table": f"[{first_stem}#csv]",
        "type": "table",
    })
    _append_relation_columns(rel_top, first_tbl, work_tables[first_tbl])

    # Metadata records for every table column
    meta_el = ET.SubElement(conn_el, "metadata-records")
    for tbl, df in work_tables.items():
        fname = csv_files[tbl]
        fstem = os.path.splitext(fname)[0]
        for col in df.columns:
            info = col_catalog[f"{tbl}::{col}"]
            mr = ET.SubElement(meta_el, "metadata-record", {"class": "column"})
            ET.SubElement(mr, "remote-name").text = info["remote_name"]
            ET.SubElement(mr, "remote-type").text = info["remote_type"]
            ET.SubElement(mr, "local-name").text = info["local_name"]
            ET.SubElement(mr, "parent-name").text = f"[{fstem}#csv]"
            ET.SubElement(mr, "remote-alias").text = info["remote_name"]
            ET.SubElement(mr, "ordinal").text = str(info["ordinal"])
            ET.SubElement(mr, "local-type").text = info["datatype"]
            ET.SubElement(mr, "aggregation").text = info["aggregation"]
            ET.SubElement(mr, "contains-null").text = "true"

    # Top-level datasource column metadata + calculated fields
    for info in col_catalog.values():
        attrs = {
            "datatype": info["datatype"],
            "name": info["local_name"],
            "role": info["role"],
            "type": info["type_attr"],
        }
        if info.get("caption") and info["local_name"] != f"[{info['caption']}]":
            attrs["caption"] = info["caption"]
        col_el = ET.SubElement(ds_el, "column", attrs)
        if info.get("is_calc"):
            ET.SubElement(col_el, "calculation", {
                "class": "tableau",
                "formula": info["formula"],
            })

    # Object Graph (Tableau 2020.2+ logical tables + noodles)
    og_el = ET.SubElement(ds_el, "_.fcp.ObjectModelEncapsulateLegacy.true...object-graph")
    objs_el = ET.SubElement(og_el, "objects")
    for tbl, df in work_tables.items():
        fname = csv_files[tbl]
        fstem = os.path.splitext(fname)[0]
        obj = ET.SubElement(objs_el, "object", {"caption": tbl, "id": obj_ids[tbl]})
        props = ET.SubElement(obj, "properties", {"context": ""})
        rel = ET.SubElement(props, "relation", {
            "connection": conn_ids[tbl],
            "name": tbl,
            "table": f"[{fstem}#csv]",
            "type": "table",
        })
        _append_relation_columns(rel, tbl, df)

    rels_el = ET.SubElement(og_el, "relationships")
    for e in edges:
        ta, tb = e["Table A"], e["Table B"]
        if ta not in obj_ids or tb not in obj_ids:
            continue
        rel_el = ET.SubElement(rels_el, "relationship")
        fields_a = e.get("Fields A") or [e["Field A"]]
        fields_b = e.get("Fields B") or [e["Field B"]]
        pairs = list(zip(fields_a, fields_b))

        def _add_eq(parent_el: ET.Element, fa: str, fb: str) -> None:
            loc_a = table_col_lookup.get((ta, fa), f"[{fa}]")
            loc_b = table_col_lookup.get((tb, fb), f"[{fb}]")
            eq = ET.SubElement(parent_el, "expression", {"op": "="})
            ET.SubElement(eq, "expression", {"op": loc_a})
            ET.SubElement(eq, "expression", {"op": loc_b})

        if len(pairs) == 1:
            _add_eq(rel_el, pairs[0][0], pairs[0][1])
        else:
            and_el = ET.SubElement(rel_el, "expression", {"op": "AND"})
            for fa, fb in pairs:
                _add_eq(and_el, fa, fb)

        ET.SubElement(rel_el, "first-end-point", {"object-id": obj_ids[ta]})
        ET.SubElement(rel_el, "second-end-point", {"object-id": obj_ids[tb]})

    # ---------------- Worksheets ----------------
    ws_parent = ET.SubElement(root, "worksheets")
    for sh in sheets:
        ws_el = ET.SubElement(ws_parent, "worksheet", {"name": sh["name"]})
        tbl_el = ET.SubElement(ws_el, "table")
        view_el = ET.SubElement(tbl_el, "view")
        ds_refs = ET.SubElement(view_el, "datasources")
        ET.SubElement(ds_refs, "datasource", {"caption": ds_caption, "name": ds_id})

        # Collect all referenced field instances
        deps_el = ET.SubElement(view_el, "datasource-dependencies", {"datasource": ds_id})
        declared_cols = set()
        declared_instances = set()
        rows_exprs: List[str] = []
        cols_exprs: List[str] = []
        enc_color: Optional[str] = None
        enc_text: Optional[str] = None

        def _register(local_col: str, agg: str = "") -> str:
            info = by_local.get(local_col)
            if not info:
                return f"[{ds_id}].{local_col}"
            if local_col not in declared_cols:
                declared_cols.add(local_col)
                cattrs = {
                    "datatype": info["datatype"],
                    "name": info["local_name"],
                    "role": info["role"],
                    "type": info["type_attr"],
                }
                if info.get("caption") and info["local_name"] != f"[{info['caption']}]":
                    cattrs["caption"] = info["caption"]
                cel = ET.SubElement(deps_el, "column", cattrs)
                if info.get("is_calc"):
                    ET.SubElement(cel, "calculation", {"class": "tableau", "formula": info["formula"]})
            inst_name, deriv, inst_type = _field_ref_parts(info, agg)
            if inst_name not in declared_instances:
                declared_instances.add(inst_name)
                ET.SubElement(deps_el, "column-instance", {
                    "column": info["local_name"],
                    "derivation": deriv,
                    "name": inst_name,
                    "pivot": "key",
                    "type": inst_type,
                })
            return f"[{ds_id}].{inst_name}"

        for lcol, agg in sh.get("rows", []):
            rows_exprs.append(_register(lcol, agg))
        for lcol, agg in sh.get("cols", []):
            cols_exprs.append(_register(lcol, agg))
        if sh.get("color"):
            enc_color = _register(sh["color"], "")
        if sh.get("text"):
            enc_text = _register(sh["text"][0], sh["text"][1])

        ET.SubElement(view_el, "aggregation", {"value": "true"})
        ET.SubElement(tbl_el, "style")

        panes_el = ET.SubElement(tbl_el, "panes")
        pane_el = ET.SubElement(panes_el, "pane", {"selection-relaxation-option": "selection-relaxation-allow"})
        pview = ET.SubElement(pane_el, "view")
        ET.SubElement(pview, "breakdown", {"value": "auto"})
        ET.SubElement(pane_el, "mark", {"class": sh.get("mark", "Automatic")})
        if enc_color or enc_text:
            enc_el = ET.SubElement(pane_el, "encodings")
            if enc_color:
                ET.SubElement(enc_el, "color", {"column": enc_color})
            if enc_text:
                ET.SubElement(enc_el, "text", {"column": enc_text})

        rows_el = ET.SubElement(tbl_el, "rows")
        if rows_exprs:
            rows_el.text = " / ".join(rows_exprs)
        cols_el = ET.SubElement(tbl_el, "cols")
        if cols_exprs:
            cols_el.text = " / ".join(cols_exprs)

    # ---------------- Dashboard ----------------
    dash_parent = ET.SubElement(root, "dashboards")
    dash_el = ET.SubElement(dash_parent, "dashboard", {"name": dashboard["name"]})
    ET.SubElement(dash_el, "size", {"maxheight": "800", "maxwidth": "1200", "minheight": "800", "minwidth": "1200"})
    zones_el = ET.SubElement(dash_el, "zones")
    root_zone = ET.SubElement(zones_el, "zone", {
        "h": "100000", "id": "1", "type-v2": "layout-basic", "w": "100000", "x": "0", "y": "0"
    })
    flow_zone = ET.SubElement(root_zone, "zone", {
        "h": "96000", "id": "2", "param": "vert", "type-v2": "layout-flow", "w": "96000", "x": "2000", "y": "2000"
    })
    title_zone = ET.SubElement(flow_zone, "zone", {
        "h": "8000", "id": "3", "type-v2": "text", "w": "96000", "x": "2000", "y": "2000"
    })
    ft_el = ET.SubElement(title_zone, "formatted-text")
    ET.SubElement(ft_el, "run", {"bold": "true", "fontsize": "15"}).text = dashboard["name"]

    dash_sheets = dashboard.get("sheets") or []
    avail_h = 88000
    per_h = max(20000, avail_h // max(len(dash_sheets), 1))
    cur_y = 10000
    for idx, sname in enumerate(dash_sheets):
        z = ET.SubElement(flow_zone, "zone", {
            "h": str(per_h), "id": str(10 + idx), "name": sname,
            "type-v2": "worksheet", "w": "96000", "x": "2000", "y": str(cur_y)
        })
        lo = ET.SubElement(z, "layout-options")
        t = ET.SubElement(lo, "title")
        ft = ET.SubElement(t, "formatted-text")
        ET.SubElement(ft, "run").text = sname
        cur_y += per_h

    ET.SubElement(dash_el, "devicedeltas")

    # ---------------- Windows (makes tabs visible on open) ----------------
    wins_el = ET.SubElement(root, "windows", {"source-height": "30"})
    for sh in sheets:
        w = ET.SubElement(wins_el, "window", {"class": "worksheet", "name": sh["name"]})
        cards = ET.SubElement(w, "cards")
        top_edge = ET.SubElement(cards, "edge", {"name": "top"})
        ET.SubElement(top_edge, "strip", {"size": "2147483647"}).append(ET.Element("card", {"type": "columns"}))
        ET.SubElement(top_edge, "strip", {"size": "2147483647"}).append(ET.Element("card", {"type": "rows"}))
    ET.SubElement(wins_el, "window", {"class": "dashboard", "name": dashboard["name"]})

    if hasattr(ET, "indent"):
        ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    return "<?xml version='1.0' encoding='utf-8' ?>\n" + xml_body


def generate_twbx(
    out_path: str,
    tables: Dict[str, pd.DataFrame],
    analysis: Optional[Dict[str, Any]] = None,
    question: str = "",
    answer_md: str = "",
    wb_infos: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Generate and package a complete .twbx workbook (or standalone .twb) on disk."""
    spec = build_workbook_spec(tables, analysis=analysis, question=question, answer_md=answer_md, wb_infos=wb_infos)
    xml_str = build_twb_xml(spec)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ext = os.path.splitext(out_path)[1].lower()
    if ext == ".twb":
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(xml_str)
    else:
        twb_name = os.path.splitext(os.path.basename(out_path))[0] + ".twb"
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(twb_name, xml_str.encode("utf-8"))
            used_fnames = set()
            for tbl, df in spec["work_tables"].items():
                safe = _safe_filename(tbl)
                fname = f"{safe}.csv"
                while fname in used_fnames:
                    fname = f"{safe}_{len(used_fnames) + 1}.csv"
                used_fnames.add(fname)
                zf.writestr(f"Data/{fname}", df.to_csv(index=False).encode("utf-8"))

    return {
        "path": out_path,
        "tables": list(spec["work_tables"].keys()),
        "relationships": len(spec["edges"]),
        "worksheets": [s["name"] for s in spec["sheets"]],
        "dashboards": [spec["dashboard"]["name"]],
        "calculated_fields": [c["caption"] for c in spec["calc_fields"]],
    }


def open_in_tableau(twbx_path: str) -> Tuple[bool, str]:
    """Open the generated .twbx file in the OS-associated Tableau Public / Desktop app."""
    try:
        if sys.platform == "win32":
            os.startfile(twbx_path)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", twbx_path])
        else:
            subprocess.Popen(["xdg-open", twbx_path])
        return True, "Opened in Tableau."
    except Exception as e:  # noqa: BLE001
        return False, str(e)
