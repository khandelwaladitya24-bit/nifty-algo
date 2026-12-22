# Data quality report

| check | value |
|---|---|
| sessions | 900 |
| first_day | 2021-06-01 |
| last_day | 2024-11-11 |
| expected_minutes_per_session | 375 |
| sessions_complete | 900 |
| sessions_short | 0 |
| worst_session_minutes | 375 |
| duplicate_rows_in_file | 0 |
| max_gap_minutes | 1.0 |
| sessions_with_gap_over_2min | 0 |
| late_starts | 0 |
| early_ends | 0 |
| n_weekdays_without_data | 0 |
| looks_like_futures | n/a (synthetic) |

## Short sessions (half days, outages, missing data)

- none

## Weekdays with no data

Exchange holidays or gaps in your file. Check each against the NSE holiday circular; copy the real holidays into config/nse_holidays.csv and find the missing data for the rest.

- none
