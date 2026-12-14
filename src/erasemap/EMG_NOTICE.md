# EMG Data for Gestures

N. Krilova, I. Kastalskiy, V. Kazantsev, V.A. Makarov and S. Lobov (2018).
UCI Machine Learning Repository. https://doi.org/10.24432/C5ZP5C
Original and transformed data under CC BY 4.0, https://creativecommons.org/licenses/by/4.0/.

EraSeMap includes derived features in emg_v1.csv.gz. For each of 36 subjects
and both recordings, keep labels 1–6. Ignore unlabelled rows, gesture 7
and the final row missing its class in file 34/1. Use the central 1,000 samples
from each of two occurrences of each gesture per recording, partitioned into
five non-overlapping windows. In each window compute the mean absolute amplitude
and mean absolute first difference per sensor, plus the two channel means.
Multiply voltage readings by 100,000 and round before computing these measures.
Apply log1p(x) minus 1.5 and store as integers scaled by 10,000.
The conversion script is scripts/prepare_emg.py. No endorsement is implied.
