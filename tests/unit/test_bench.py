from emberos.bench import PI4_MATRIX, accumulate_drops, check_bench_args, summarize
from emberos.player.base import DropCounter


def test_drop_counter_accumulates_across_resets() -> None:
    c = DropCounter()
    assert c.feed(None) == 0
    assert c.feed(5) == 5
    assert c.feed(9) == 9
    assert c.feed(2) == 11  # counter reset by a loop restart
    assert c.feed(2) == 11
    assert c.feed(None) == 11
    c.reset()
    assert c.feed(3) == 3


def test_summary_uses_accumulated_drops() -> None:
    raw = [(0.0, 5.0, 10), (1.0, 6.0, 25), (2.0, 0.5, 4), (3.0, 1.5, 19)]
    samples = [{"t": t, "pos": p, "vo_drops": d, "dec_drops": 0, "hwdec": "v4l2m2m"} for t, p, d in raw]
    accumulate_drops(samples)
    assert [s["vo_drops_total"] for s in samples] == [10, 25, 29, 44]
    sm = summarize({"samples": samples, "loops": [], "error": None})
    assert sm["vo_drops_during_run"] == 34
    assert sm["vo_drops_per_s"] == round(34 / 3, 2)
    assert sm["decoder_drops_during_run"] == 0


def test_bench_args_validation() -> None:
    assert check_bench_args(["--profile=fast", "--video-sync=display-resample"]) == []
    assert check_bench_args(["--profile=evil"])
    assert check_bench_args(["--input-ipc-server=/tmp/x"])
    assert check_bench_args(["rm -rf /"])


def test_matrix_names_unique_and_include_zero_copy() -> None:
    names = [v.name for v in PI4_MATRIX]
    assert len(names) == len(set(names))
    assert any(v.hwdec == "v4l2m2m" for v in PI4_MATRIX)
