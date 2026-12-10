"""One run at a time per store."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from opportunity_crew.controllers.run_controller import RunPaths, run_discovery, run_documents
from opportunity_crew.utils.run_lock import RunLock, RunLocked


def test_second_run_is_refused_until_the_first_ends(tmp_path: Path) -> None:
    path = tmp_path / "crew.sqlite.lock"
    with RunLock(path), pytest.raises(RunLocked, match="another run is in progress"):
        RunLock(path).acquire()
    assert not path.exists()
    with RunLock(path):  # free again
        pass


def test_lock_is_released_when_the_run_fails(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with pytest.raises(ZeroDivisionError), RunLock(path):
        1 / 0  # noqa: B018
    assert not path.exists()


def test_lock_left_by_a_crashed_run_is_taken_over(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    path.write_text("999999999 0\n")  # no such process
    with RunLock(path):
        assert path.read_text().split()[0] == str(os.getpid())
    path.write_text(f"{os.getpid()} 0\n")  # alive, but too old
    old = time.time() - 7 * 3600
    os.utime(path, (old, old))
    with RunLock(path):
        pass


def test_runs_refuse_to_start_while_locked(tmp_path: Path) -> None:
    paths = RunPaths.for_files(db=tmp_path / "crew.sqlite")
    with RunLock(paths.lock):
        with pytest.raises(RunLocked):
            run_discovery(paths, rules_only=True)
        with pytest.raises(RunLocked):
            run_documents(paths, rules_only=True)


def test_paths_for_a_store_elsewhere_keep_everything_next_to_it(tmp_path: Path) -> None:
    paths = RunPaths.for_files(db=tmp_path / "s" / "crew.sqlite")
    assert paths.cache == tmp_path / "s" / "cache.sqlite"
    assert paths.outputs == tmp_path / "s" / "outputs"
    assert paths.workbook == tmp_path / "s" / "exports" / "opportunity_crew.xlsx"
    assert paths.lock == tmp_path / "s" / "crew.sqlite.lock"
    assert RunPaths.for_files().db == RunPaths().db


def test_a_lock_being_written_is_not_taken_over(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    path.write_text("")  # another run created it and has not written its pid yet
    with pytest.raises(RunLocked):
        RunLock(path).acquire()
    old = time.time() - 120
    os.utime(path, (old, old))  # still empty after a minute: abandoned
    with RunLock(path):
        pass
