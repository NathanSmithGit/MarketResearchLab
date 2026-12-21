"""The companies the lab covers by default.

The Canadian Big Five file with the SEC as foreign private issuers: annual
reports on form 40-F and quarterly results as exhibits to form 6-K. US banks
are included as a comparison group and file 10-K / 10-Q / 8-K.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    country: str

    @property
    def default_forms(self) -> tuple[str, ...]:
        return CANADIAN_FORMS if self.country == "CA" else US_FORMS


CANADIAN_FORMS = ("40-F", "6-K")
US_FORMS = ("10-K", "10-Q")

CANADIAN_BANKS = (
    Company("BMO", "Bank of Montreal", "CA"),
    Company("RY", "Royal Bank of Canada", "CA"),
    Company("TD", "Toronto-Dominion Bank", "CA"),
    Company("BNS", "Bank of Nova Scotia", "CA"),
    Company("CM", "Canadian Imperial Bank of Commerce", "CA"),
)

US_BANKS = (
    Company("JPM", "JPMorgan Chase & Co.", "US"),
    Company("BAC", "Bank of America Corp.", "US"),
    Company("C", "Citigroup Inc.", "US"),
    Company("WFC", "Wells Fargo & Co.", "US"),
)

ALL_COMPANIES = {c.ticker: c for c in CANADIAN_BANKS + US_BANKS}


def lookup(ticker: str) -> Company:
    """Return a known company, or a US-style default for any other ticker."""
    t = ticker.upper()
    return ALL_COMPANIES.get(t, Company(t, t, "US"))
