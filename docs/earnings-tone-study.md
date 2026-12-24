# Study design: earnings-release tone and stock returns

Written and committed on 2026-12-24, before any price data was collected. Changes made
after returns were seen are listed under "Deviations" at the end.

## Question

When a bank's earnings release sounds more positive than its recent ones, do its shares
go on to outperform over the following month, beyond the immediate reaction?

**Primary hypothesis (two-sided, 5% level):** the coefficient on tone surprise is zero in
a regression of abnormal return over trading days +2 to +21.

If prices take in the release quickly, the honest expectation is no effect.

## Sample

- Nine banks: BMO, RY, TD, BNS, CM, JPM, BAC, C, WFC. New York listings, in US dollars.
- Quarterly earnings releases from January 2010 on. US: exhibit 99 press releases of 8-Ks
  under item 2.02. Canada: the results press release filed on form 6-K.
- US 10-Q filings are not used: they arrive weeks after the results are public.
- One release per bank per quarter. Pre-announcements, restatements and guidance updates
  are excluded. Exclusions are counted and listed.

These nine are large survivors, chosen because the project covers them. The result
describes these banks, not all stocks.

## Timing

Day 0 is the first trading day on which the market could react: the release's date if it
came out before the 16:00 New York close, otherwise the next trading day. EDGAR's
acceptance time gives an upper bound on the release time. Canadian banks often file hours after
publishing, so the date printed in the release is compared with it.

## Tone

- Text: the release's prose. Tables, forward-looking-statement and non-GAAP boilerplate, and
  contact details are removed.
- Primary measure: (positive - negative words) / all words, using the Loughran-McDonald
  finance word lists. A positive word within three words after a negation is not counted.
- Accounting terms that contain a listed word but carry no tone for a bank are masked before
  counting: credit loss(es), loan loss(es), provision/allowance for ... losses,
  total loss absorbing capacity, loss absorbing, non-performing, net charge-offs.
- **Tone surprise** = tone minus the mean of the same bank's previous four releases, divided by
  the sample standard deviation. A bank's first four releases only supply history.
- Check: the same construction with FinBERT (mean of positive minus negative probability per sentence).

## Returns

Daily dividend- and split-adjusted returns. Expected returns come from a factor model fitted on
trading days -250 to -21 (at least 150 days needed): S&P 500 (SPY) and US banks (KBE)
for US banks; SPY and Canadian equities (EWC) for Canadian banks. EWC
holds the Canadian banks, which slightly understates their abnormal returns.

Abnormal return is actual minus expected, summed over the window.

| Window | Days | Role |
|---|---|---|
| Drift | +2 to +21 | **Primary** |
| Reaction | 0 to +1 | Secondary |
| Long drift | +2 to +60 | Secondary |

Events without a complete window are dropped from that window's test.

## Model

`abnormal return = a_bank + b * tone surprise + c * reaction + error`

Bank fixed effects throughout. The reaction (days 0 to +1) stands in for the
earnings news itself, since analyst forecasts aren't available; it is left out when it is
the outcome. Standard errors are clustered by calendar quarter, because banks
report within days of each other, with a t distribution on (clusters - 1) degrees of freedom.

The two secondary windows are reported with Holm-adjusted p-values.

## Checks

Reported whatever they show, and not used to replace the primary result:

1. FinBERT tone in place of the word lists.
2. US and Canadian banks separately.
3. 2010-2017 and 2018 on separately.
4. Returns winsorised at 1% and 99%.
5. Without the masking of accounting terms.
6. Placebo: tone surprises shifted by whole quarters across all banks together. The actual
   coefficient is compared with the shifted ones.
7. Out of sample: from the sixth year on, fit on earlier quarters only and measure the rank
   correlation between predicted and actual drift.

## Power

The smallest effect the primary test could detect 80% of the time (about 2.8 standard
errors) is reported beside the estimate, so a null result can be read properly.

## Deviations

None yet.
