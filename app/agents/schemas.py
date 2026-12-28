from typing import Literal, Optional

from pydantic import BaseModel, Field

OpName = Literal[
    "describe",
    "top_n",
    "bottom_n",
    "group_agg",
    "monthly_trend",
    "pct_share",
    "correlation",
    "distribution",
    "threshold_filter",
    "scale_metric",
    "outliers",
]
AggName = Literal["sum", "mean", "count", "median", "min", "max"]


class Operation(BaseModel):
    op: OpName
    group_by: Optional[str] = None
    metric: Optional[str] = None
    date_column: Optional[str] = None
    agg: AggName = "sum"
    n: int = Field(5, ge=1, le=50)
    threshold: Optional[float] = None
    operator: Literal["gt", "gte", "lt", "lte"] = "gt"
    multiplier: Optional[float] = None


class ChartSpec(BaseModel):
    source_op: int = Field(ge=0)
    kind: Literal["bar", "pie", "line", "heatmap", "histogram"]


class Plan(BaseModel):
    operations: list[Operation] = Field(min_length=1, max_length=12)
    charts: list[ChartSpec] = []
    visualize: bool = True
    generate_report: bool = True
    summary: str = ""


class ExtractedDataset(BaseModel):
    dataset_name: str = "Extracted Dataset"
    columns: list[str] = Field(default_factory=list)
    records: list[list] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    action: Literal[
        "extract",
        "add_records",
        "update_record",
        "add_column",
        "rename_column",
        "remove_record",
        "generate_excel",
        "analyze",
        "generate_pdf",
        "clarify",
    ] = "extract"
    analysis_prompt: Optional[str] = None
    assistant_reply: str = ""
