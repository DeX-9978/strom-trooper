# Data-Cleaning Knowledge Base

Injected into Revision Agent prompts (REQ-007). Recipes and pitfalls for common
data-cleaning tasks. The generated code must be a pure function of `df` and define `df_out`.

## Environment

The script runs in a sandbox with a preloaded `df` (pandas DataFrame, all columns string
dtype, empty cells are `NaN`). Available imports: `pandas`, `numpy`, `python-dateutil`,
`dateparser`, `rapidfuzz`, `ftfy`, `unidecode`, `regex`, `openpyxl`, `pyarrow`.
**No network, no filesystem access outside `/work` and `/out`, no subprocess.**

## Required contract

```python
import pandas as pd

# df is preloaded. Transform it, then:
df_out = df  # your result
stats = {"rows_in": len(df), "rows_out": len(df_out), "cells_changed": 0,
         "rows_removed": 0, "columns_dropped": 0}
```

`df_out` MUST exist. Row count must be equal or smaller. Column set must match the input
unless the step intentionally drops/splits/merges columns.

## Recipes

### Deduplication
```python
df_out = df.drop_duplicates(keep="first")
```
Exact-match only. For near-duplicates, prefer flagging with `rapidfuzz` scoring and human
review rather than silent removal.

### Null rows / null filling
```python
df_out = df.dropna(subset=["col"])            # remove rows null in col
df_out = df.copy(); df_out["col"] = df_out["col"].fillna("unknown")
```
Never fill numeric columns with strings like "N/A" — use a numeric sentinel or leave null.

### Date reformatting (RISK-007: ambiguity)
```python
parsed = pd.to_datetime(df["hire_date"], format="mixed", dayfirst=False, errors="coerce")
df_out = df.copy()
df_out["hire_date"] = parsed.dt.strftime("%Y-%m-%d")
```
- `03/04/2026` is ambiguous. If the source mixes US and EU conventions, do NOT guess:
  flag ambiguous rows in a helper column (`_date_ambiguous`) and let the human decide.
- `dateparser` handles multilingual/month-name input; `dateutil.parser.parse` handles
  most ISO and textual forms.
- Never silently convert `20240304` compact forms without confirming the format.

### Text standardization
```python
import ftfy
from unidecode import unidecode
s = df["name"].astype("string")
df_out = df.copy()
df_out["name"] = s.map(ftfy.fix_text).str.strip().str.replace(r"\s+", " ", regex=True)
```
- `ftfy.fix_text` repairs mojibake (`â€”` → `—`).
- `unidecode` transliterates (Müller → Muller) — only when the user asked for ASCII.
- Collapse internal whitespace with `.str.replace(r"\s+", " ", regex=True).str.strip()`.

### Value normalization (units, numeric coercion, vocabularies)
```python
# "114k" -> 114000, "$92,434" -> 92434, "64448 USD" -> 64448
cleaned = df["salary"].str.replace(r"[$,]|USD", "", regex=True).str.strip()
numeric = pd.to_numeric(
    cleaned.str.replace(r"(?i)^(-?\d+(?:\.\d+)?)\s?k$", lambda m: str(float(m.group(1)) * 1000),
                        regex=True),
    errors="coerce",
)
```
Map controlled vocabularies with an explicit dict; keep unmapped values and flag them
rather than nulling them.

### Row filtering
```python
mask = pd.to_numeric(df["salary"], errors="coerce").between(30000, 200000)
df_out = df[~mask]  # remove out-of-range rows — or better, flag them:
df_out["salary_outlier"] = (~mask).map({True: "true", False: "false"})
```

### Column drop / split / merge
```python
df_out = df.drop(columns=["notes"])
parts = df["full_name"].str.split(" ", n=1, expand=True)
df_out[["first_name", "last_name"]] = parts.astype("string")
df_out["label"] = df["city"].fillna("") + " / " + df["status"].fillna("")
```

### Flagging suspicious values
```python
import regex
suspicious = df["notes"].str.contains(r"contract ends", case=False, na=False)
df_out = df.copy()
df_out["notes_suspicious"] = suspicious.map({True: "true", False: "false"})
```

## Pitfalls

1. **Chained assignment** — always `df.copy()` before mutating; never `df["x"][i] = v`.
2. **dtype drift** — columns are string dtype; `pd.to_numeric`/`pd.to_datetime` produce
   typed intermediates. Convert back to string for `df_out` consistency.
3. **NaN is not ""** — after normalization, convert empty strings back to `pd.NA`.
4. **Ambiguous dates** — count and flag; never guess day/month order silently.
5. **Idempotency** — running the same step twice must not change the result further.
6. **Row-count invariant** — only remove rows when the step's semantics say to.
