"""Tracking number helpers for applications."""
from app.services.tracking import format_legacy_tracking, normalize_tracking_query


def test_format_legacy_tracking():
    assert format_legacy_tracking(42) == "PRT-000042"
    assert format_legacy_tracking(1) == "PRT-000001"


def test_normalize_tracking_query():
    assert normalize_tracking_query("  a7k2m9 ") == "PRT-A7K2M9"
    assert normalize_tracking_query("prt-a7k2m9") == "PRT-A7K2M9"
    assert normalize_tracking_query("PRT-A7K2M9") == "PRT-A7K2M9"
