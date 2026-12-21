import json

from mrl.ingest import ixbrl

MAIN = """<?xml version='1.0' encoding='ASCII'?>
<html><body><ix:header><ix:resources>
<xbrli:context id="FY26"><xbrli:entity><xbrli:identifier>1</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-11-01</xbrli:startDate><xbrli:endDate>2026-10-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="AsOf26"><xbrli:entity><xbrli:identifier>1</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:instant>2026-10-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:context id="FY26_Seg"><xbrli:entity><xbrli:identifier>1</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="a:Axis">a:Member</xbrldi:explicitMember></xbrli:segment>
  </xbrli:entity><xbrli:period><xbrli:startDate>2025-11-01</xbrli:startDate><xbrli:endDate>2026-10-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:unit id="CAD"><xbrli:measure>iso4217:CAD</xbrli:measure></xbrli:unit>
<xbrli:unit id="CADps"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:CAD</xbrli:measure></xbrli:unitNumerator>
  <xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit>
</ix:resources></ix:header>
<ix:nonNumeric name="dei:DocumentFiscalYearFocus" contextRef="FY26">2026</ix:nonNumeric>
<ix:nonNumeric name="dei:DocumentFiscalPeriodFocus" contextRef="FY26">FY</ix:nonNumeric>
</body></html>"""

EXHIBIT = """<html><body>
<ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="FY26" unitRef="CAD" scale="6"
  format="ixt:num-dot-decimal">9,389</ix:nonFraction>
<ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="FY26" unitRef="CAD" scale="6"
  format="ixt:num-dot-decimal">9,389</ix:nonFraction>
<ix:nonFraction name="ifrs-full:ImpairmentLoss" contextRef="FY26" unitRef="CAD" scale="6"
  sign="-" format="ixt:num-dot-decimal">1,234</ix:nonFraction>
<ix:nonFraction name="ifrs-full:Assets" contextRef="AsOf26" unitRef="CAD" scale="9"
  format="ixt:num-dot-decimal">1,529.062</ix:nonFraction>
<ix:nonFraction name="ifrs-full:BasicEarningsLossPerShare" contextRef="FY26" unitRef="CADps"
  decimals="2" format="ixt:num-dot-decimal">12.74</ix:nonFraction>
<ix:nonFraction name="bmo:Writeoffs" contextRef="FY26" unitRef="CAD" format="ixt:fixed-zero">—</ix:nonFraction>
<ix:nonFraction name="ifrs-full:Revenue" contextRef="FY26_Seg" unitRef="CAD" scale="6"
  format="ixt:num-dot-decimal">5,000</ix:nonFraction>
</body></html>"""


def test_extract_filing_across_documents(tmp_path):
    # As in BMO's quarterly filings: contexts in one document, every figure in another.
    (tmp_path / "main.htm").write_text(MAIN, encoding="utf-8")
    (tmp_path / "ex99.htm").write_text(EXHIBIT, encoding="utf-8")
    (tmp_path / "metadata.json").write_text(json.dumps({
        "ticker": "BMO", "form": "40-F", "filing_date": "2026-12-02",
        "accession": "0001-26-000001", "documents": ["main.htm", "ex99.htm"]}))

    facts = {f.concept: f for f in ixbrl.extract_filing(tmp_path)}

    assert set(facts) == {"ProfitLoss", "ImpairmentLoss", "Assets",
                          "BasicEarningsLossPerShare", "Writeoffs"}  # segment fact skipped
    p = facts["ProfitLoss"]
    assert (p.value, p.unit, p.start, p.end, p.taxonomy) == (
        9_389_000_000, "CAD", "2025-11-01", "2026-10-31", "ifrs-full")
    assert (p.fiscal_year, p.fiscal_period, p.form, p.accession) == (
        2026, "FY", "40-F", "0001-26-000001")
    assert facts["ImpairmentLoss"].value == -1_234_000_000
    assert facts["Assets"].value == 1_529_062_000_000 and facts["Assets"].start == ""
    assert facts["BasicEarningsLossPerShare"].unit == "CAD/shares"
    assert facts["Writeoffs"].value == 0 and facts["Writeoffs"].taxonomy == "bmo"
    assert len(ixbrl.extract_filing(tmp_path)) == 5  # duplicate tag counted once


def test_filing_without_inline_xbrl(tmp_path):
    (tmp_path / "a.htm").write_text("<html><body>plain</body></html>")
    (tmp_path / "metadata.json").write_text(json.dumps({
        "ticker": "X", "form": "6-K", "filing_date": "2024-01-01", "accession": "A",
        "documents": ["a.htm"]}))
    assert ixbrl.extract_filing(tmp_path) == []
