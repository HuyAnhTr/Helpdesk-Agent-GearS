"""Cô lập trace sinh ra khi chạy các bài kiểm thử graph."""

import pytest

from src import audit


@pytest.fixture(autouse=True)
def runs_dir(tmp_path, monkeypatch):
    directory = tmp_path / "runs"
    monkeypatch.setattr(audit, "RUNS_DIR", directory)
    return directory
