# Third-party data and model notice

The MIT license covers EraseMap source code only. It does not relicense datasets,
pretrained weights, or generated artifacts obtained from third parties.

- Olivetti Faces is fetched through scikit-learn and is not redistributed here.
- Labeled Faces in the Wild is fetched from its upstream host and is not redistributed here.
- InsightFace model packages are downloaded from the upstream InsightFace release. Upstream
  pretrained-model licensing and non-commercial-research restrictions apply independently.
- MUFAC images and embeddings are deliberately excluded from Git. A reproducer must obtain the
  dataset under its own upstream authorization and build the local bundle.

Before any commercial, government, identity, or biometric deployment, the operator is responsible
for obtaining the necessary dataset, model, privacy, and biometric-processing permissions.

## Offline browser inference

EraSeMap redistributes three compressed artifacts from Microsoft's
[onnxruntime-web 1.31.1](https://www.npmjs.com/package/onnxruntime-web/v/1.31.1).
The files under `src/erasemap/live_dashboard_assets/ort/` include Microsoft's MIT LICENSE,
ThirdPartyNotices.txt and runtime.json with the npm integrity string and uncompressed digests.
All three runtime files are from that single release.

The two ONNX graphs in `population_onnx/` contain fitted parameters of the project's ridge
regressions using World Bank World Development Indicators, [Population, total
(SP.POP.TOTL)](https://data.worldbank.org/indicator/SP.POP.TOTL), 2000–2024, for Kazakhstan,
Kyrgyzstan, Tajikistan, Turkmenistan and Uzbekistan. Growth rates and models are derived by
the EraSeMap project. The World Bank does not endorse these analyses.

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


## UCI Optical Recognition of Handwritten Digits

E. Alpaydin and C. Kaynak (1998), [OptDigits](https://doi.org/10.24432/C50P49),
UCI Machine Learning Repository, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The original archive in benchmark/optdigits.zip is unchanged. Derived response
tables use 64 features divided by 16, synthetic training blocks, and interpolated
inputs. No endorsement by the dataset providers is implied.

### Spoken Arabic Digit

M. Bedda and N. Hammami (2008), [Spoken Arabic Digit](https://doi.org/10.24432/C52C9Q),
UCI Machine Learning Repository, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The original archive in benchmark/spoken-arabic-digit.zip is unchanged. Derived
model responses use transformed speech features and artificial training blocks.
The authors and repository do not endorse this work.

### Free Spoken Digit Dataset (FSDD) v1.0.10

Zohar Jackson and contributors, [Free Spoken Digit Dataset](https://github.com/Jakobovski/free-spoken-digit-dataset/tree/v1.0.10)
at commit d6938f9bf1545aa66d8489fc9f1385a7abd64282. Credit and source details
are preserved in the unmodified archive benchmark/fsdd-v1.0.10.zip. The dataset
and accompanying derived FSDD evaluation data in benchmark/results/speaker-torch-v1.json.gz,
benchmark/results/paired-v1.json, src/erasemap/gap-torch-v1.json.gz
and benchmark/results/gap-v1.json are provided under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
Changes include per-recording spectral features, speaker-wise exclusions, synthetic
interpolations and model-response summaries. No endorsement is implied.

### Motion Capture Hand Postures

A. Gardner, R. Selmic, and J. Kanno (2014), [Motion Capture Hand Postures](https://doi.org/10.24432/C5TG86),
UCI Machine Learning Repository, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The original archive benchmark/hand-postures.zip is unchanged. The consensus
study uses 100 records per gesture per eligible user, sorted marker features,
participant-wise exclusions and artificial test points. Model responses in
src/erasemap/consensus-v1.json.gz, src/erasemap/consensus-grid-v1.json.gz and derived evaluations in benchmark/results
are provided with the same attribution. No endorsement is implied.

## MHEALTH derived features

O. Banos, R. Garcia, A. Saez (2014). [MHEALTH](https://doi.org/10.24432/C5TW22).
UCI Machine Learning Repository. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The derived table in `src/erasemap/mhealth-v1.csv.gz` uses acceleration only.
`scripts/prepare_mhealth.py` removes unlabeled samples, extracts non-overlapping
100-sample windows within activities, summarizes nine axes with three statistics,
applies tanh scaling and rounds to fixed-point integers. No endorsement is implied.

## EMG recovery example

N. Krilova, I. Kastalskiy, V. Kazantsev, V.A. Makarov and S. Lobov (2018).
[UCI EMG Data for Gestures](https://doi.org/10.24432/C5ZP5C), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
See the packaged EMG_NOTICE.md for feature preparation. For the repeated release
study only, divide the fixed-point inputs by four and round to nearest, ties to
even. Owners 1-8 train, owners 9-10 held out. No endorsement is implied.

## UCI chest motion, additional offline unlearning study

Casale, P., Pujol, O., & Radeva, P. (2012).
[Activity Recognition from Single Chest-Mounted Accelerometer](https://doi.org/10.24432/C56P5J).
UCI Machine Learning Repository. Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
EraSeMap derives 18 quantized features per 208-sample activity window, retaining 240 windows per
participant in `src/erasemap/chest-v1.csv.gz`. See `scripts/build_chest.py` and the transfer
protocol. Changes include selection, rescaling, rounding and compression. No endorsement is implied.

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
