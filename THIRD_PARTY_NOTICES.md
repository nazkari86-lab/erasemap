# Data and fonts

## HAR fixture

UCI Human Activity Recognition Using Smartphones (2012)
=======================================================

Jorge Reyes-Ortiz, Davide Anguita, Alessandro Ghio, Luca Oneto and Xavier Parra.
UCI Machine Learning Repository. https://doi.org/10.24432/C54S4K
Dataset and derived data under CC BY 4.0, https://creativecommons.org/licenses/by/4.0/

EraSeMap redistributes a transformed subset in har_v1.csv.gz. We selected 18 of 561
features, rounded to four decimal places, scaled to integers and repacked the records
with split, participant and activity IDs. The continuation experiment reserves one
training participant for later updates. No endorsement by the authors is implied.


## Sparse recommendation experiments

* Clickstream Data for Online Shopping (2019), UCI Machine Learning Repository,
  [original](https://doi.org/10.24432/C5QK7X).
* Chen, D. (2015), Online Retail, UCI Machine Learning Repository,
  [original](https://doi.org/10.24432/C5BW33).

Both are [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The files
`basket-click.csv.gz` and `basket-retail.csv.gz` under src/erasemap were transformed
by scripts/build_baskets.py. Each includes 2,048 derived item pairs, with reassigned
session or customer numbers and item codes hashed into 4,096 buckets. We kept up to
four distinct items per session or purchase and omitted cancelled or nonpositive sales,
missing owners, demographics, dates and descriptions. No endorsement implied.

The animated HTML presentation embeds Inter subsets. The SIL Open Font License is included inside the HTML.
