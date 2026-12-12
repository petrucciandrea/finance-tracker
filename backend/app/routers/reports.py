"""
On-demand reports, as JSON for the printable page or as CSV for a spreadsheet
(`format=csv`). Nothing is stored; see `services/reports/`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models import User
from app.schemas import (
    FlatRateReport,
    FlatRateReportParams,
    NetWorthReport,
    NetWorthReportParams,
    ReportFormat,
    SummaryReport,
    SummaryReportParams,
    TransactionsReport,
    TransactionsReportParams,
)
from app.services.reports import flat_rate as flat_rate_report
from app.services.reports import net_worth as net_worth_report
from app.services.reports import summary as summary_report
from app.services.reports import transactions as transactions_report
from app.services.reports.csv_export import csv_response

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("/transactions", response_model=TransactionsReport)
def transactions(
    params: Annotated[TransactionsReportParams, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TransactionsReport | Response:
    report = transactions_report.build(db, current_user, params)
    if params.format == ReportFormat.csv:
        return csv_response(
            transactions_report.to_csv_bytes(report), transactions_report.filename(report)
        )
    return report


@router.get("/summary", response_model=SummaryReport)
def summary(
    params: Annotated[SummaryReportParams, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SummaryReport | Response:
    report = summary_report.build(db, current_user, params)
    if params.format == ReportFormat.csv:
        return csv_response(summary_report.to_csv_bytes(report), summary_report.filename(report))
    return report


@router.get("/net-worth", response_model=NetWorthReport)
def net_worth(
    params: Annotated[NetWorthReportParams, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> NetWorthReport | Response:
    report = net_worth_report.build(db, current_user, params)
    if params.format == ReportFormat.csv:
        return csv_response(
            net_worth_report.to_csv_bytes(report), net_worth_report.filename(report)
        )
    return report


@router.get("/flat-rate", response_model=FlatRateReport)
def flat_rate(
    params: Annotated[FlatRateReportParams, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FlatRateReport | Response:
    """Available whatever the work type, like the flat-rate API itself."""
    report = flat_rate_report.build(db, current_user, params)
    if params.format == ReportFormat.csv:
        return csv_response(
            flat_rate_report.to_csv_bytes(report), flat_rate_report.filename(report)
        )
    return report
