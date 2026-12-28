from pathlib import Path

from ..services.file_service import load_dataframe
from ..tools.cleaning_tools import clean_dataframe


def cleaning_node(state):
    df = load_dataframe(state["raw_path"])
    cleaned, rep = clean_dataframe(df)
    out = Path(state["storage_dir"]) / "cleaned" / f"run_{state['run_id']}.csv"
    cleaned.to_csv(out, index=False)
    msg = (f"{rep['rows_raw']:,} → {rep['rows_after']:,} rows; {rep['duplicates_removed']} duplicates, "
           f"{sum(rep['missing_before'].values())} missing values, {len(rep['type_changes'])} type fixes")
    return {"cleaned_path": str(out), "cleaning_report": rep, "_msg": msg}
