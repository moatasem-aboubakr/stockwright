# Experiment report: run `full-c9dffc8`

Config `preregistered-full` (hash `14e04fd06d78`), mode `full`, created 2026-12-07T16:01:32+00:00. Protocol: docs/experiments/PREREGISTRATION.md.

## Deviations from the pre-registration

| id | kind | prereg § | description | expected | observed |
|---|---|---|---|---|---|
| sku_class_counts | data | 2.2 | Syntetos-Boylan class counts of the selected SKUs at the first origin differ. | {'erratic': 836, 'intermittent': 173, 'lumpy': 1666, 'smooth': 100} | {'erratic': 821, 'intermittent': 162, 'lumpy': 1659, 'smooth': 97} |
| sku_filter_count | data | 2.2 | The SKU filter recomputed by the pipeline selects a different number of SKUs than the count computed at freeze time; the pipeline follows the library's recomputation. | 2,775 | 2,739 |
| calibration_normalising_scale | method | 6 | Conformal residuals are divided by a per-SKU normalising scale before pooling and offsets are multiplied back by it (D12). The scale is the mean absolute one-step naive error up to the origin with each step winsorised at 3x the median non-zero step (ml.calibration.normalising_scale), not the unwinsorised metric scale, so one wholesale-sized week cannot multiply a SKU's calibrated quantiles (D14; experiments/studies/calibration_scale). | per-level split conformal offsets in demand units | normalised conformal offsets, winsorised naive-error scale |
| copula_autocorrelation_shrinkage | method | 7 (D7, D13) | The Gaussian copula's lag-1 autocorrelation is the SKU's sample estimate before the origin multiplied by k / (k + 10), where k is the number of weeks with positive demand, instead of the plain sample estimate. It pulls rho towards 0 for intermittent SKUs, which narrows multi-week protection-demand distributions and lowers high-service order-up-to levels where the true rho is positive (decision replay, H1). | sample lag-1 autocorrelation (shrinkage 0) | shrunk by k / (k + 10) |
| gate_studentised_block_bootstrap | method | 8 (H4) | The gate uses a studentised moving-block bootstrap (bootstrap-t, Kunsch 1989; Gotze & Kunsch 1996) instead of a percentile bootstrap of the mean: the percentile version promoted equal challengers about 10% of the time at 8-12 origins against a nominal 2.5%. Looks are numbered from 1, so look 1 is tested at alpha_1 = 0.025 and the spent alphas sum to 0.05. | percentile moving-block bootstrap | studentised moving-block bootstrap (bootstrap-t) |
| selection_before_confirmation | method | 3 | Choices (calibration variant, champion) use development rows whose target week is at or before the first confirmation origin. Development origins forecast 8 weeks ahead, so their later targets are weeks the confirmation window scores; in the pre-registered calendar the choices would otherwise see 7 of the 11 confirmation target weeks (D15). | choices on development origins | choices on development origins, target weeks <= first confirmation origin |
| aa_arms_second_seed | unspecified_detail | 8 (H4) | A/A replays need two equally good arms on real losses. The second arm is LightGBM refit with seed 20261208 (constants.SEED + 1); arms are swapped per SKU at random in each replay (gate.aa_replay). The losses are the per-origin SKU SQL averaged over horizons under the selected calibration variant, on development and confirmation origins. | n/a | n/a |
| calibration_first_origin | unspecified_detail | 3 | The first origin has no eligible residual, so fitted calibration variants have no forecast there; the origin is in the warm-up and is never scored. | n/a | n/a |
| champion_selection_rule | unspecified_detail | 3, 8 | The champion is the ladder model with the lowest mean SQL on the selection window (development origins, target weeks up to the first confirmation origin) under the selected calibration variant, chosen per tenant for the decision replay and H2 (the product's behaviour, ADR-0004); H3's 'best model' is the champion pooled over tenants (D15, D17). | n/a | n/a |
| replay_timing | unspecified_detail | 7 | The replay installs each policy at the end of the first development origin with on-hand = ceil(S) from that origin's forecast, then simulates the 16 following weeks; the review at the end of week t uses the forecast made at origin t. The last week has no forecast of its own and repeats the previous level, which cannot change any outcome because its order arrives after the replay ends. | n/a | n/a |
| tracking_bin_scale | unspecified_detail | 6 | The tracking variant's 'bin scale' is the bin's mean absolute residual; the offset starts at the mondrian value and takes one pinball-gradient step per target week over the same window. | n/a | n/a |
| unit_cost_window | unspecified_detail | 2.3 | 'Median unit price before the first origin' is the median line unit price over order lines in weeks up to and including the first origin week (the last week observed at origin 1). | n/a | n/a |
| variant_selection_pooling | unspecified_detail | 6 | The calibration variant is chosen once for all models and tenants: per model, mean \|coverage - nominal\| over the 80/90/95/98% intervals on the selection window (development origins, target weeks up to the first confirmation origin), averaged over the ladder models with equal weight; ties broken by the same average of SQL (PREREGISTRATION D15, D17). | n/a | n/a |
| dm_hln_supplementary | analysis_addition | 9 | Diebold-Mariano tests with the Harvey-Leybourne-Newbold correction (per horizon, on the per-origin SKU-mean SQL difference of the best model and the baseline) are reported as a supplementary analysis, separately for development and confirmation origins. | n/a | n/a |
| gate_lineage_replay | analysis_addition | 8 (H4) | Besides the single-look A/A rate, a lineage replay applies looks k = 1, 2, ... on growing windows of origins and reports the share of replays promoted at any look (the family-wise rate the alpha spending bounds). | n/a | n/a |
| h5_rollback_out_of_scope | missing_output | 8 (H5) | The offline pipeline measures the ingest-fault and weekly-cycle parts of H5. The 60-second rollback after a coverage breach is not measured anywhere: breaches are detected only inside weekly-cycle jobs, so the delay depends on the cycle schedule (PREREGISTRATION D18). | n/a | n/a |
| lead_time_truncation_mean | parameter_note | 2.3 | Lead times are a discretised gamma truncated to 1-6 weeks and renormalised, so the effective mean of a long-tailed profile is below its nominal mean (see the prepare summary for the effective means). | n/a | n/a |
| lightgbm_num_threads | parameter_note | 4.1 (D4) | PREREGISTRATION D4 records num_threads = 1 for LightGBM; this run trains with more threads to fit the Kaggle session. Seed, deterministic = true and every pre-registered setting are unchanged, but LightGBM guarantees identical models only for the same thread count, so forecasts can differ from a single-thread fit at floating-point level. | 1 | {'lightgbm': 4, 'lightgbm_seed2': 4} |

## Data (§2)

| cleaning rule | rows removed |
|---|---|
| 1_letter_invoice_not_cancellation | 6 |
| 2_non_product_stock_code | 6,087 |
| 3_exact_duplicate | 34,222 |
| 4a_sale_removed_by_cancellation | 4,419 |
| 4b_cancellation_line | 17,914 |
| 5_non_positive_quantity_or_price | 5,927 |
| 7_partial_edge_week | 31,099 |

| quantity | observed | pre-registered |
|---|---|---|
| input rows | 1,067,371 | n/a |
| clean order lines | 967,697 | n/a |
| panel | 2009-12-07 .. 2011-11-28 | 2009-12-07 .. 2011-11-28 |
| closure weeks | 2009-12-28, 2010-12-27 | 2009-12-28, 2010-12-27 |
| SKUs passing the filter | 2,739 | 2,775 |
| SKUs used in this run | 2,739 | n/a |
| classes | {'erratic': 821, 'intermittent': 162, 'lumpy': 1659, 'smooth': 97} | {'erratic': 836, 'intermittent': 173, 'lumpy': 1666, 'smooth': 100} |
| SKUs per tenant | {'T0': 906, 'T1': 929, 'T2': 904} | n/a |

| tenant | profile | nominal mean (weeks) | CV | effective mean after truncation |
|---|---|---|---|---|
| T0 | domestic | 1.500 | 0.300 | 1.486 |
| T1 | mixed | 2.500 | 0.400 | 2.493 |
| T2 | import | 4.000 | 0.500 | 3.492 |

## Models and calibration (§4-§6, H3)

Calibration variant chosen on development origins:

| variant | mean |coverage - nominal| | mean SQL | models |
|---|---|---|---|
| global | 0.0111 | 0.5819 | 9 |
| mondrian | 0.0116 | 0.5769 | 9 |
| tracking | 0.0136 | 0.5771 | 9 |
| none | 0.4836 | 0.6870 | 9 |

Selected variant: **global**. Pooled champion (development SQL): **chronos2**; per tenant: {'T0': 'lightgbm', 'T1': 'chronos2', 'T2': 'lightgbm'}.

**Development origins** (global variant):

| model | sql | wql | scaled_crps | mase | wape | coverage_80 | coverage_95 |
|---|---|---|---|---|---|---|---|
| chronos2 | 0.5115 | 0.5656 | 0.4737 | 0.5921 | 0.6804 | 0.8258 | 0.9684 |
| chronos_bolt_small | 0.5295 | 0.5841 | 0.4904 | 0.6090 | 0.7021 | 0.8501 | 0.9629 |
| lightgbm | 0.5419 | 0.5872 | 0.5083 | 0.5969 | 0.6951 | 0.8840 | 0.9760 |
| lightgbm_seed2 (gate arm) | 0.5573 | 0.5886 | 0.5226 | 0.5966 | 0.6955 | 0.8839 | 0.9763 |
| tsb | 0.5736 | 0.6382 | 0.5338 | 0.6452 | 0.7401 | 0.7931 | 0.9491 |
| moving_average | 0.6154 | 0.6638 | 0.5725 | 0.6970 | 0.7724 | 0.7870 | 0.9438 |
| ets | 0.6285 | 0.7187 | 0.5841 | 0.7178 | 0.8381 | 0.7869 | 0.9441 |
| naive | 0.7222 | 0.8139 | 0.6712 | 0.7751 | 0.9060 | 0.7858 | 0.9428 |
| croston_sba | 0.8167 | 0.8695 | 0.7525 | 0.9574 | 1.0301 | 0.7825 | 0.9432 |
| seasonal_naive | 1.0277 | 1.2077 | 0.9536 | 1.1906 | 1.4204 | 0.7835 | 0.9391 |

**Confirmation origins** (global variant):

| model | sql | wql | scaled_crps | mase | wape | coverage_80 | coverage_95 |
|---|---|---|---|---|---|---|---|
| chronos2 | 0.6686 | 0.5435 | 0.6182 | 0.7849 | 0.6576 | 0.8419 | 0.9650 |
| lightgbm | 0.6988 | 0.5839 | 0.6470 | 0.8180 | 0.7014 | 0.8828 | 0.9691 |
| chronos_bolt_small | 0.7085 | 0.5783 | 0.6564 | 0.8193 | 0.6963 | 0.8489 | 0.9544 |
| lightgbm_seed2 (gate arm) | 0.7255 | 0.5890 | 0.6770 | 0.8186 | 0.7015 | 0.8813 | 0.9693 |
| tsb | 0.7776 | 0.6391 | 0.7255 | 0.8565 | 0.7255 | 0.7796 | 0.9375 |
| moving_average | 0.7829 | 0.6437 | 0.7304 | 0.8589 | 0.7314 | 0.7815 | 0.9400 |
| ets | 0.7963 | 0.6865 | 0.7411 | 0.8910 | 0.7833 | 0.7674 | 0.9359 |
| naive | 0.8979 | 0.7881 | 0.8362 | 0.9555 | 0.8638 | 0.7645 | 0.9338 |
| croston_sba | 1.0804 | 0.8429 | 0.9979 | 1.2498 | 0.9802 | 0.7498 | 0.9316 |
| seasonal_naive | 1.2916 | 1.0655 | 1.1948 | 1.4886 | 1.2613 | 0.7445 | 0.9324 |

H3: per-SKU SQL difference vs `seasonal_naive` on confirmation origins (mean, 95% bootstrap CI over SKUs):

| model | SQL - baseline |
|---|---|
| chronos2 | -0.6230 [-0.6650, -0.5824] |
| chronos_bolt_small | -0.5830 [-0.6250, -0.5426] |
| croston_sba | -0.2112 [-0.2617, -0.1618] |
| ets | -0.4953 [-0.5409, -0.4493] |
| lightgbm | -0.5928 [-0.6346, -0.5519] |
| moving_average | -0.5087 [-0.5514, -0.4654] |
| naive | -0.3937 [-0.4436, -0.3431] |
| tsb | -0.5140 [-0.5573, -0.4713] |

Skill score and win rate vs the baseline (confirmation):

| model | skill score | win rate | SKUs |
|---|---|---|---|
| chronos2 | 0.766 | 0.900 | 2,739 |
| chronos_bolt_small | 0.708 | 0.854 | 2,739 |
| croston_sba | 0.116 | 0.665 | 2,739 |
| ets | 0.538 | 0.797 | 2,739 |
| lightgbm | 0.793 | 0.878 | 2,739 |
| moving_average | 0.633 | 0.826 | 2,739 |
| naive | 0.565 | 0.689 | 2,739 |
| tsb | 0.602 | 0.809 | 2,739 |

Supplementary DM-HLN (best vs baseline, one-sided, confirmation):

| h | origins | status | statistic | p |
|---|---|---|---|---|
| 1 | 4 | ok | -7.564 | 0.002 |
| 2 | 4 | ok | -6.845 | 0.003 |
| 3 | 4 | too_few_origins | n/a | n/a |
| 4 | 4 | too_few_origins | n/a | n/a |
| 5 | 4 | too_few_origins | n/a | n/a |
| 6 | 4 | too_few_origins | n/a | n/a |
| 7 | 4 | too_few_origins | n/a | n/a |
| 8 | 4 | too_few_origins | n/a | n/a |

**H3 met** (confirmation: 95% bootstrap CI of mean per-SKU SQL(best) - SQL(baseline) below zero); best = `chronos2`.

Wilcoxon signed-rank, Holm-corrected (confirmation, all classes):

| model a | model b | n | median diff | p | p Holm | reject |
|---|---|---|---|---|---|---|
| chronos2 | chronos_bolt_small | 2,739 | -0.0056 | 0.0000 | 0.0000 | yes |
| chronos2 | croston_sba | 2,739 | -0.0918 | 0.0000 | 0.0000 | yes |
| chronos2 | ets | 2,739 | -0.0270 | 0.0000 | 0.0000 | yes |
| chronos2 | lightgbm | 2,739 | 0.0004 | 0.2394 | 0.2460 | no |
| chronos2 | moving_average | 2,739 | -0.0235 | 0.0000 | 0.0000 | yes |
| chronos2 | naive | 2,739 | -0.0456 | 0.0000 | 0.0000 | yes |
| chronos2 | seasonal_naive | 2,739 | -0.2735 | 0.0000 | 0.0000 | yes |
| chronos2 | tsb | 2,739 | -0.0241 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | croston_sba | 2,739 | -0.0819 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | ets | 2,739 | -0.0208 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | lightgbm | 2,739 | 0.0046 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | moving_average | 2,739 | -0.0159 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | naive | 2,739 | -0.0390 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | seasonal_naive | 2,739 | -0.2486 | 0.0000 | 0.0000 | yes |
| chronos_bolt_small | tsb | 2,739 | -0.0170 | 0.0000 | 0.0000 | yes |
| croston_sba | ets | 2,739 | 0.0400 | 0.0000 | 0.0000 | yes |
| croston_sba | lightgbm | 2,739 | 0.0999 | 0.0000 | 0.0000 | yes |
| croston_sba | moving_average | 2,739 | 0.0556 | 0.0000 | 0.0000 | yes |
| croston_sba | naive | 2,739 | 0.0153 | 0.0000 | 0.0000 | yes |
| croston_sba | seasonal_naive | 2,739 | -0.1572 | 0.0000 | 0.0000 | yes |
| croston_sba | tsb | 2,739 | 0.0615 | 0.0000 | 0.0000 | yes |
| ets | lightgbm | 2,739 | 0.0259 | 0.0000 | 0.0000 | yes |
| ets | moving_average | 2,739 | -0.0032 | 0.1230 | 0.2460 | no |
| ets | naive | 2,739 | -0.0185 | 0.0000 | 0.0000 | yes |
| ets | seasonal_naive | 2,739 | -0.2149 | 0.0000 | 0.0000 | yes |
| ets | tsb | 2,739 | 0.0000 | 0.0000 | 0.0000 | yes |
| lightgbm | moving_average | 2,739 | -0.0232 | 0.0000 | 0.0000 | yes |
| lightgbm | naive | 2,739 | -0.0434 | 0.0000 | 0.0000 | yes |
| lightgbm | seasonal_naive | 2,739 | -0.2680 | 0.0000 | 0.0000 | yes |
| lightgbm | tsb | 2,739 | -0.0248 | 0.0000 | 0.0000 | yes |
| moving_average | naive | 2,739 | -0.0142 | 0.0000 | 0.0000 | yes |
| moving_average | seasonal_naive | 2,739 | -0.2130 | 0.0000 | 0.0000 | yes |
| moving_average | tsb | 2,739 | 0.0023 | 0.0019 | 0.0058 | yes |
| naive | seasonal_naive | 2,739 | -0.1332 | 0.0000 | 0.0000 | yes |
| naive | tsb | 2,739 | 0.0181 | 0.0000 | 0.0000 | yes |
| seasonal_naive | tsb | 2,739 | 0.2255 | 0.0000 | 0.0000 | yes |

![coverage](figures/coverage.png)

## H2: calibration

| interval | nominal | coverage [95% CI] | within ±3 pp |
|---|---|---|---|
| 80 | 0.800 | 0.8736 [0.8671, 0.8799] | no |
| 95 | 0.950 | 0.9685 [0.9654, 0.9716] | yes |

Uncalibrated (`none`) coverage on confirmation origins:

| model | interval | coverage | miss (pp) |
|---|---|---|---|
| chronos2 | 80 | 0.805 | 0.544 |
| chronos2 | 95 | 0.969 | 1.856 |
| lightgbm | 80 | 0.883 | 8.279 |
| lightgbm | 95 | 0.967 | 1.675 |

**H2 not met** (confirmation coverage of the champion's 80% and 95% intervals within +-3 pp of nominal).

![pit](figures/pit.png)

## H1: decisions at matched inventory (§7)

| tenant | champion | N | rule on-hand | rule fill | policy fill | difference | 95% CI | resamples in range |
|---|---|---|---|---|---|---|---|---|
| T0 | lightgbm | 2.0000 | 17.1262 | 0.5610 | 0.5839 | 0.0229 | [0.0105, 0.0353] | 9,991 |
| T0 | lightgbm | 3.0000 | 34.6085 | 0.7108 | 0.7170 | 0.0062 | [-0.0062, 0.0190] | 10,000 |
| T0 | lightgbm | 4.0000 | 56.1647 | 0.8036 | 0.7957 | -0.0079 | [-0.0193, 0.0040] | 10,000 |
| T0 | lightgbm | 6.0000 | 107.1318 | 0.8906 | 0.8803 | -0.0103 | [-0.0235, 0.0024] | 10,000 |
| T0 | lightgbm | 8.0000 | 162.3518 | 0.9240 | 0.9211 | -0.0030 | [-0.0166, 0.0100] | 10,000 |
| T1 | chronos2 | 2.0000 | 13.7239 | 0.4549 | n/a | n/a | [n/a, n/a] | 0 |
| T1 | chronos2 | 3.0000 | 26.1412 | 0.6031 | n/a | n/a | [n/a, n/a] | 3,214 |
| T1 | chronos2 | 4.0000 | 41.4538 | 0.7090 | 0.7253 | 0.0163 | [-0.0026, 0.0381] | 10,000 |
| T1 | chronos2 | 6.0000 | 78.8199 | 0.8284 | 0.8474 | 0.0190 | [-0.0016, 0.0371] | 10,000 |
| T1 | chronos2 | 8.0000 | 120.6539 | 0.8843 | 0.8874 | 0.0031 | [-0.0146, 0.0220] | 10,000 |
| T2 | lightgbm | 2.0000 | 10.9407 | 0.3811 | n/a | n/a | [n/a, n/a] | 0 |
| T2 | lightgbm | 3.0000 | 21.7031 | 0.5103 | n/a | n/a | [n/a, n/a] | 1,365 |
| T2 | lightgbm | 4.0000 | 35.1907 | 0.6089 | 0.6208 | 0.0119 | [-0.0080, 0.0324] | 10,000 |
| T2 | lightgbm | 6.0000 | 68.6166 | 0.7460 | 0.7541 | 0.0081 | [-0.0082, 0.0247] | 10,000 |
| T2 | lightgbm | 8.0000 | 108.1753 | 0.8167 | 0.8182 | 0.0015 | [-0.0182, 0.0215] | 10,000 |

**H1 not met** (per tenant: fill rate of the calibrated policy at the N=4 rule's average inventory minus the rule's fill rate, 95% percentile bootstrap CI over SKUs above zero). Per tenant: T0: not met, T1: not met, T2: not met

![frontiers](figures/frontiers.png)

## H4: promotion gate

| group | origins | SKUs | A/A promotions (look 1) | CP upper (two-sided 95%, D8) | CP upper (one-sided 95%) | lineage any-look rate | power 5% | power 10% |
|---|---|---|---|---|---|---|---|---|
| T0 | 16 | 906 | 25/500 | 0.0729 | 0.0691 | 0.0060 | 1.0000 | 1.0000 |
| T1 | 16 | 929 | 72/500 | 0.1779 | 0.1724 | 0.0060 | 0.8200 | 0.9640 |
| T2 | 16 | 904 | 37/500 | 0.1006 | 0.0962 | 0.0100 | 1.0000 | 1.0000 |
| all | 16 | 2,739 | 75/500 | 0.1844 | 0.1788 | 0.0020 | 0.9740 | 1.0000 |

**H4 not met** (A/A promotion rate <= 0.05 over >= 500 replays per group).

## H5: operations

| fault | caught trials | trials | rows injected | rows caught | files rejected | collateral rows (beyond the clean upload) |
|---|---|---|---|---|---|---|
| duplicated_invoices | 20 | 20 | 3,443 | 3,443 | 0 | 0 |
| negative_quantity_burst | 20 | 20 | 659,700 | 659,700 | 0 | 470 |
| schema_drift | 20 | 20 | 0 | 0 | 20 | 0 |
| shifted_date_column | 20 | 20 | 1,000 | 1,000 | 0 | 712 |
| unit_x1000_batch | 20 | 20 | 1,000 | 1,000 | 0 | 2 |

Clean upload: 131,940 rows, 368 quarantined.

Weekly cycle (tenant T1, tsb, 929 SKUs): load 0.05s, fit 0.01s, predict 0.68s, calibrate 0.02s, order_up_to 0.49s, propose_orders 0.00s, total 1.25s; peak RSS 986 MiB; CPUs 10, load [3.58, 4.12, 4.4].

Rollback: not_evaluated_here (not measured: a breach is detected only inside a weekly-cycle job, so its delay is set by the cycle schedule; product tests check that rollback happens, not its latency).

**H5 ingest part met** (100% of injected faults quarantined (every injected row) or the file rejected).

## Runtime, hardware and load

| stage | status | wall s | CPUs | load start | load end | peak RSS MiB | host |
|---|---|---|---|---|---|---|---|
| prepare | complete | 1.0 | 10 | [3.73, 3.21, 3.66] | [3.73, 3.21, 3.66] | 852.2 | arm64 |
| forecasts | complete | 2060.8 | 10 | [3.58, 3.28, 3.66] | [5.23, 4.67, 4.63] | 1471.6 | arm64 |
| calibration | complete | 78.8 | 10 | [5.23, 4.67, 4.63] | [3.8, 4.3, 4.49] | 2890.2 | arm64 |
| scoring | complete | 16.2 | 10 | [3.8, 4.3, 4.49] | [3.7, 4.25, 4.47] | 3486.1 | arm64 |
| decisions | complete | 29.5 | 10 | [3.7, 4.25, 4.47] | [3.32, 4.1, 4.41] | 3486.1 | arm64 |
| gate | complete | 9.0 | 10 | [3.32, 4.1, 4.41] | [4.14, 4.24, 4.45] | 3486.1 | arm64 |
| ops | complete | 17.1 | 10 | [4.14, 4.24, 4.45] | [3.58, 4.12, 4.4] | 3486.1 | arm64 |

Forecast timing per model (summed over tenants):

| model | fit s | predict s | wall s | SKUs |
|---|---|---|---|---|
| chronos2 | 2.03 | 97.18 | 100.78 | 2,739 |
| chronos_bolt_small | 0.41 | 22.52 | 24.52 | 2,739 |
| croston_sba | 0.28 | 3.10 | 4.93 | 2,739 |
| ets | 0.30 | 78.73 | 80.59 | 2,739 |
| lightgbm | 941.15 | 29.42 | 972.13 | 2,739 |
| lightgbm_seed2 | 870.46 | 24.72 | 896.83 | 2,739 |
| moving_average | 0.28 | 0.58 | 2.38 | 2,739 |
| naive | 0.28 | 0.54 | 2.35 | 2,739 |
| seasonal_naive | 0.28 | 0.62 | 2.44 | 2,739 |
| tsb | 0.30 | 1.07 | 2.90 | 2,739 |
