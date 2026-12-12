from pathlib import Path

from experiments.run_external_cache_restore import load_workload, retained_oracle


def test_workload_keeps_publisher_order_and_models_restore_only_targets(tmp_path: Path) -> None:
    trace = tmp_path / "trace.csv"
    trace.write_text(
        "10,a,1,2,1,set,90\n"
        "11,b,1,3,1,set,60\n"
        "11,c,1,1,1,add,30\n"
        "12,a,1,4,1,set,30\n"
        "11,b,1,0,1,delete,0\n"
        "12,d,1,2,1,add,15\n",
        encoding="utf-8",
    )
    workload = load_workload(trace, offset=0, warmup=3, replay=3, targets=2)

    assert workload.deleted == {1, 2}
    assert workload.replayable_targets == {1}
    assert workload.native_final_targets == {1}
    assert [item.key for item in workload.replay] == [1, 2, 4]
    assert workload.timestamp_inversions == 1
    assert retained_oracle(workload, replay=False) != retained_oracle(workload, replay=True)
