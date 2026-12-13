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
