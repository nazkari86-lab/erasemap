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

## Optional text replay data

The release archive contains hashes and numerical results only. The download command
retrieves the following upstream files to a user cache. Model weights, raw text, and
training artifacts are not distributed in this release.

* Google, [BERT uncased L-2 H-128 A-2](https://huggingface.co/google/bert_uncased_L-2_H-128_A-2/tree/30b0a37ccaaa32f332884b96992754e246e48c5f), Apache 2.0.
* Sentence Transformers, [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41), Apache 2.0.
* PolyAI, Casanueva et al., [BANKING77](https://huggingface.co/datasets/PolyAI/banking77/tree/1846984189f2bc0ac51c6fc3a600fa9e1714e0c6), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Local use includes selecting intents, reordering and tokenizing examples, withholding a continuation set, and removing training examples. No endorsement is implied.

[Apache 2.0 terms](https://www.apache.org/licenses/LICENSE-2.0) and [file manifest](benchmark/text_inputs.json).

## Full-parameter and retrieval studies

[Revision pins and SHA-256](benchmark/large_inputs.json) cover the following external inputs. The package does not redistribute the corresponding weights, cached embeddings or question sets.

* [Google BERT-Base uncased](https://huggingface.co/google-bert/bert-base-uncased), Apache 2.0. The experiment replaces the pretraining heads and fine-tunes a four-intent classifier.
* [BAAI BGE-Base-en-v1.5](https://huggingface.co/BAAI/bge-base-en-v1.5), MIT. Frozen encoder with normalized and quantized first-token vectors.
* [TOFU from Locus Lab](https://huggingface.co/datasets/locuslab/TOFU), MIT. The official partitions are used for a retrieval adaptation of the [original generative benchmark](https://arxiv.org/abs/2401.06121). Results should not be compared as generative benchmark scores.
* [Brendan McKay, Combinatorial Data, tournaments](https://users.cecs.anu.edu.au/~bdm/data/digraphs.html). Only hashes and aggregate or per-instance solution costs are included. The reproduction script fetches the original catalogues separately.
* [igraph](https://igraph.org/), [Z3](https://github.com/Z3Prover/z3), and [py_ecc](https://github.com/ethereum/py_ecc) are separately installed tools, not bundled dependencies. [drand](https://drand.love/) public pulses are preserved for deterministic verification.

## Image examples and billion-parameter model tests

Fashion-MNIST © 2017 Zalando SE. See [source data](https://github.com/zalandoresearch/fashion-mnist/tree/b2617bb6d3ffa2e429640350f613e3291e10b141/data/fashion) and the [MIT license](benchmark/vision16/LICENSE). We include class IDs and four grayscale examples enlarged by nearest-neighbor replication. No full image archives are bundled.

The tests use pinned revisions of [SmolLM2](https://huggingface.co/HuggingFaceTB/SmolLM2-1.7B), [Pythia](https://huggingface.co/EleutherAI/pythia-2.8b) and [SmolVLM](https://huggingface.co/HuggingFaceTB/SmolVLM-Instruct). The model cards list Apache-2.0. We distribute code, checksums and experiment reports. Weights are fetched separately when the extraction workflow runs.
