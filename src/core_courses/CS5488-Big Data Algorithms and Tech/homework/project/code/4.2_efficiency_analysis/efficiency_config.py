"""Configuration for the NYC 311 efficiency analysis."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class EfficiencyConfig:
    """Parameters that affect the results and must be reproducible."""

    input_dir: Path
    output_dir: Path
    snapshot_date: date
    batch_size: int = 100_000
    min_group_size: int = 100
    quantiles: tuple[float, ...] = (0.5, 0.75, 0.9, 0.95)
    close_windows_days: tuple[int, ...] = (1, 7, 30)

    def validate(self) -> None:
        if self.batch_size <= 0:
            raise ValueError("batch_size must be greater than zero")

        if self.min_group_size < 1:
            raise ValueError("min_group_size must be at least one")

        if not self.quantiles:
            raise ValueError("at least one quantile is required")

        if any(not 0 <= value <= 1 for value in self.quantiles):
            raise ValueError("quantiles must be between 0 and 1")

        if any(value <= 0 for value in self.close_windows_days):
            raise ValueError("close windows must be positive")


@dataclass(frozen=True)
class GroupSpec:
    """A grouping definition used by efficiency or backlog summaries."""

    name: str
    columns: tuple[str, ...]
    output_filename: str


COMPLAINT_GROUP = GroupSpec(
    name="complaint_type",
    columns=("complaint_type",),
    output_filename="efficiency_by_complaint_type.csv",
)

DESCRIPTOR_GROUP = GroupSpec(
    name="complaint_descriptor",
    columns=("complaint_type", "descriptor"),
    output_filename="efficiency_by_descriptor.csv",
)

BOROUGH_GROUP = GroupSpec(
    name="borough",
    columns=("borough_clean",),
    output_filename="efficiency_by_borough.csv",
)

AGENCY_GROUP = GroupSpec(
    name="agency",
    columns=("agency", "agency_name"),
    output_filename="efficiency_by_agency.csv",
)

AGENCY_COMPLAINT_GROUP = GroupSpec(
    name="agency_complaint",
    columns=("agency", "agency_name", "complaint_type"),
    output_filename="efficiency_by_agency_and_complaint.csv",
)

BACKLOG_COMPLAINT_GROUP = GroupSpec(
    name="backlog_complaint_type",
    columns=("complaint_type",),
    output_filename="backlog_by_complaint_type.csv",
)

BACKLOG_BOROUGH_GROUP = GroupSpec(
    name="backlog_borough",
    columns=("borough_clean",),
    output_filename="backlog_by_borough.csv",
)

BACKLOG_AGENCY_GROUP = GroupSpec(
    name="backlog_agency",
    columns=("agency", "agency_name"),
    output_filename="backlog_by_agency.csv",
)

BACKLOG_MONTH_GROUP = GroupSpec(
    name="created_month",
    columns=("created_month",),
    output_filename="backlog_by_created_month.csv",
)


EFFICIENCY_GROUPS = (
    COMPLAINT_GROUP,
    DESCRIPTOR_GROUP,
    BOROUGH_GROUP,
    AGENCY_GROUP,
    AGENCY_COMPLAINT_GROUP,
)

BACKLOG_GROUPS = (
    BACKLOG_COMPLAINT_GROUP,
    BACKLOG_BOROUGH_GROUP,
    BACKLOG_AGENCY_GROUP,
    BACKLOG_MONTH_GROUP,
)


DURATION_BIN_EDGES_HOURS = (
    0.0,
    1.0,
    24.0,
    72.0,
    168.0,
    720.0,
    2_160.0,
    8_760.0,
    float("inf"),
)

DURATION_BIN_LABELS = (
    "0-1 hour",
    "1-24 hours",
    "1-3 days",
    "3-7 days",
    "7-30 days",
    "30-90 days",
    "90-365 days",
    "over 365 days",
)

BACKLOG_BIN_EDGES_DAYS = (
    0.0,
    7.0,
    30.0,
    90.0,
    365.0,
    float("inf"),
)

BACKLOG_BIN_LABELS = (
    "0-7 days",
    "8-30 days",
    "31-90 days",
    "91-365 days",
    "over 365 days",
)


REQUIRED_COLUMNS = (
    "unique_key",
    "complaint_type",
    "descriptor",
    "agency",
    "agency_name",
    "status",
    "created_date",
    "closed_date",
    "resolution_action_updated_date",
    "borough_clean",
    "year_month",
    "has_closed_date",
    "is_pending",
    "resolution_hours",
)
