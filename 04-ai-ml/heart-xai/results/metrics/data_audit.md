# Data Audit Report
Total rows after deduplication: 918
Exact duplicates dropped: 2
Site confounding AUC (site → target): 0.7188

## Class balance per site
| site          |   n |   positive |   negative |   prevalence_pct |
|:--------------|----:|-----------:|-----------:|-----------------:|
| Cleveland     | 303 |        139 |        164 |             45.9 |
| Hungary       | 293 |        106 |        187 |             36.2 |
| Switzerland   | 123 |        115 |          8 |             93.5 |
| VA Long Beach | 199 |        148 |         51 |             74.4 |
| TOTAL         | 918 |        508 |        410 |             55.3 |

## Missingness (% missing per feature per site)
| site          |   n |   age |   sex |   cp |   trestbps |   chol |   fbs |   restecg |   thalach |   exang |   oldpeak |   slope |   ca |   thal |
|:--------------|----:|------:|------:|-----:|-----------:|-------:|------:|----------:|----------:|--------:|----------:|--------:|-----:|-------:|
| Cleveland     | 303 |     0 |     0 |    0 |        0   |    0   |   0   |       0   |       0   |     0   |       0   |     0   |  1.3 |    0.7 |
| Hungary       | 294 |     0 |     0 |    0 |        0.3 |    7.8 |   2.7 |       0.3 |       0.3 |     0.3 |       0   |    64.6 | 99   |   90.5 |
| Switzerland   | 123 |     0 |     0 |    0 |        1.6 |  100   |  61   |       0.8 |       0.8 |     0.8 |       4.9 |    13.8 | 95.9 |   42.3 |
| VA Long Beach | 200 |     0 |     0 |    0 |       28.5 |   28   |   3.5 |       0   |      26.5 |    26.5 |      28   |    51   | 99   |   83   |

## Impossible zeros replaced with NaN
| feature   | site          |   n_zeros_before |
|:----------|:--------------|-----------------:|
| chol      | Switzerland   |              123 |
| chol      | VA Long Beach |               49 |
| trestbps  | VA Long Beach |                1 |

## Validation
Schema issues: None
Site count issues: None
Overall pass: True


## Near-duplicate clusters
|   duplicate_cluster |   n_rows | sites         |
|--------------------:|---------:|:--------------|
|                   1 |        4 | ['Cleveland'] |
|                   2 |        9 | ['Cleveland'] |
|                   3 |        2 | ['Cleveland'] |
|                   4 |        3 | ['Cleveland'] |
|                   5 |        3 | ['Cleveland'] |
|                   6 |        3 | ['Cleveland'] |
|                   7 |        6 | ['Cleveland'] |
|                   8 |        2 | ['Cleveland'] |
|                   9 |        4 | ['Cleveland'] |
|                  10 |        2 | ['Cleveland'] |
|                  11 |        7 | ['Cleveland'] |
|                  12 |        2 | ['Cleveland'] |
|                  13 |        3 | ['Cleveland'] |
|                  14 |        3 | ['Cleveland'] |
|                  15 |        3 | ['Cleveland'] |
|                  16 |        2 | ['Cleveland'] |
|                  17 |        2 | ['Cleveland'] |
|                  18 |        3 | ['Cleveland'] |
|                  19 |        2 | ['Cleveland'] |
|                  20 |        3 | ['Cleveland'] |
|                  21 |        4 | ['Cleveland'] |
|                  22 |        2 | ['Cleveland'] |
|                  23 |        3 | ['Cleveland'] |
|                  24 |        3 | ['Cleveland'] |
|                  25 |        2 | ['Cleveland'] |
|                  26 |        2 | ['Cleveland'] |
|                  27 |        2 | ['Cleveland'] |
|                  28 |        2 | ['Cleveland'] |
|                  29 |        2 | ['Cleveland'] |
|                  30 |        4 | ['Cleveland'] |
|                  31 |        2 | ['Cleveland'] |
|                  32 |        2 | ['Cleveland'] |
|                  33 |        2 | ['Cleveland'] |
|                  34 |        2 | ['Cleveland'] |
|                  35 |        2 | ['Cleveland'] |

## Questions for human at G0
1. Are the impossible-zero counts above expected for each site?
2. Do the per-site prevalence rates match your prior knowledge?
3. If any near-duplicate clusters were found, do their members belong on the same split side?
4. The site AUC indicates how much site alone predicts the target — a high value (>0.6) means site confounding is present and LOHO results will partly reflect this.
