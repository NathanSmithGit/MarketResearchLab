from mrl.ingest import xbrl

FACTS = {
    "cik": 927971,
    "facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2024-10-31", "val": 1, "form": "40-F", "filed": "2024-12-04"}]}}},
        "ifrs-full": {
            "ProfitLoss": {"label": "Profit (loss)", "units": {"CAD": [
                # Original report, then repeated as a comparative a year later.
                {"start": "2022-11-01", "end": "2023-10-31", "val": 4400000000, "fy": 2023,
                 "fp": "FY", "form": "40-F", "filed": "2023-12-01", "accn": "A1"},
                {"start": "2022-11-01", "end": "2023-10-31", "val": 4400000000, "fy": 2024,
                 "fp": "FY", "form": "40-F", "filed": "2024-12-04", "accn": "A2"},
                # Not a report form: ignored.
                {"start": "2022-11-01", "end": "2023-10-31", "val": 1, "form": "S-8",
                 "filed": "2024-01-01"},
            ]}},
            "Assets": {"label": "Assets", "units": {"CAD": [
                {"end": "2024-10-31", "val": 1.4e12, "fy": 2024, "fp": "FY", "form": "40-F",
                 "filed": "2024-12-04", "accn": "A2", "frame": "CY2024Q3I"}]}},
        },
    },
}


def test_parse_dedupes_skips_dei_and_non_report_forms():
    facts = xbrl.parse_company_facts(FACTS, "bmo")
    assert {f.concept for f in facts} == {"ProfitLoss", "Assets"}
    profit = [f for f in facts if f.concept == "ProfitLoss"]
    assert len(profit) == 1 and profit[0].accession == "A1"  # as originally reported
    assets = next(f for f in facts if f.concept == "Assets")
    assert not assets.is_duration and assets.ticker == "BMO" and assets.unit == "CAD"


def test_csv_round_trip(tmp_path):
    facts = xbrl.parse_company_facts(FACTS, "BMO")
    path = xbrl.write_csv(facts, tmp_path / "BMO.csv")
    assert xbrl.read_csv(path) == facts
