"""Generates deliberately messy sample datasets (run: python sample_data/generate_samples.py)."""
from pathlib import Path

import numpy as np
import pandas as pd

rng = np.random.default_rng(42)
here = Path(__file__).parent
products = {"Laptop": 950, "Smartphone": 700, "Tablet": 420, "Headphones": 120, "Monitor": 260, "Keyboard": 60, "Mouse": 30, "Webcam": 85}
regions = ["North", "South", "East", "West"]
n = 420
dates = pd.to_datetime("2024-01-01") + pd.to_timedelta(rng.integers(0, 366, n), unit="D")
month_boost = 1 + (dates.month - 1) * 0.06            # upward trend through the year
names = rng.choice(list(products), n, p=[.14, .2, .12, .14, .1, .1, .12, .08])
qty = np.maximum(1, (rng.poisson(3, n) * month_boost).round()).astype(int)
price = np.array([products[p] for p in names]) * rng.uniform(.95, 1.05, n).round(2)
df = pd.DataFrame({
    "OrderID": [f"ORD-{1000 + i}" for i in range(n)], "Date": dates.strftime("%Y-%m-%d"), "Product": names,
    "Region": rng.choice(regions, n), "Quantity": qty, "UnitPrice": price.round(2),
})
df["Revenue"] = (df.Quantity * df.UnitPrice).round(2)
df = df.sort_values("Date").reset_index(drop=True)

# --- inject real-world mess ---
df.loc[rng.choice(n, 15, replace=False), "Quantity"] = np.nan
df.loc[rng.choice(n, 10, replace=False), "Region"] = np.nan
df.loc[rng.choice(n, 6, replace=False), "Product"] = "  " + df.loc[0, "Product"] + " "   # stray whitespace
df = pd.concat([df, df.sample(12, random_state=1)], ignore_index=True)                    # duplicates

csv_df = df.copy()
csv_df["Revenue"] = csv_df["Revenue"].map(lambda v: "" if pd.isna(v) else f"${v:,.2f}")   # currency text
csv_df.to_csv(here / "sales_data.csv", index=False)

xl = df.copy()
xl["Date"] = pd.to_datetime(xl["Date"])
xl.to_excel(here / "sales_data.xlsx", index=False)
print("Created sales_data.csv and sales_data.xlsx with", len(df), "rows")
