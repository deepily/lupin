> Part 4 of 6 of the [Decision Proxy — Admin Guide](../proxy-admin-guide.md): trust feedback loop.

## 7. The Trust Feedback Loop

Ratification, and the SWE team's scoring of trust, were retired in v0.2.5.

**Who acts on earned trust**. The standalone decision proxy does, when `decision proxy earned trust enabled`
is `true`; it ships `false`. It loads the stored `swe` trust when it starts and records no outcomes of its own.

### How Circuit Breakers Protect Against Failures

A category's breaker **trips** in either of two cases. Below, `...` stands for `swe team trust proxy circuit breaker`:

- the rejection rate is above **15%** (`... error rate threshold`) with at least 10 decisions recorded;
- the average classification confidence of the last 20 decisions is below **0.30**, with at least 5 recorded (`... confidence collapse threshold`).

1. **`TRIPPED`**: the category is demoted **2 levels** (`... auto demotion levels`) and the gate defers every decision in it to you.
2. **COOLDOWN**: after the cooldown (`... recovery cooldown seconds`, shipped as 3600) the `defer` ends by itself, with no manual reset.
3. **Closed (OK)**: normal operation resumes. The level stays capped at the demoted level until new approvals earn it back.

**The demotion does not end with the cooldown.** The tracker remembers the demoted level and the success count at the
trip. It holds the category at or below that level until new successes earn it back.
The gap is the next level's threshold minus the demoted level's own. Successes before the trip count for nothing.
For the Beta and BLR models a demotion also lowers the success count, so `demote(k)` lands exactly k levels down.
The BLR model is reset. The level comes from the Beta counters until it has 30 decisions of its own (`BLR_MIN_OBSERVATIONS`).

This prevents runaway automation — if the proxy makes bad decisions, it stops acting and waits for human guidance.

### How Free-Text Answers Are Scored

A free-text prediction counts as a **match** when its cosine similarity to the actual answer is at least **0.75**.
The cut-off is the INI key `prediction engine open ended match threshold`, in `lupin-app.ini`.
Open-ended batch questions use the same key, applied to the average over their headers.
It is separate from `prediction engine open ended cbr threshold` (0.85), which only controls which past answers are retrieved.
Rick set 0.75 on 6 Nov 2026 from 133 hand-labelled pairs: precision 0.79 and recall 0.65, against recall 0.29 at the old 0.85.
A change applies to new scores only, after a server bounce. Rows already scored are not rescored.

### How a Yes/No Prediction Is Made

For a yes/no question the proxy looks up the most similar past questions and lets them vote. Each past answer counts 1.0. A thumbs-up answer counts more, and a thumbs-down answer counts against its value.

Answers are about 79% "yes" (527 of 664 answered rows, measured 5 Nov 2026). A plain majority said "no" too often and was right only 35% of the time. The proxy now predicts "no" only when the "no" tally beats the "yes" tally by at least a margin. Otherwise it predicts "yes".

| Setting (`lupin-app.ini`) | Default | Meaning |
|---|---|---|
| `prediction engine yes no no margin` | `1.35` | Lead the "no" tally needs over the "yes" tally. With the default 5 neighbours that is a lead of 2 or more. 1.35 is ln(527/137), the log-odds of the yes prior. `0` restores a plain majority. |

When the margin overturns a "no", the stored prediction carries `no_suppressed_by_prior: true` in its metadata. A "neither" answer still counts as "no" in the vote.
