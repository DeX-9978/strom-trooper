"""normalize_unicode — fix mojibake/decomposed accents (ftfy + unidecode optional).

Params: columns (list[str], required), transliterate (bool, default False — when true,
non-ASCII characters are folded to ASCII via unidecode)
Confidence: medium — ftfy fixes are conservative; transliteration changes names.
"""
from __future__ import annotations

import unicodedata

import pandas as pd

from app.ops.common import cells_changed_mask, finalize_stats

PARAM_SCHEMA = {
    "columns": {"type": "columns", "required": True, "help": "Columns to normalize"},
    "transliterate": {"type": "boolean", "default": False, "help": "Fold non-ASCII to ASCII"},
}


def apply(df: pd.DataFrame, params: dict) -> tuple[pd.DataFrame, dict]:
    columns = params["columns"]
    transliterate = params.get("transliterate", False)
    out = df.copy()
    changed = 0
    for col in columns:
        before = out[col]
        s = before.fillna("").astype("string")
        s = s.map(lambda v: unicodedata.normalize("NFC", v) if v else v)
        try:
            import ftfy

            s = s.map(lambda v: ftfy.fix_text(v) if v else v)
        except ImportError:  # pragma: no cover - ftfy is a declared dependency
            pass
        if transliterate:
            try:
                from unidecode import unidecode

                s = s.map(lambda v: unidecode(v) if v else v)
            except ImportError:  # pragma: no cover
                pass
        after = s.replace("", pd.NA).astype("string")
        changed += int(cells_changed_mask(before, after).sum())
        out[col] = after
    return out, finalize_stats(df, out, changed)
