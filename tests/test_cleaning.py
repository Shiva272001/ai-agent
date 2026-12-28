import numpy as np
import pandas as pd

from app.tools.cleaning_tools import clean_dataframe


def messy():
    return pd.DataFrame({
        "Date": ["2024-01-05", "2024-02-10", "2024-02-10", "2024-03-15", "2024-03-20"],
        "Product": [" A ", "B", "B", "N/A", "A"],
        "Revenue": ["$1,200.50", "300", "300", "", "450"],
        "Qty": [1, 2, 2, None, 5],
    })


def test_duplicates_removed():
    df, rep = clean_dataframe(messy())
    assert rep["duplicates_removed"] == 1 and len(df) == 4


def test_currency_text_becomes_number():
    df, rep = clean_dataframe(messy())
    assert pd.api.types.is_numeric_dtype(df["Revenue"])
    assert df["Revenue"].max() == 1200.50
    assert any(t["column"] == "Revenue" and t["to"] == "number" for t in rep["type_changes"])


def test_dates_parsed_and_missing_filled():
    df, rep = clean_dataframe(messy())
    assert pd.api.types.is_datetime64_any_dtype(df["Date"])
    assert "Date" in rep["datetime_columns"]
    assert df["Product"].isna().sum() == 0 and "Unknown" in set(df["Product"])
    assert df["Qty"].isna().sum() == 0
    assert df["Product"].str.contains(" ").sum() == 0   # whitespace stripped


def test_leading_zero_codes_are_kept_as_text():
    df, _ = clean_dataframe(pd.DataFrame({"zip": ["00123", "00456", "01234"], "v": [1, 2, 3]}))
    assert df["zip"].tolist() == ["00123", "00456", "01234"]
