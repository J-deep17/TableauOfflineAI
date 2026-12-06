"""Robust, General-Purpose Tableau Relationship Detection Engine (v2).

What changed vs v1 (all of these caused wrong schemas / wrong relationships):
 * Column-type detection no longer uses substring tests ("Candidate ID" contains "date",
   "Timesheet ID" contains "time", "Amount Paid" ends with "id"). Names are split into
   words (camelCase aware) and dates must also *look* like dates.
 * Fuzzy name matching is much stricter: "Job ID" no longer matches "Job Role ID",
   "Customer ID" no longer matches "Customer Group ID". Extra words must name the table.
   Abbreviations (Cand ID = Candidate ID, Emp = Employee, Dept = Department) are understood.
 * Measures, dates and calendar columns (Year, Month ...) can never be join keys.
 * Overlap is judged by *containment* (is the smaller key set inside the larger one?),
   so an optional lookup table such as Returns (only returned orders) still connects.
 * Many-to-many is only allowed for strongly matching ID columns - never for plain
   categorical columns like Region/Category that merely repeat on both sides.
 * Spanning tree prefers real parent->child keys over many-to-many "sibling" links
   (Candidate.[Job Position ID] = Employee.[Job Position ID] is no longer chosen
   instead of linking both to Job Position).
 * Union candidates (Orders / Orders Add-On) are merged BEFORE profiling and are never
   given relationships of their own, so the model is not double counted.
 * Composite keys ignore names/dates/measures and are only used when no good single key exists.
 * Disconnected tables now explain the closest rejected candidate and why it was rejected.
"""
import datetime
import re
import warnings
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

# --------------------------------------------------------------------------
# Vocabulary
# --------------------------------------------------------------------------
_RAW_GENERIC = {
    "name", "date", "status", "type", "description", "desc", "notes", "note",
    "city", "state", "country", "comment", "comments", "value", "total",
    "summary", "count", "title", "gender", "email", "phone", "address", "remark",
    "remarks", "age", "flag", "year", "month", "quarter", "week", "day", "fy",
    "currency", "unit", "level", "priority",
}
_RAW_DESCRIPTIVE_LAST = {
    "name", "date", "status", "type", "description", "desc", "title", "email",
    "phone", "address", "comment", "note", "gender", "remark", "city", "state",
    "country", "time",
}
_RAW_MEASURE_WORDS = {
    "goal", "target", "sales", "profit", "revenue", "cost", "discount", "amount",
    "budget", "salary", "price", "margin", "quantity", "qty", "experience", "exp",
    "fee", "tax", "rate", "ratio", "score", "balance", "weight", "height", "latitude",
    "longitude", "lat", "lng", "percent", "pct", "stock", "units", "wage", "pay",
}
KEY_TOKENS = {"id", "code", "key", "num", "number", "no", "pk", "fk", "sku", "uid",
              "guid", "ref", "nbr", "identifier"}
DATE_TOKENS = {"date", "dt", "time", "timestamp", "datetime", "dob"}

KNOWN_ALIAS_FAMILIES = [
    {"postalcode", "zip", "zipcode", "postcode"},
    {"customerid", "custid", "clientid", "customerno", "customernumber"},
    {"productid", "prodid", "itemid", "sku", "productcode"},
    {"employeeid", "empid", "workerid", "staffid", "staffnumber", "employeeno", "employeenumber", "empno"},
    {"orderid", "ordernum", "ordernumber", "invoicenumber", "invoiceid", "orderno"},
    {"state", "province", "stateprovince"},
    {"country", "countryregion", "nation"},
    {"categoryid", "catid"},
    {"vendorid", "supplierid"},
    {"storeid", "shopid"},
    {"roleid", "jobroleid", "positionroleid"},
    {"jobid", "jobpositionid", "positionid"},
]


def norm_str(x: Any) -> str:
    """Lowercase alphanumeric only."""
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NON_ID_ENDINGS = {
    "paid", "said", "maid", "laid", "raid", "valid", "invalid", "solid",
    "liquid", "fluid", "acid", "void", "grid", "rapid", "vivid", "humid",
    "rigid", "timid", "hybrid", "stupid", "morbid", "placid", "candid",
    "frigid", "orchid", "pyramid", "druid", "eyelid", "torpid", "turgid",
    "bovid", "rabid", "alkaloid", "android", "asteroid", "humanoid",
    "paranoid", "polaroid", "steroid", "tabloid", "thyroid", "trapezoid",
    "mid", "kid", "lid", "bid", "hid", "did", "rid", "skid", "slid",
    "cupid", "aphid", "monkey", "donkey", "turkey", "whiskey", "jockey",
    "hockey", "lackey", "episode", "explode", "implode", "decode", "encode",
    "geocode",
}
_COMPACT_KEY_SPLIT = re.compile(r"^([a-z0-9]{2,}?)(ids?|code|key|sku|uid|guid|pk|fk)$")


def split_words(text: Any) -> List[str]:
    """'EmployeeID' -> ['employee','id'];  'PEAKID' -> ['peak','id'];  'Amount Paid' -> ['amount','paid']."""
    raw_words = re.findall(r"[a-z0-9]+", _CAMEL.sub(" ", str(text)).lower())
    out: List[str] = []
    for w in raw_words:
        if w not in _NON_ID_ENDINGS:
            m = _COMPACT_KEY_SPLIT.match(w)
            if m:
                out.extend((m.group(1), m.group(2)))
                continue
        out.append(w)
    return out


def _sing(w: str) -> str:
    if w in ("ids", "nos"):
        return w[:-1]
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def tokenize(text: Any) -> Set[str]:
    """Singularised word tokens of a column / table name."""
    return {_sing(w) for w in split_words(text) if len(w) > 1}


GENERIC_SING = {_sing(w) for w in _RAW_GENERIC}
DESCRIPTIVE_LAST = {_sing(w) for w in _RAW_DESCRIPTIVE_LAST}
MEASURE_SING = {_sing(w) for w in _RAW_MEASURE_WORDS}
# longer measure words are also accepted as substrings of compact names ("totalsales")
_LONG_MEASURE = [w for w in MEASURE_SING if len(w) >= 5]

# compact (no separators) key spellings such as 'empid', 'custid', 'sku'
COMPACT_KEYS = {m for g in KNOWN_ALIAS_FAMILIES for m in g
                if m.endswith(("id", "num", "number", "no", "sku", "code"))}


def is_key_name(col: Any) -> bool:
    """True if the column NAME says it is an identifier (word based, not substring based)."""
    return bool(tokenize(col) & KEY_TOKENS) or norm_str(col) in COMPACT_KEYS


def key_core(col: Any) -> Set[str]:
    return tokenize(col) - KEY_TOKENS


# --------------------------------------------------------------------------
# Token comparison helpers (tolerate abbreviations)
# --------------------------------------------------------------------------
def _is_subseq(s: str, l: str) -> bool:
    it = iter(l)
    return all(ch in it for ch in s)


def _tok_eq(a: str, b: str) -> bool:
    if a == b:
        return True
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    if len(s) < 3:
        return False
    if l.startswith(s):                       # cand -> candidate, emp -> employee
        return True
    return s[0] == l[0] and len(s) >= 3 and _is_subseq(s, l)   # dept -> department, mgr -> manager


def _subset(a: Set[str], b: Set[str]) -> bool:
    return bool(a) and all(any(_tok_eq(x, y) for y in b) for x in a)


def _set_eq(a: Set[str], b: Set[str]) -> bool:
    return _subset(a, b) and _subset(b, a)


def _extra(long_core: Set[str], short_core: Set[str]) -> Set[str]:
    return {t for t in long_core if not any(_tok_eq(t, s) for s in short_core)}


# --------------------------------------------------------------------------
# Value normalisation
# --------------------------------------------------------------------------
_PLAIN_NUM = r"[+-]?\d+(?:\.\d+)?"


def norm_series(s: pd.Series) -> pd.Series:
    """Normalise values for key matching: trim, lowercase, '007'==7==7.0, '1E5' stays text."""
    try:
        text = s.astype(str).str.strip()
        out = text.str.lower()
        isnum = text.str.fullmatch(_PLAIN_NUM).fillna(False).astype(bool)
        if isnum.any():
            num = pd.to_numeric(text[isnum], errors="coerce")
            isint = (num % 1 == 0) & (num.abs() < 1e15)
            if isint.any():
                ints = num[isint].astype("int64").astype(str)
                out.loc[ints.index] = ints
            if (~isint).any():
                fl = num[~isint].astype(str)
                out.loc[fl.index] = fl
        return out.where(s.notna())
    except Exception:
        return s.astype(str).str.strip().str.lower().where(s.notna())


# --------------------------------------------------------------------------
# Column type inference
# --------------------------------------------------------------------------
_DATE_PAT = r"^\s*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?\s*$"


def _looks_date(non_null: pd.Series, name: str) -> bool:
    sample = non_null.head(200)
    if len(sample) == 0:
        return False
    py_dates = sample.map(lambda v: isinstance(v, (pd.Timestamp, datetime.datetime, datetime.date)))
    if py_dates.mean() >= 0.9:
        return True
    strs = sample[sample.map(lambda v: isinstance(v, str))]
    if len(strs) < 0.9 * len(sample):
        return False
    if strs.str.match(_DATE_PAT).mean() >= 0.9:
        return True
    if tokenize(name) & DATE_TOKENS:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                parsed = pd.to_datetime(strs, errors="coerce", format="mixed")
            return bool(parsed.notna().mean() >= 0.8)
        except Exception:
            return False
    return False


def _numeric_ratio(non_null: pd.Series) -> float:
    sample = non_null.head(200)
    if len(sample) == 0:
        return 0.0
    def ok(v):
        if isinstance(v, bool):
            return False
        if isinstance(v, (int, float)):
            return True
        return bool(re.fullmatch(_PLAIN_NUM, str(v).strip()))
    return float(sample.map(ok).mean())


def _dtype_kind(s: pd.Series, non_null: pd.Series, name: str) -> str:
    if pd.api.types.is_bool_dtype(s):
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "date"
    if pd.api.types.is_numeric_dtype(s):
        return "numeric"
    if len(non_null) == 0:
        return "string"
    if _looks_date(non_null, name):
        return "date"
    if _numeric_ratio(non_null) >= 0.95:
        return "numeric"
    return "string"


def _has_fraction(non_null: pd.Series) -> bool:
    try:
        num = pd.to_numeric(non_null, errors="coerce").dropna()
        return bool(len(num) and ((num % 1) != 0).any())
    except Exception:
        return False


# --------------------------------------------------------------------------
# Multi-valued key cells such as "6969, 8134" (several IDs packed in one cell)
# --------------------------------------------------------------------------
_MULTI_RE = r"^\s*[A-Za-z0-9_\-\.]+(?:\s*[,;|]\s*[A-Za-z0-9_\-\.]+)+\s*$"
_MULTI_SPLIT = r"\s*[,;|]\s*"


def _detect_multi_valued(non_null: pd.Series) -> Tuple[bool, int, str]:
    """(is_multi_valued, rows_with_several_ids, example). Only meaningful for text key columns."""
    try:
        txt = non_null.astype(str)
        cand = txt[txt.str.contains(r"[,;|]", regex=True)]      # cheap pre-filter: skip the regex on clean IDs
        hit = cand[cand.str.match(_MULTI_RE)] if len(cand) else cand
        rows = int(len(hit))
        example = str(hit.iloc[0]).strip() if rows else ""
    except Exception:
        return False, 0, ""
    return (rows >= 2 and rows / max(len(non_null), 1) >= 0.005), rows, example


def explode_ids(series: pd.Series) -> pd.Series:
    """One row per ID; the original row index is kept so results can be grouped back."""
    tokens = series.dropna().astype(str).str.split(_MULTI_SPLIT).explode().str.strip()
    return tokens[tokens != ""]


def build_bridge_table(df: pd.DataFrame, object_col: str, multi_col: str) -> pd.DataFrame:
    """Bridge table (one row per object per ID) for a multi-valued key column.
    e.g. build_bridge_table(artworks, "ObjectID", "ConstituentID") -> ObjectID, ConstituentID."""
    ids = explode_ids(df[multi_col])
    out = pd.DataFrame({object_col: df.loc[ids.index, object_col].to_numpy(), multi_col: ids.to_numpy()})
    num = pd.to_numeric(out[multi_col], errors="coerce")
    if num.notna().all():
        out[multi_col] = num.astype("int64")
    return out.drop_duplicates().reset_index(drop=True)


_ROW_CACHE: Dict[Tuple[int, str, bool], Tuple[pd.Series, Optional[pd.Series]]] = {}


def _row_match_rate(df: pd.DataFrame, col: str, other_values: Set[str], multi: bool) -> Tuple[float, int]:
    """(share of non-null rows whose key (every ID, if multi-valued) exists on the other side, rows not matched).
    The normalised column is cached for the run, so a big table is normalised once, not once per candidate."""
    key = (id(df), str(col), multi)
    if key not in _ROW_CACHE:
        s = df[col].dropna()
        if multi:
            tokens = explode_ids(s)
            _ROW_CACHE[key] = (norm_series(tokens), s.index.to_series())
        else:
            _ROW_CACHE[key] = (norm_series(s), None)
    normed, idx = _ROW_CACHE[key]
    if len(normed) == 0:
        return 1.0, 0
    hit = normed.isin(other_values)
    if multi:
        n_rows = len(idx)
        row_ok = hit.groupby(level=0).all().reindex(idx.index).fillna(False)
        bad = int((~row_ok).sum())
    else:
        n_rows = len(normed)
        bad = int((~hit).sum())
    return round(1 - bad / max(n_rows, 1), 4), bad


# --------------------------------------------------------------------------
# Table & Column Profiling
# --------------------------------------------------------------------------
def profile_table(name: str, df: pd.DataFrame) -> Dict[str, Any]:
    total_rows = len(df)
    cols: Dict[str, Dict[str, Any]] = {}

    for c in df.columns:
        s = df[c]
        non_null = s.dropna()
        non_null_count = len(non_null)
        null_count = int(s.isna().sum())
        null_rate = null_count / max(total_rows, 1)
        c_norm = norm_str(c)
        toks = tokenize(c)

        key_name = is_key_name(c)
        is_multi, multi_rows, multi_example = (False, 0, "")
        if key_name and non_null_count and not pd.api.types.is_numeric_dtype(s):
            is_multi, multi_rows, multi_example = _detect_multi_valued(non_null)
        vals = explode_ids(non_null) if is_multi else non_null      # what the key really contains
        kind = _dtype_kind(s, vals, str(c))

        is_measure = False
        if kind == "numeric" and not key_name:
            by_name = bool(toks & MEASURE_SING) or any(w in c_norm for w in _LONG_MEASURE)
            is_measure = by_name or _has_fraction(non_null)

        distinct = int(vals.nunique()) if non_null_count else 0
        ratio = distinct / max(len(vals), 1)
        unusable = is_measure or kind in ("date", "boolean")
        is_unique = bool(non_null_count >= 1 and distinct == non_null_count and null_rate < 0.05
                         and not unusable and not is_multi)

        # alphanumeric codes like JP001, CA-2019-1001 (needs letters AND digits)
        has_id_values = False
        if non_null_count and kind == "string":
            sample = [str(v).strip() for v in non_null.head(50)]
            hits = sum(1 for v in sample
                       if re.fullmatch(r"[A-Za-z0-9_\-]{2,30}", v) and any(ch.isdigit() for ch in v)
                       and any(ch.isalpha() for ch in v))
            has_id_values = hits / max(len(sample), 1) >= 0.70

        is_id_like = (key_name or has_id_values) and distinct > 1 and not unusable
        words = [_sing(w) for w in split_words(c) if len(w) > 1]
        is_generic = bool(words) and set(words) <= GENERIC_SING and not key_name
        is_descriptive = bool(words) and words[-1] in DESCRIPTIVE_LAST and not key_name

        values_set: Set[str] = set()
        if non_null_count and not unusable:
            values_set = set(norm_series(vals).dropna().unique())

        cols[c] = {
            "name": c, "norm_name": c_norm, "tokens": toks, "dtype_kind": kind,
            "null_count": null_count, "null_rate": round(null_rate, 4),
            "distinct_count": distinct, "non_null_count": non_null_count,
            "uniqueness_ratio": round(ratio, 4), "is_unique": is_unique,
            "is_measure": is_measure, "is_id_like": is_id_like, "is_generic": is_generic,
            "is_descriptive": is_descriptive, "is_key_name": key_name, "values_set": values_set,
            "is_multi_valued": is_multi, "multi_rows": multi_rows, "multi_example": multi_example,
            "multi_rate": round(multi_rows / max(non_null_count, 1), 4),
        }

    single_pks = [c for c, p in cols.items() if p["is_unique"] and p["is_id_like"]]
    if not single_pks:
        single_pks = [c for c, p in cols.items()
                      if p["is_unique"] and not p["is_generic"] and not p["is_descriptive"]]
    foreign_keys = [
        c for c, p in cols.items()
        if (p["is_key_name"] or p["is_id_like"]) and not p["is_unique"] and not p["is_measure"]
    ]

    # composite key candidates: dimension-like columns only (no names, dates, measures)
    composite_pks: List[Tuple[str, ...]] = []
    if total_rows > 1 and len(df.columns) >= 2:
        cand = [c for c, p in cols.items()
                if not p["is_measure"] and p["dtype_kind"] not in ("date", "boolean")
                and not p["is_generic"] and not p["is_descriptive"]
                and p["distinct_count"] > 1 and p["null_rate"] < 0.05
                and p["distinct_count"] < total_rows]
        cand.sort(key=lambda c: (not cols[c]["is_key_name"], cols[c]["distinct_count"]))
        cand = cand[:7]
        for i in range(len(cand)):
            for j in range(i + 1, len(cand)):
                c1, c2 = cand[i], cand[j]
                if df[[c1, c2]].dropna().drop_duplicates().shape[0] == total_rows:
                    composite_pks.append((c1, c2))

    return {
        "table_name": name, "norm_name": norm_str(name), "tokens": tokenize(name),
        "total_rows": total_rows, "columns": cols, "single_pks": single_pks,
        "primary_keys": single_pks,          # the UI reads this key
        "foreign_keys": foreign_keys,
        "composite_pks": composite_pks,
    }


# --------------------------------------------------------------------------
# Semantic matching of two column names
# --------------------------------------------------------------------------
def _semantic(t1: str, c1: str, t2: str, c2: str) -> Tuple[bool, float, str, str]:
    """(matches, score, reason, strength) where strength is 'strong' or 'fuzzy'."""
    n1, n2 = norm_str(c1), norm_str(c2)
    if n1 == n2:
        return True, 1.0, f"Identical column names ('{c1}')", "strong"
    for g in KNOWN_ALIAS_FAMILIES:
        if n1 in g and n2 in g:
            return True, 0.95, f"Recognized business alias ('{c1}' <-> '{c2}')", "strong"

    if not (is_key_name(c1) and is_key_name(c2)):
        return False, 0.0, "No semantic similarity", ""

    core1, core2 = key_core(c1), key_core(c2)
    tt1, tt2 = tokenize(t1), tokenize(t2)

    if core1 and core2 and _set_eq(core1, core2):
        return True, 0.93, f"Same key entity ('{c1}' <-> '{c2}')", "strong"
    # one side is a bare 'ID' / 'Code' of the table the other column points to
    if core1 and not core2 and _subset(core1, tt2):
        return True, 0.90, f"'{c1}' references table '{t2}' (key '{c2}')", "fuzzy"
    if core2 and not core1 and _subset(core2, tt1):
        return True, 0.90, f"'{c2}' references table '{t1}' (key '{c1}')", "fuzzy"
    # 'Job ID' (table Job Position) <-> 'Job Position ID': extra words must name the owner table
    if core1 and core2:
        if _subset(core1, core2):
            extra = _extra(core2, core1)
            if extra and _subset(extra, tt1):
                return True, 0.88, f"Compatible key semantics ('{c1}' in '{t1}' <-> '{c2}')", "fuzzy"
        if _subset(core2, core1):
            extra = _extra(core1, core2)
            if extra and _subset(extra, tt2):
                return True, 0.88, f"Compatible key semantics ('{c2}' in '{t2}' <-> '{c1}')", "fuzzy"
        # Role-playing / prefixed foreign key: e.g. Flights.[Origin Airport ID] -> Airports.[Airport ID]
        w1 = [_sing(w) for w in split_words(c1) if _sing(w) not in KEY_TOKENS]
        w2 = [_sing(w) for w in split_words(c2) if _sing(w) not in KEY_TOKENS]
        if w1 and len(w2) > len(w1) and all(_tok_eq(a, b) for a, b in zip(w1, w2[-len(w1):])) and _subset(set(w1), tt1):
            return True, 0.89, f"Role-playing key ('{c2}' references '{t1}'.[{c1}])", "fuzzy"
        if w2 and len(w1) > len(w2) and all(_tok_eq(a, b) for a, b in zip(w2, w1[-len(w2):])) and _subset(set(w2), tt2):
            return True, 0.89, f"Role-playing key ('{c1}' references '{t2}'.[{c2}])", "fuzzy"
    return False, 0.0, "No semantic similarity", ""


def check_semantic_match(t1_name: str, c1: str, t2_name: str, c2: str) -> Tuple[bool, float, str]:
    ok, score, reason, _ = _semantic(t1_name, c1, t2_name, c2)
    return ok, score, reason


def _owns_key(table: str, col: str) -> bool:
    """Column is the table's own identifier (Customers.[Customer ID], Job Position.[Job ID])."""
    core, tt = key_core(col), tokenize(table)
    return (not core) or _subset(core, tt)


# --------------------------------------------------------------------------
# Single-column relationship evaluation
# --------------------------------------------------------------------------
def _analyze_join_strategy(
    t1_name: str,
    t2_name: str,
    cardinality: str,
    one_side: str,
    many_side: str,
    ov: int,
    n_keys_1: int,
    n_keys_2: int,
    prof1: Dict[str, Any],
    prof2: Dict[str, Any],
) -> Dict[str, Any]:
    """Compare Tableau Logical Relationships (noodles) vs Physical Joins (Inner, Left, Right, Full Outer)."""
    cov1 = ov / max(n_keys_1, 1)
    cov2 = ov / max(n_keys_2, 1)
    unmatched_1 = max(0, n_keys_1 - ov)
    unmatched_2 = max(0, n_keys_2 - ov)

    if cardinality == "ONE-to-ONE":
        dir_card = "1:1"
    elif cardinality == "MANY-to-MANY":
        dir_card = "M:M"
    elif one_side == t1_name:
        dir_card = "1:M"
    else:
        dir_card = "M:1"

    has_m1 = any(c["is_measure"] for c in prof1["columns"].values())
    has_m2 = any(c["is_measure"] for c in prof2["columns"].values())
    both_measures = has_m1 and has_m2

    if cardinality == "MANY-to-MANY" or both_measures:
        rec = "Logical Relationship (Noodle)"
        reason = (
            "Use a Tableau Logical Relationship (noodle). A physical join (Inner/Left/Right/Full Outer) "
            "would duplicate rows across different grains and inflate measures."
        )
    elif unmatched_1 == 0 and unmatched_2 == 0:
        rec = "Logical Relationship (Noodle) — or Physical Inner Join"
        reason = (
            "100% key match on both tables. Logical Relationship (default) and Physical Inner/Left/Right/Full Outer "
            "joins match the exact same keys."
        )
    else:
        rec = "Logical Relationship (Noodle)"
        if many_side == t1_name and unmatched_1 == 0 and unmatched_2 > 0:
            left_note = f"Physical Left Join ({t1_name} -> {t2_name}) keeps all {t1_name} rows; Inner Join gives same matched rows; Right/Full Outer adds {unmatched_2} unmatched {t2_name} rows with NULLs."
        elif many_side == t2_name and unmatched_2 == 0 and unmatched_1 > 0:
            left_note = f"Physical Right Join ({t1_name} -> {t2_name}) or Left Join ({t2_name} -> {t1_name}) keeps all {t2_name} rows; Inner Join drops unmatched {t1_name} rows."
        else:
            left_note = (
                f"Physical Inner Join drops {unmatched_1} unmatched {t1_name} key(s) and {unmatched_2} unmatched {t2_name} key(s); "
                f"Left Join keeps all {t1_name}; Right Join keeps all {t2_name}; Full Outer keeps all from both."
            )
        reason = (
            "Use a Tableau Logical Relationship (noodle) to preserve unmatched rows automatically per sheet. "
            + left_note
        )

    optional_card = dir_card
    subset_note = ""
    if dir_card == "1:1" and (unmatched_1 > 0 or unmatched_2 > 0):
        optional_card = "1:0..1"
        if ov == min(n_keys_1, n_keys_2) and n_keys_1 != n_keys_2:
            small, large = (t1_name, t2_name) if n_keys_1 < n_keys_2 else (t2_name, t1_name)
            subset_note = (f"'{small}' holds {min(n_keys_1, n_keys_2):,} keys and every one exists in "
                           f"'{large}' ({max(n_keys_1, n_keys_2):,} keys): it is an optional extension / subset of "
                           f"'{large}', not a full 1:1 partner.")

    return {
        "Directional Cardinality": dir_card,
        "Optional Cardinality": optional_card,
        "Subset Note": subset_note,
        "Coverage A": round(cov1, 3),
        "Coverage B": round(cov2, 3),
        "Unmatched A": unmatched_1,
        "Unmatched B": unmatched_2,
        "Recommended Model": rec,
        "Join Comparison": reason,
    }


def evaluate_relationship(
    t1_name: str, c1: str, t2_name: str, c2: str,
    prof1: Dict[str, Any], prof2: Dict[str, Any],
    df1: Optional[pd.DataFrame] = None, df2: Optional[pd.DataFrame] = None,
    reject_log: Optional[List[Dict[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    p1, p2 = prof1["columns"][c1], prof2["columns"][c2]

    def reject(msg: str) -> None:
        if reject_log is not None:
            reject_log.append({"Table A": t1_name, "Field A": c1, "Table B": t2_name,
                               "Field B": c2, "reason": msg})
        return None

    # hard blocks: these can never be join keys
    if p1["is_measure"] or p2["is_measure"]:
        return None
    if "date" in (p1["dtype_kind"], p2["dtype_kind"]) or "boolean" in (p1["dtype_kind"], p2["dtype_kind"]):
        return None
    if p1["is_generic"] and p2["is_generic"]:
        return None
    if p1["distinct_count"] < 2 or p2["distinct_count"] < 2:
        return None

    is_sem, sem, sem_reason, strength = _semantic(t1_name, c1, t2_name, c2)
    if not is_sem:
        return None

    v1, v2 = p1["values_set"], p2["values_set"]
    if not v1 or not v2:
        return None
    ov = len(v1 & v2)
    if ov == 0:
        return reject("the two columns share no values")
    # Guard against two unrelated entities both using bare generic 'ID' / 'Key' auto-increment integers
    if is_key_name(c1) and is_key_name(c2) and not key_core(c1) and not key_core(c2):
        same_entity = bool(tokenize(t1_name) & tokenize(t2_name))
        if not same_entity:
            shared_vals = list(v1 & v2)[:50]
            seq_digits = sum(1 for v in shared_vals if str(v).isdigit())
            if shared_vals and seq_digits / len(shared_vals) >= 0.80:
                return reject(
                    f"both columns are generic '{c1}'/'{c2}' numeric IDs on different tables "
                    f"({t1_name} vs {t2_name}) and likely use independent numbering"
                )
    containment = ov / min(len(v1), len(v2))      # is the smaller key set inside the larger?
    u1, u2 = p1["is_unique"], p2["is_unique"]
    keyed = p1["is_key_name"] and p2["is_key_name"]

    if u1 and not u2:
        cardinality, one_side, many_side, one_col, many_col = "ONE-to-MANY", t1_name, t2_name, c1, c2
    elif u2 and not u1:
        cardinality, one_side, many_side, one_col, many_col = "ONE-to-MANY", t2_name, t1_name, c2, c1
    elif u1 and u2:
        cardinality, one_side, many_side, one_col, many_col = "ONE-to-ONE", "Both", "Both", c1, c2
    else:
        cardinality, one_side, many_side, one_col, many_col = "MANY-to-MANY", "Many", "Many", c1, c2

    # ---- cardinality specific safety rules ---------------------------------
    if ov < 2:
        return reject("fewer than 2 matching values")
    if cardinality == "MANY-to-MANY":
        if strength != "strong" or not keyed:
            return reject("both columns repeat values and are not clear ID columns (would be a false many-to-many)")
        if containment < 0.5:
            return reject(f"only {containment:.0%} of the smaller key set is found in the other table")
    elif cardinality == "ONE-to-ONE":
        if not keyed:
            return reject("unique non-ID columns with the same name are usually unrelated")
        if containment < 0.5:
            return reject(f"only {containment:.0%} of the smaller key set is found in the other table")
    else:  # ONE-to-MANY
        if keyed:
            if containment < 0.5:
                return reject(f"only {containment:.0%} of the smaller key set is found in the other table")
        else:
            one_p = p1 if one_col == c1 and one_side == t1_name else p2
            if strength != "strong" or containment < 0.9 or one_p["uniqueness_ratio"] < 0.99:
                return reject("descriptive (non-ID) column with weak overlap")

    # ---- confidence --------------------------------------------------------
    conf = sem * 0.35 + containment * 0.35
    conf += 0.15 if (u1 or u2) else 0.08
    conf += 0.10 if (p1["is_id_like"] or p2["is_id_like"]) else 0.0
    conf += 0.05 if (p1["null_rate"] < 0.02 and p2["null_rate"] < 0.02) else 0.0
    if not keyed:
        conf = min(conf, 0.84)          # joining on a descriptive column is never "High"
    conf = min(round(conf, 3), 1.0)
    level = "High" if conf >= 0.85 else ("Medium" if conf >= 0.60 else "Low")
    status = "Confirmed" if conf >= 0.70 else "Uncertain / Suggested (Needs Review)"

    reasons = [sem_reason]
    if cardinality == "ONE-to-MANY":
        reasons.append(f"{many_side}.[{many_col}] matches {one_side}.[{one_col}] (unique key); "
                       f"{containment:.0%} of the smaller key set is found in the other table.")
    elif cardinality == "ONE-to-ONE":
        reasons.append(f"Unique keys on both sides ({ov} matching records, {containment:.0%} containment).")
    else:
        reasons.append(f"Many-to-many on a shared ID with {ov} matching keys ({containment:.0%} containment).")

    join_info = _analyze_join_strategy(
        t1_name, t2_name, cardinality, one_side, many_side,
        ov, len(v1), len(v2), prof1, prof2,
    )

    # ---- real row-level coverage (distinct-key overlap alone hides lost rows) -------------
    warnings_list: List[str] = []
    m1 = m2 = None
    bad1 = bad2 = 0
    if df1 is not None and df2 is not None:
        m1, bad1 = _row_match_rate(df1, c1, v2, p1["is_multi_valued"])
        m2, bad2 = _row_match_rate(df2, c2, v1, p2["is_multi_valued"])
        for tbl, col, prof, rate, bad, n_rows in ((t1_name, c1, p1, m1, bad1, len(df1)), (t2_name, c2, p2, m2, bad2, len(df2))):
            if prof["is_multi_valued"]:
                msg = (f"{tbl}.[{col}] holds several IDs in one cell for {prof['multi_rows']:,} of {n_rows:,} rows "
                       f"({prof['multi_rate']:.1%}), e.g. '{prof['multi_example']}'. A direct relationship cannot "
                       f"match those rows, so they silently drop out. Split the column into a bridge table "
                       f"(one row per ID) and relate {tbl} -> Bridge -> the other table.")
                if bad:
                    msg += f" Also {bad:,} rows contain an ID that does not exist in the other table."
                warnings_list.append(msg)
            elif rate < 0.99 and (cardinality == "MANY-to-MANY"
                                  or (cardinality == "ONE-to-MANY" and tbl == many_side)):
                # optional 1:0..1 links (orders vs sessions) are expected to be partial, so only the
                # repeating side of a 1:M link is expected to match fully
                warnings_list.append(
                    f"{bad:,} of {n_rows:,} rows in {tbl}.[{col}] ({1 - rate:.1%}) have no matching key in the other table.")
    # how well the rows that SHOULD match really do (1.0 when unknown)
    fit = 1.0
    if m1 is not None and m2 is not None:
        if cardinality == "ONE-to-MANY":
            fit = m1 if many_side == t1_name else m2
        elif cardinality == "ONE-to-ONE":
            fit = m1 if len(v1) <= len(v2) else m2          # the smaller (subset) table must fit inside the larger
        else:
            fit = min(m1, m2)
    if p1["is_multi_valued"] or p2["is_multi_valued"]:
        join_info["Needs bridge table"] = True
    else:
        join_info["Needs bridge table"] = False

    # ---- ranking -----------------------------------------------------------
    owns = (cardinality == "ONE-to-MANY" and _owns_key(one_side, one_col)) or \
           (cardinality == "ONE-to-ONE" and (_owns_key(t1_name, c1) or _owns_key(t2_name, c2)))
    score = conf * 100.0 + (15 if (p1["is_id_like"] and p2["is_id_like"]) else 0) + (12 if owns else 0)
    tier = 2 if cardinality == "MANY-to-MANY" else (0 if keyed else 1)

    return {
        "Table A": t1_name, "Field A": c1, "Table B": t2_name, "Field B": c2,
        "is_composite": False, "Fields A": [c1], "Fields B": [c2],
        "Matching sample values": ov,
        "ONE side": one_side, "MANY side": many_side, "Cardinality": cardinality,
        **join_info,
        "Coverage": round(containment, 3), "Confidence": conf, "Confidence Level": level,
        "Key Uniqueness": f"{t1_name}.[{c1}]: {p1['uniqueness_ratio']:.1%}, {t2_name}.[{c2}]: {p2['uniqueness_ratio']:.1%}",
        "Null Rates": f"{t1_name}.[{c1}]: {p1['null_rate']:.1%}, {t2_name}.[{c2}]: {p2['null_rate']:.1%}",
        "Status": status,
        "Needs INT/STR cast": p1["dtype_kind"] != p2["dtype_kind"],
        "Initial assessment": f"{cardinality} ({status})",
        "Reason": " ".join(reasons),
        "Row Match A": m1, "Row Match B": m2, "Warnings": warnings_list,
        "_score": round(score, 2), "_tier": tier, "_fit": round(fit, 2),
        # size of the table that holds the repeating side: bigger = closer to the fact table
        "_child_rows": (prof1["total_rows"] if many_side == t1_name else prof2["total_rows"])
                       if cardinality == "ONE-to-MANY" else max(prof1["total_rows"], prof2["total_rows"]),
    }


# --------------------------------------------------------------------------
# Composite key relationships (e.g. Region + Segment)
# --------------------------------------------------------------------------
def _same_column(a: str, b: str) -> bool:
    na, nb = norm_str(a), norm_str(b)
    return na == nb or any(na in g and nb in g for g in KNOWN_ALIAS_FAMILIES)


def _composite_keys(df: pd.DataFrame, cols: List[str]) -> pd.Series:
    frame = pd.concat([norm_series(df[c]) for c in cols], axis=1).dropna()
    if frame.empty:
        return pd.Series([], dtype=str)
    key = frame.iloc[:, 0]
    for i in range(1, frame.shape[1]):
        key = key + "\x1f" + frame.iloc[:, i]
    return key


def detect_composite_relationships(
    t1_name: str, prof1: Dict[str, Any], df1: pd.DataFrame,
    t2_name: str, prof2: Dict[str, Any], df2: pd.DataFrame,
) -> List[Dict[str, Any]]:
    options = []
    if prof2["composite_pks"]:
        options.append((t2_name, prof2["composite_pks"], t1_name, df2, df1, prof1, prof2))
    if prof1["composite_pks"]:
        options.append((t1_name, prof1["composite_pks"], t2_name, df1, df2, prof2, prof1))

    found: List[Dict[str, Any]] = []
    for p_table, comps, c_table, p_df, c_df, c_prof, p_prof in options:
        for pair in comps:
            matched, used = [], set()
            for col in pair:
                m = next((cc for cc in c_df.columns
                          if cc not in used and _same_column(col, cc)
                          and not c_prof["columns"][cc]["is_measure"]
                          and c_prof["columns"][cc]["dtype_kind"] not in ("date", "boolean")), None)
                if m is None:
                    break
                used.add(m)
                matched.append((col, m))
            if len(matched) != len(pair):
                continue
            p_cols, c_cols = [m[0] for m in matched], [m[1] for m in matched]
            p_keys, c_keys = _composite_keys(p_df, p_cols), _composite_keys(c_df, c_cols)
            p_set, c_set = set(p_keys.unique()), set(c_keys.unique())
            ov = len(p_set & c_set)
            if ov < 2 or not p_set or not c_set:
                continue
            containment = ov / min(len(p_set), len(c_set))
            if containment < 0.6:
                continue
            c_unique = len(c_keys) == len(c_set)
            card = "ONE-to-ONE" if c_unique else "ONE-to-MANY"
            one_s = "Both" if c_unique else p_table
            many_s = "Both" if c_unique else c_table
            join_info = _analyze_join_strategy(
                c_table, p_table, card, one_s, many_s,
                ov, len(c_set), len(p_set), c_prof, p_prof,
            )
            conf = min(round(0.75 + containment * 0.20, 3), 1.0)
            fields_p = " & ".join(f"[{c}]" for c in p_cols)
            fields_c = " & ".join(f"[{c}]" for c in c_cols)
            found.append({
                "Table A": c_table, "Field A": ", ".join(c_cols),
                "Table B": p_table, "Field B": ", ".join(p_cols),
                "is_composite": True, "Fields A": c_cols, "Fields B": p_cols,
                "Matching sample values": ov,
                "ONE side": one_s,
                "MANY side": many_s,
                "Cardinality": card,
                **join_info,
                "Coverage": round(containment, 3), "Confidence": conf,
                "Confidence Level": "High" if conf >= 0.85 else ("Medium" if conf >= 0.60 else "Low"),
                "Key Uniqueness": f"{p_table}.[composite]: 100% unique",
                "Null Rates": "0.0%", "Status": "Confirmed", "Needs INT/STR cast": False,
                "Initial assessment": "Composite key relationship",
                "Reason": f"Composite key {fields_c} = {fields_p} ({ov} combinations match, {containment:.0%} containment).",
                "Row Match A": None, "Row Match B": None, "Warnings": [],
                "_score": round(conf * 110.0, 2), "_tier": 0, "_parent_size": len(p_set),
                "_child_rows": c_prof["total_rows"],
            })
    if len(found) > 1:      # same table pair found from both directions: keep the larger parent
        found.sort(key=lambda r: -r["_parent_size"])
        found = found[:1]
    return found


# --------------------------------------------------------------------------
# Union candidates (same schema, appended rows) - merged BEFORE profiling
# --------------------------------------------------------------------------
def _shares_primary_keys(d1: pd.DataFrame, d2: pd.DataFrame) -> bool:
    """True if a column that is unique in BOTH tables (an ID) holds mostly the same values in both.
    Appended tables (Orders 2019 / Orders 2020) have different IDs; a snapshot of the same records does not."""
    by_norm = {norm_str(c): c for c in d2.columns}
    for c1 in d1.columns:
        c2 = by_norm.get(norm_str(c1))
        if c2 is None or not is_key_name(c1):
            continue
        s1, s2 = d1[c1].dropna(), d2[c2].dropna()
        if len(s1) < 2 or len(s2) < 2 or not s1.is_unique or not s2.is_unique:
            continue
        v1, v2 = set(norm_series(s1)), set(norm_series(s2))
        if len(v1 & v2) / max(min(len(v1), len(v2)), 1) >= 0.5:
            return True
    return False


def detect_union_candidates(tables: Dict[str, pd.DataFrame]) -> Dict[str, str]:
    names = list(tables)
    raw: Dict[str, str] = {}
    for i in range(len(names)):
        n1 = names[i]
        cols1 = [norm_str(c) for c in tables[n1].columns]
        for j in range(i + 1, len(names)):
            n2 = names[j]
            cols2 = [norm_str(c) for c in tables[n2].columns]
            common = set(cols1) & set(cols2)
            if len(common) < 3:
                continue
            if len(common) / len(set(cols1)) < 0.9 or len(common) / len(set(cols2)) < 0.9:
                continue
            # evidence it is an append and not two different entities with similar columns
            share_name = bool(tokenize(n1) & tokenize(n2))
            same_order = cols1 == cols2
            if not (share_name or same_order):
                continue
            if _shares_primary_keys(tables[n1], tables[n2]):
                continue            # same keys in both = a subset/snapshot, appending would double-count rows
            smaller, larger = (n1, n2) if len(tables[n1]) <= len(tables[n2]) else (n2, n1)
            raw[smaller] = larger
    resolved: Dict[str, str] = {}
    for k, v in raw.items():          # follow chains (A->B->C  =>  A->C)
        seen = {k}
        while v in raw and v not in seen:
            seen.add(v)
            v = raw[v]
        resolved[k] = v
    return resolved


def apply_unions(tables: Dict[str, pd.DataFrame], union_candidates: Dict[str, str]) -> Dict[str, pd.DataFrame]:
    """Return tables with union members appended onto their target (members removed)."""
    if not union_candidates:
        return dict(tables)
    out = {n: d for n, d in tables.items() if n not in union_candidates}
    for target in set(union_candidates.values()):
        parts = [tables[target]] + [tables[m] for m, t in union_candidates.items() if t == target]
        norm_map = {norm_str(c): c for c in tables[target].columns}
        aligned = []
        for d in parts:
            d2 = d.rename(columns={c: norm_map.get(norm_str(c), c) for c in d.columns})
            aligned.append(d2.loc[:, ~d2.columns.duplicated()])
        out[target] = pd.concat(aligned, ignore_index=True, sort=False)
    return out


# --------------------------------------------------------------------------
# Main engine
# --------------------------------------------------------------------------
def detect_all_relationships(tables: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
    _ROW_CACHE.clear()
    try:
        return _detect_all_relationships(tables)
    finally:
        _ROW_CACHE.clear()            # free the normalised copies of big tables


def _detect_all_relationships(tables: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
    table_names = list(tables.keys())
    union_candidates = detect_union_candidates(tables)
    work = apply_unions(tables, union_candidates)
    work_names = list(work.keys())

    profiles = {n: profile_table(n, work[n]) for n in work_names}
    for m in union_candidates:                       # UI cards still want a profile for members
        profiles[m] = profile_table(m, tables[m])

    candidate_pairs: List[Dict[str, Any]] = []
    near_misses: List[Dict[str, str]] = []

    for i in range(len(work_names)):
        n1, df1, prof1 = work_names[i], work[work_names[i]], profiles[work_names[i]]
        for j in range(i + 1, len(work_names)):
            n2, df2, prof2 = work_names[j], work[work_names[j]], profiles[work_names[j]]

            singles: List[Dict[str, Any]] = []
            for c1 in df1.columns:
                for c2 in df2.columns:
                    r = evaluate_relationship(n1, c1, n2, c2, prof1, prof2, df1, df2, near_misses)
                    if r is not None:
                        singles.append(r)
            candidate_pairs.extend(singles)

            # composite keys only when no good single key links these two tables
            has_good_single = any(s["_tier"] == 0 and s["Confidence"] >= 0.70 and s["Cardinality"] != "MANY-to-MANY"
                                  for s in singles)
            if not has_good_single:
                candidate_pairs.extend(detect_composite_relationships(n1, prof1, df1, n2, prof2, df2))

    # Real parent->child keys first. Scores within ~3 points are treated as ties; then the edge whose
    # rows really match wins (a 661-row subset must hang on its parent, not on the fact table), then the
    # edge whose repeating side is the BIGGER table wins, so order_items->orders is chosen over the
    # tiny order_item_refunds->orders (a subset table must never become the bridge to its parent).
    candidate_pairs.sort(key=lambda p: (p["_tier"], -int(p["_score"] // 3), -p.get("_fit", 1.0),
                                        -p.get("_child_rows", 0), -p["_score"]))

    parent = {n: n for n in work_names}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    tree: List[Dict[str, Any]] = []
    alternative_links: List[Dict[str, Any]] = []
    chosen_table_pairs: Dict[frozenset, Dict[str, Any]] = {}
    for p in candidate_pairs:
        if p["Confidence"] < 0.50:
            continue
        pair_key = frozenset((p["Table A"], p["Table B"]))
        a, b = find(p["Table A"]), find(p["Table B"])
        if a != b:
            parent[a] = b
            tree.append(p)
            chosen_table_pairs[pair_key] = p
        elif p["Confidence"] >= 0.70 and p.get("_tier", 2) <= 1:
            if pair_key in chosen_table_pairs:
                alternative_links.append({
                    **p,
                    "Alt Kind": "Role-playing key",
                    "Alt Note": (
                        f"{p['Table A']}.[{p['Field A']}] = {p['Table B']}.[{p['Field B']}] is a second key "
                        f"between these tables. Drag a duplicate copy of the dimension table if filtering by both keys."
                    ),
                })
            else:
                alternative_links.append({
                    **p,
                    "Alt Kind": "Loop omitted",
                    "Alt Note": (
                        f"{p['Table A']}.[{p['Field A']}] = {p['Table B']}.[{p['Field B']}] "
                        f"({p['Confidence']:.0%}) was omitted so the Tableau model stays loop-free (DAG)."
                    ),
                })

    # Detect self-referencing / hierarchical columns inside a single table (e.g. Employee ID <-> Manager ID)
    self_joins: List[Dict[str, Any]] = []
    for n in work_names:
        cols_meta = profiles[n]["columns"]
        pks = [c for c in profiles[n].get("single_pks", []) if cols_meta[c]["is_key_name"]]
        if not pks:
            continue
        pk = pks[0]
        pk_vals = cols_meta[pk]["values_set"]
        if len(pk_vals) < 3:
            continue
        for c, cp in cols_meta.items():
            if c == pk or not cp["is_key_name"] or cp["is_unique"] or cp["is_measure"]:
                continue
            c_vals = cp["values_set"]
            if len(c_vals) < 2:
                continue
            ov_self = len(pk_vals & c_vals)
            if ov_self >= 2 and (ov_self / len(c_vals)) >= 0.70:
                self_joins.append({
                    "Table": n,
                    "PK": pk,
                    "FK": c,
                    "Overlap": ov_self,
                    "Note": (
                        f"{n}.[{c}] references {n}.[{pk}] ({ov_self:,} matching keys). "
                        "In Tableau, drag a second copy of this table to model parent/child levels without fanning."
                    ),
                })

    # bridge / junction tables: link >=2 parents, hold no measures and (almost) no attributes
    junction_tables: Dict[str, List[str]] = {}
    for n in work_names:
        parents = []
        for p in tree:
            if p.get("MANY side") == n:
                parents.append(p["Table A"] if p["Table B"] == n else p["Table B"])
        if len(parents) < 2:
            continue
        cols = profiles[n]["columns"]
        has_measure = any(c["is_measure"] for c in cols.values())
        attrs = [c for c in cols.values()
                 if not c["is_key_name"] and not c["is_measure"] and c["dtype_kind"] != "date"]
        if not has_measure and len(attrs) <= 2:
            junction_tables[n] = parents

    connected = set()
    for e in tree:
        connected.add(e["Table A"])
        connected.add(e["Table B"])

    # a subset snapshot (all its keys AND all its columns already exist in a bigger table)
    redundant_tables: Dict[str, str] = {}
    for e in tree:
        if e.get("Cardinality") != "ONE-to-ONE" or not e.get("Subset Note"):
            continue
        na, nb = e["Table A"], e["Table B"]
        ka = len(profiles[na]["columns"][e["Field A"]]["values_set"])
        kb = len(profiles[nb]["columns"][e["Field B"]]["values_set"])
        small, large = (na, nb) if ka < kb else (nb, na)
        cs = {norm_str(c) for c in work[small].columns}
        cl = {norm_str(c) for c in work[large].columns}
        if cs <= cl:
            redundant_tables[small] = large
            e["Redundant Note"] = (f"'{small}' has no columns that '{large}' lacks: it looks like a snapshot "
                                   f"subset. Leave it out unless its values differ from '{large}'.")

    disconnected: Dict[str, str] = {}
    for n in table_names:
        if n in union_candidates:
            t = union_candidates[n]
            disconnected[n] = (f"Union candidate: has the same columns as '{t}'. In Tableau, drag '{n}' "
                               f"below '{t}' to Union the rows, then relate the union to the other tables.")
        elif n not in connected:
            mine = [m for m in near_misses if m["Table A"] == n or m["Table B"] == n]
            weak = [p for p in candidate_pairs if p["Table A"] == n or p["Table B"] == n]
            if weak:
                b = weak[0]
                other = b["Table B"] if b["Table A"] == n else b["Table A"]
                disconnected[n] = (f"Uncertain link with '{other}' on [{b['Field A']}] = [{b['Field B']}] "
                                   f"(confidence {b['Confidence']:.0%}); not safe enough to add automatically. "
                                   f"Verify manually.")
            elif mine:
                b = mine[0]
                other = b["Table B"] if b["Table A"] == n else b["Table A"]
                disconnected[n] = (f"No safe relationship: closest candidate was '{other}' on "
                                   f"[{b['Field A']}] = [{b['Field B']}], rejected because {b['reason']}. "
                                   f"Link manually if you know they are related.")
            else:
                disconnected[n] = "No relationship detected: no candidate key has sufficient matching values with any table."

    return {
        "pairs": candidate_pairs, "tree": tree, "profiles": profiles,
        "union_candidates": union_candidates, "disconnected": disconnected,
        "connected_tables": connected, "junction_tables": junction_tables,
        "redundant_tables": redundant_tables,
        "alternative_links": alternative_links,
        "self_joins": self_joins,
        "rejected": near_misses,
    }


# --------------------------------------------------------------------------
# Guide text
# --------------------------------------------------------------------------
def _ordered_guide_steps(tree: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
    """Order relationships from the base/fact table outward so drag steps follow canvas order."""
    if not tree:
        return "", []
    many_counts: Dict[str, int] = {}
    degree: Dict[str, int] = {}
    for p in tree:
        a, b = p["Table A"], p["Table B"]
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
        m = p.get("MANY side")
        if m in (a, b):
            many_counts[m] = many_counts.get(m, 0) + 1
    root = max(degree.keys(), key=lambda t: (many_counts.get(t, 0), degree[t]))

    placed = {root}
    ordered: List[Dict[str, Any]] = []
    remaining = list(tree)
    while remaining:
        progressed = False
        next_rem = []
        for p in remaining:
            a, b = p["Table A"], p["Table B"]
            if a in placed and b not in placed:
                ordered.append({"parent": a, "child": b, "edge": p, "flipped": False})
                placed.add(b)
                progressed = True
            elif b in placed and a not in placed:
                ordered.append({"parent": b, "child": a, "edge": p, "flipped": True})
                placed.add(a)
                progressed = True
            else:
                next_rem.append(p)
        if not progressed:
            # Disconnected sub-component: start from first remaining edge
            p = next_rem.pop(0)
            a, b = p["Table A"], p["Table B"]
            ordered.append({"parent": a, "child": b, "edge": p, "flipped": False})
            placed.add(a)
            placed.add(b)
        remaining = next_rem
    return root, ordered


def generate_tableau_guide(tree: List[Dict[str, Any]], disconnected: Dict[str, str],
                           junction_tables: Optional[Dict[str, List[str]]] = None,
                           detailed: bool = False,
                           alternative_links: Optional[List[Dict[str, Any]]] = None,
                           self_joins: Optional[List[Dict[str, Any]]] = None) -> str:
    if not tree and not disconnected:
        return "Only one table loaded. No relationship needed."

    root, ordered = _ordered_guide_steps(tree)

    if not detailed:
        lines: List[str] = []
        if root:
            lines.append(f"Base table: {root}  (connect & drag this onto the canvas first)")
            lines.append("")
        for i, step in enumerate(ordered, 1):
            p = step["edge"]
            parent, child, flipped = step["parent"], step["child"], step["flipped"]
            if p.get("is_composite"):
                fa = p.get("Fields B", []) if flipped else p.get("Fields A", [])
                fb = p.get("Fields A", []) if flipped else p.get("Fields B", [])
                match_str = " & ".join(f"{parent}.[{ca}] = {child}.[{cb}]" for ca, cb in zip(fa, fb))
            else:
                ca = p.get("Field B", "") if flipped else p.get("Field A", "")
                cb = p.get("Field A", "") if flipped else p.get("Field B", "")
                match_str = f"{parent}.[{ca}] = {child}.[{cb}]"

            dcard = p.get("Directional Cardinality") or (
                "1:1" if p["Cardinality"] == "ONE-to-ONE" else ("M:M" if p["Cardinality"] == "MANY-to-MANY" else "1:M")
            )
            if flipped:
                dcard = "M:1" if dcard == "1:M" else ("1:M" if dcard == "M:1" else dcard)
            if dcard == "1:1" and p.get("Optional Cardinality"):
                dcard = p["Optional Cardinality"]

            notes = []
            if p.get("Status") != "Confirmed" and p.get("Confidence", 1.0) < 0.70:
                notes.append("Verify manually")
            if p.get("Needs INT/STR cast"):
                notes.append("Cast INT/STR if types differ")
            note_txt = f"  |  {'; '.join(notes)}" if notes else ""

            lines.append(f"{i}. Drag {child} next to {parent}")
            lines.append(f"   {match_str}  |  {dcard}  |  Logical (Noodle){note_txt}")
            for w in p.get("Warnings", []):
                lines.append(f"   ! {w}")
            if p.get("Subset Note"):
                lines.append(f"   Note: {p['Subset Note']}")
            if p.get("Redundant Note"):
                lines.append(f"   Note: {p['Redundant Note']}")

        if junction_tables:
            lines.append("")
            for jt, parents in junction_tables.items():
                lines.append(f"Bridge table: {jt} connects {', '.join(parents)}")

        if self_joins:
            lines.append("")
            for sj in self_joins[:4]:
                lines.append(f"Hierarchy / Self-join: {sj['Note']}")

        if alternative_links:
            lines.append("")
            for alt in alternative_links[:4]:
                lines.append(f"{alt['Alt Kind']}: {alt['Alt Note']}")

        if disconnected:
            lines.append("")
            for tbl, exp in disconnected.items():
                if exp.startswith("Union candidate:"):
                    # Keep concise union instruction
                    target = exp.split("'")[1] if "'" in exp else "main table"
                    lines.append(f"Union: Drag {tbl} below {target} to append rows")
                else:
                    lines.append(f"Disconnected: {tbl} (no matching key found)")
        return "\n".join(lines).strip()

    # Detailed mode
    lines = [
        "TABLEAU DATA MODEL - DETAILED RELATIONSHIP GUIDE",
        "Open Tableau > Data Source. Connect your first table, then drag each related table next to it.",
        "-" * 70,
    ]
    for i, p in enumerate(tree, 1):
        if p.get("is_composite"):
            clause = " AND ".join(f"{p['Table A']}.[{ca}] = {p['Table B']}.[{cb}]"
                                  for ca, cb in zip(p["Fields A"], p["Fields B"]))
            match_str = f"Match {clause}"
        else:
            match_str = f"Match {p['Table A']}.[{p['Field A']}] = {p['Table B']}.[{p['Field B']}]"

        card = p["Cardinality"]
        if p["ONE side"] not in ("Both", "Many"):
            card += f" (ONE side: {p['ONE side']})"

        lvl = p.get("Confidence Level", "High" if p.get("Confidence", 1.0) >= 0.85 else "Medium")
        pct = p.get("Confidence", 1.0)
        flag = (f"[Confirmed | Confidence: {lvl} ({pct:.0%})]" if p["Status"] == "Confirmed"
                else f"[Uncertain / Suggested - Requires Review | Confidence: {lvl} ({pct:.0%})]")
        line = (f"{i}. Drag {p['Table B']} next to {p['Table A']}.\n"
                f"   {match_str}\n"
                f"   Relationship: {card} | {flag}\n"
                f"   Key Uniqueness: {p.get('Key Uniqueness', '')} | Key containment: {p.get('Coverage', 1.0):.0%}\n"
                f"   Why: {p['Reason']}")
        if p.get("Recommended Model"):
            line += f"\n   Tableau Model: {p['Recommended Model']}"
        if p.get("Join Comparison"):
            line += f"\n   Logical vs Physical Join: {p['Join Comparison']}"
        if p.get("Needs INT/STR cast"):
            line += "\n   Note: Data types differ. Use relationship calculation (e.g. INT([Field]))."
        for w in p.get("Warnings", []):
            line += f"\n   WARNING: {w}"
        if p.get("Subset Note"):
            line += f"\n   Note: {p['Subset Note']}"
        if p.get("Redundant Note"):
            line += f"\n   Note: {p['Redundant Note']}"
        lines.append(line)
        lines.append("")

    if junction_tables:
        lines.append("-" * 70)
        lines.append("DETECTED BRIDGE / JUNCTION TABLES:")
        for jt, parents in junction_tables.items():
            lines.append(f"- {jt}: bridge table connecting: {', '.join(parents)}")
        lines.append("")

    if self_joins:
        lines.append("-" * 70)
        lines.append("HIERARCHY / SELF-REFERENCING COLUMNS:")
        for sj in self_joins:
            lines.append(f"- {sj['Note']}")
        lines.append("")

    if alternative_links:
        lines.append("-" * 70)
        lines.append("ALTERNATIVE / ROLE-PLAYING KEYS (NOT ADDED TO KEEP MODEL LOOP-FREE):")
        for alt in alternative_links:
            lines.append(f"- [{alt['Alt Kind']}] {alt['Alt Note']}")
        lines.append("")

    if disconnected:
        lines.append("-" * 70)
        lines.append("DISCONNECTED TABLES & NOTICES:")
        for tbl, exp in disconnected.items():
            lines.append(f"- {tbl}: {exp}")
        lines.append("")

    return "\n".join(lines)
