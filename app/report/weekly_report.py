from __future__ import annotations

from dataclasses import dataclass


@dataclass
class WeeklyReport:
    subject: str
    html_body: str


def build_weekly_report(week_label: str) -> WeeklyReport:
    subject = f"个人账单周报 - {week_label}"
    html = """
    <h2>个人账单周报</h2>
    <p>本模块为占位实现，后续补齐总支出、环比、类目Top5、异常消费与质量指标。</p>
    """
    return WeeklyReport(subject=subject, html_body=html)
