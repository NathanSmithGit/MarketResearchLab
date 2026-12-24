# Results: earnings-release tone and stock returns

Run on 2026-12-24, following the [design](earnings-tone-study.md) committed before any price
data was collected. Exact numbers are in [study/results.json](../study/results.json).

## Answer

**No sign that tone predicts returns after the release.** When a bank's release sounds one
standard deviation more positive than its last four, its shares return 0.04% *less* than
expected over trading days 2 to 21 (95% interval -0.38% to +0.30%, p = 0.81, 570 releases).

![Estimates for the main test, secondary windows and checks](../study/estimates.png)

| Test | Effect per s.d. | 95% interval | p | Releases |
|---|---|---|---|---|
| **Main: days 2 to 21** | **-0.04%** | **-0.38% to +0.30%** | **0.81** | **570** |
| Reaction: days 0 to 1 | +0.23% | +0.00% to +0.46% | 0.045 (0.09 adjusted) | 575 |
| Longer: days 2 to 60 | -0.30% | -0.96% to +0.35% | 0.36 (0.36 adjusted) | 566 |

"Adjusted" p-values are Holm-corrected for testing two secondary windows.

## Reading it

- **How small an effect could it see?** An effect of about 0.49% per standard deviation would
  have been found 80% of the time. The study argues against large effects. It can't rule
  out small ones.
- **The immediate reaction** leans the expected way: more positive releases, slightly
  higher returns on days 0 and 1. It isn't significant after adjustment, and tone moves with
  the earnings themselves, so it wouldn't show that wording matters.
- **The checks agree.** None of the seven variations is significant. The two halves of the
  period have opposite signs, which is what noise looks like.
- **Placebo:** 80% of 65 deliberately mismatched pairings gave an effect at least as large.
- **Out of sample:** predictions made from earlier quarters only have a rank correlation
  of +0.02 with actual returns (391 predictions, p = 0.74). There is nothing here to trade on.

## Is the null real, or a mistake?

These two checks were added after seeing the results.

- The main estimate, standard error and p-value were recomputed from the raw price files by
  separate code, and matched.
- The release days are right: the average abnormal move is 2.0% on day 0, against about 0.6% on
  a normal day, and is nearly back to normal by day 2.

![Average size of daily abnormal returns around the release](../study/moves.png)

The code was also tested on simulated returns. It recovers planted effects, and gives about
5% false alarms when there is none.

## Limits

- Nine large, heavily followed banks that all survived. Smaller companies may differ.
- Without analyst forecasts, the first two days' return stands in for the earnings surprise.
- Daily prices can't show what happens within the day.
- Tone comes from the first 1,500 words of the release, not the conference call.
- FinBERT may have been trained on text from the study period. It found nothing anyway.
- Canadian banks make up part of the Canadian fund used to measure them, which shrinks
  their abnormal returns slightly.

This is a research exercise, not investment advice.
