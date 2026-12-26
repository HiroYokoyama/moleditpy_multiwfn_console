import os
import sys
import time

import pytest

pytest.importorskip("PySide6")

from multiwfn_console.menu_parser import version_line  # noqa: E402
from multiwfn_console.runner import (  # noqa: E402
    LOG_NAME,
    Prober,
    Session,
    list_outputs,
    make_run_dir,
    safe_input_name,
)

FAKE = [
    sys.executable,
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_multiwfn.py"),
]


def wait(qapp, condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    assert condition()


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "水 molecule.xyz"
    path.write_text("1\n\nO 0 0 0\n", encoding="utf-8")
    return str(path)


@pytest.fixture
def probe(qapp, source):
    prober = Prober()
    results = {}
    prober.done.connect(results.__setitem__)

    def run(keys, parent=None, menus=(), timeout=15):
        token = "/".join(keys)
        prober.request(
            token, FAKE, source, keys, parent.text if parent else "", menus, timeout
        )
        wait(qapp, lambda: token in results)
        return results.pop(token)

    yield run
    prober.cancel()


def test_probe_outcomes(probe):
    root = probe([])
    assert root.status == "menu"
    assert version_line(root.text).startswith("Version 0.1")
    menus = [root.menu]
    assert probe(["2"], root, menus).menu.title == "Surface tools"
    assert probe(["0"], root, menus).status == "returned"
    assert probe(["1"], root, menus).status == "input"
    blocked = probe(["7"], root, menus)
    assert (blocked.status, "orbitals" in blocked.detail) == ("unavailable", True)
    assert probe(["5"], root, menus).status == "crash"
    assert probe(["6"], root, menus, timeout=1).status == "timeout"
    assert probe(["2"], root, menus).status == "menu"  # still usable afterwards


def test_probe_missing_program(qapp, source):
    prober, seen = Prober(), []
    prober.done.connect(lambda token, result: seen.append((token, result.status)))
    prober.request("a", [source + ".none"], source, [])
    prober.request("b", FAKE, source, [])
    wait(qapp, lambda: len(seen) == 2)
    assert seen == [("a", "crash"), ("b", "menu")]


@pytest.fixture
def session(qapp, source, tmp_path):
    made = []

    def start(steps):
        run = Session(FAKE, source, make_run_dir(str(tmp_path), source))
        run.events = []
        run.ended.connect(lambda outcome, _msg: run.events.append(outcome))
        run.paused.connect(lambda _msg: run.events.append("paused"))
        run.replay(steps)
        run.start()
        made.append(run)
        return run

    yield start
    for run in made:
        run.shutdown()


STEPS = [
    {"menu": "", "item": "Surface tools", "key": "99"},
    {"menu": "", "item": "Select function, current: other", "key": ""},
    {"text": "esp"},
    {"menu": "", "item": "Write surface", "key": "2"},
]


@pytest.mark.parametrize("write_key", ["2", "14"])
def test_replay_follows_labels(qapp, session, monkeypatch, write_key):
    monkeypatch.setenv("FAKE_WRITE_KEY", write_key)
    run = session(STEPS)
    wait(qapp, lambda: len(run.steps) == 4)
    run.finish()
    wait(qapp, lambda: run.events)
    assert run.events == ["ok"]
    assert run.steps[-1] == {
        "menu": "Surface tools",
        "item": "Write surface",
        "key": write_key,
    }
    assert run.steps[2] == {"text": "esp"}
    assert list_outputs(run.run_dir, run.input_name) == ["surf.cub"]
    with open(os.path.join(run.run_dir, "surf.cub")) as handle:
        assert handle.read() == "esp"


def test_unknown_label_sends_nothing(qapp, session):
    run = session([{"menu": "", "item": "Removed function", "key": "5"}])
    wait(qapp, lambda: run.events)
    assert run.events == ["paused"]
    assert run.steps == []
    assert run.running()
    run.send("1")
    assert run.steps[0]["item"] == "Values at a point"


def test_crash_keeps_log_and_files(qapp, session):
    run = session([{"menu": "", "item": "Crash now", "key": ""}])
    wait(qapp, lambda: run.events)
    assert run.events == ["crash"]
    assert list_outputs(run.run_dir, run.input_name) == ["partial.cub"]
    with open(os.path.join(run.run_dir, LOG_NAME), encoding="utf-8") as handle:
        log = handle.read()
    assert "working" in log
    assert (
        "水 molecule.xyz]" in log and "fake_multiwfn.py" in log
    )  # what was run, on what
    assert "\n5\n" in log  # what was typed
    assert "ended unexpectedly" in log


def test_stop_a_hang(qapp, session):
    run = session([{"menu": "", "item": "Hang", "key": ""}])
    wait(qapp, lambda: run.steps)
    run.stop()
    wait(qapp, lambda: run.events, 10)
    assert run.events == ["stopped"]


def test_names(tmp_path):
    assert safe_input_name("/a/水 test.fchk") == "test.fchk"
    assert safe_input_name("/a/水.wfn") == "input.wfn"
    first = make_run_dir(str(tmp_path), "a.wfn")
    assert make_run_dir(str(tmp_path), "a.wfn") != first


def test_citation_file_is_there_from_the_start(session):
    run = session([])
    with open(os.path.join(run.run_dir, "CITATIONS.txt"), encoding="utf-8") as handle:
        text = handle.read()
    assert "10.1002/jcc.22885" in text and "10.1063/5.0216272" in text
