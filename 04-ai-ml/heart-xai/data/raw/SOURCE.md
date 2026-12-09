# Data Source

## Dataset
UCI Machine Learning Repository — Heart Disease Dataset  
Dataset ID: 45  
Authors: Janosi, Steinbrunn, Pfisterer, Detrano  
URL: https://archive.ics.uci.edu/static/public/45/heart+disease.zip  
Download date: 2026-09-28  

## Files used (processed subsets only)
| File | Site | Expected rows | SHA-256 |
|---|---|---|---|
| processed.cleveland.data | Cleveland | 303 | A74B7EFA387BC9D108D7D0115D831FE9B414B29AE7124F331B622B4EFA0427C8 |
| processed.hungarian.data | Hungary | 294 | D1AD108F785768CD3D7E82DC522E6F5A61EEA93CCCFB3A46EE8076F73FC3D796 |
| processed.switzerland.data | Switzerland | 123 | 834A405CCF5B66AB4056BB77794ADC8DF0B7125186454C0A1D002D33C6C3B314 |
| processed.va.data | VA Long Beach | 200 | E7C93D8D0D2ACDADFA4C5E8DE768E2191E7F618B952E29623F1F0D5949FF6B8F |

## Files NOT used
- cleveland.data, hungarian.data, switzerland.data, long-beach-va.data (raw, more features, not the standard processed form)
- reprocessed.hungarian.data (alternate version, not used)
- new.data (unknown provenance in this zip)

## Warning
Do NOT merge with the Kaggle-918 or IEEE-1190 repackagings. They contain the same patients and merging causes duplicate leakage. See rules/00_global_rules.md rule 7.
