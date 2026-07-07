"""Unit tests for storage parquet IO (atomic write contract)."""
import pandas as pd
import pytest

from src.globalfs.storage import read_parquet, write_parquet


def test_write_parquet_roundtrip_and_no_tmp_left(tmp_path):
    path = tmp_path / "facts" / "2023.parquet"
    df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    write_parquet(df, path)
    pd.testing.assert_frame_equal(read_parquet(path), df)
    # atomic write must not leave its temp file behind on success
    leftovers = [p for p in path.parent.iterdir() if p.name != path.name]
    assert leftovers == []


def test_write_parquet_failure_preserves_existing_file(tmp_path, monkeypatch):
    # _append_facts does read -> concat -> write to the SAME path; a crash
    # mid-write must never corrupt the accumulated facts file (a corrupt file
    # would make every later filing's read_parquet raise -> 'failed' records
    # marching toward quarantine while the data is already gone). write_parquet
    # must therefore write to a temp file and os.replace into place, exactly
    # like IngestState.save.
    path = tmp_path / "2023.parquet"
    original = pd.DataFrame({"a": [1, 2]})
    write_parquet(original, path)

    def _corrupting_to_parquet(self, target, *args, **kwargs):
        # simulate a hard kill mid-write: partial garbage lands at the target
        with open(target, "wb") as fh:
            fh.write(b"not a parquet file")
        raise OSError("killed mid-write")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", _corrupting_to_parquet)
    with pytest.raises(OSError):
        write_parquet(pd.DataFrame({"a": [3]}), path)
    # the pre-existing file must be intact and readable
    monkeypatch.undo()
    pd.testing.assert_frame_equal(read_parquet(path), original)
