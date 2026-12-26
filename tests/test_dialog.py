import json
import os
import sys
import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

import multiwfn_console as plugin  # noqa: E402
from multiwfn_console.main_dialog import ROLE, MultiwfnDialog  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_multiwfn.py")


def wait(qapp, condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    assert condition()


@pytest.fixture
def dialog(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(
        MultiwfnDialog, "_command", lambda self: [sys.executable, SCRIPT]
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    source = tmp_path / "in.xyz"
    source.write_text("1\n\nO 0 0 0\n")
    path = str(tmp_path / "settings.json")
    opened = []
    dlg = MultiwfnDialog(
        settings={"output_folder": str(tmp_path / "out")},
        save_settings=lambda options, changes=None: plugin.update_settings(
            options, changes, path
        ),
        can_open=lambda p: p.endswith(".cub"),
        open_file=opened.append,
        versions=("MoleditPy: 5.x",),
    )
    dlg.opened, dlg.settings_path = opened, path
    dlg.input_edit.setText(str(source))
    dlg.read_menus()
    wait(qapp, lambda: dlg.tree.topLevelItemCount() == 7)
    yield dlg
    dlg.close()
    dlg.deleteLater()


def option(parent, label):
    count = parent.childCount()
    return next(
        c for c in map(parent.child, range(count)) if c.data(0, ROLE)["label"] == label
    )


def expand(qapp, dlg, item):
    item.setExpanded(True)
    wait(qapp, lambda: not item.data(0, ROLE)["probing"])


def test_tree(qapp, dialog):
    root = dialog.tree.invisibleRootItem()
    surface = option(root, "Surface tools")
    expand(qapp, dialog, surface)
    assert surface.childCount() == 4
    needs = option(root, "Needs orbitals")
    expand(qapp, dialog, needs)
    assert needs.text(1) == "not available for this file"
    crash = option(root, "Crash now")
    expand(qapp, dialog, crash)
    assert crash.text(1) == "crashed"
    assert not crash.isExpanded()


def test_run_save_and_replay(qapp, dialog, monkeypatch):
    surface = option(dialog.tree.invisibleRootItem(), "Surface tools")
    expand(qapp, dialog, surface)
    dialog.run_item(option(surface, "Write surface"))
    wait(qapp, lambda: dialog.output_list.count() == 1 or len(dialog.steps) == 2)
    dialog.finish_session()
    wait(qapp, lambda: not dialog._running())
    assert dialog.output_list.item(0).text() == "surf.cub"
    dialog.output_list.setCurrentRow(0)
    assert dialog.open_button.isEnabled()
    dialog.open_output()
    assert dialog.opened == [os.path.join(dialog.run_dir, "surf.cub")]

    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("surface", True))
    dialog.save_recipe()
    with open(dialog.settings_path, encoding="utf-8") as handle:
        saved = json.load(handle)
    assert [s["item"] for s in saved["recipes"]["surface"]] == [
        "Surface tools",
        "Write surface",
    ]
    assert "Values at a point" not in json.dumps(saved)  # menus are not cached

    first = dialog.run_dir
    dialog.run_recipe()
    wait(qapp, lambda: len(dialog.steps) == 2)
    assert dialog.run_dir != first


def test_crash_leaves_the_window_usable(qapp, dialog):
    dialog.run_item(option(dialog.tree.invisibleRootItem(), "Crash now"))
    wait(qapp, lambda: dialog._outcome == "crash")
    assert dialog.output_list.item(0).text() == "partial.cub"
    assert "incomplete" in dialog.output_note.text()
    assert dialog.start_button.isEnabled()
    assert dialog.start_session([])


def test_log_names_the_versions(qapp, dialog):
    dialog.start_session([])
    with open(
        os.path.join(dialog.run_dir, "multiwfn_console.log"), encoding="utf-8"
    ) as handle:
        header = handle.read()
    assert "[Multiwfn: Version 0.1(dev), date: today]" in header
    assert "[MoleditPy: 5.x]" in header
    assert " bytes, 20" in header


def test_close_stops_multiwfn(qapp, dialog):
    dialog.start_session([])
    wait(qapp, lambda: "Main menu" in dialog.console.toPlainText())
    dialog.close()
    assert not dialog._running()


def test_changed_input_reads_the_menus_again(qapp, dialog):
    old = dialog._generation
    with open(dialog.input_edit.text(), "a") as handle:
        handle.write("\n\n")
    option(dialog.tree.invisibleRootItem(), "Surface tools").setExpanded(True)
    wait(
        qapp, lambda: dialog._generation > old and dialog.tree.topLevelItemCount() == 7
    )


def test_search_finds_options_of_unopened_submenus(qapp, dialog):
    dialog.timeout_spin.setValue(2)
    dialog.read_menus()
    root = dialog.tree.invisibleRootItem()
    wait(qapp, lambda: root.childCount() == 7 and not dialog.prober.busy())
    surface = option(root, "Surface tools")
    dialog.filter_edit.setText("write surf")
    assert not surface.isHidden() and surface.childCount() == 4
    assert option(root, "Crash now").isHidden()
    assert option(root, "Hang").text(1) == "no answer in time"
    assert option(surface, "Write surface").childCount() == 0  # deeper menus wait


def test_reading_ahead_resumes_after_a_run(qapp, dialog):
    root = dialog.tree.invisibleRootItem()
    dialog.start_session([])
    assert not dialog.prober.busy()
    dialog.show()
    dialog.stop_session()
    wait(qapp, lambda: not dialog._running())
    wait(qapp, lambda: option(root, "Surface tools").childCount() == 4)


def test_filter(qapp, dialog):
    dialog.filter_edit.setText("surf")
    root = dialog.tree.invisibleRootItem()
    shown = [
        root.child(i).data(0, ROLE)["label"]
        for i in range(7)
        if not root.child(i).isHidden()
    ]
    assert shown == ["Surface tools"]


def test_damaged_settings(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{broken")
    assert plugin.load_settings(str(path)) == {}
    assert (tmp_path / "settings.json.bad").read_text() == "{broken"
    path.write_text("[1]")
    assert plugin.load_settings(str(path)) == {}
    assert (tmp_path / "settings.json.bad2").exists()


def test_settings_with_a_byte_order_mark(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"recipes": {"a": []}}', encoding="utf-8-sig")
    assert plugin.update_settings({"threads": 2}, path=str(path))["recipes"] == {
        "a": []
    }


def test_recipes_of_another_window_are_kept(tmp_path):
    path = str(tmp_path / "settings.json")
    plugin.update_settings({}, {"mine": [1], "old": [1]}, path)
    plugin.update_settings({}, {"theirs": [2], "old": None}, path)
    assert plugin.update_settings({"threads": 1}, None, path)["recipes"] == {
        "mine": [1],
        "theirs": [2],
    }


@pytest.mark.parametrize(
    "steps", [["5", "x"], [{"item": 3}], [{"item": None}], [{}], [], None, 7]
)
def test_damaged_recipe_is_refused(dialog, steps):
    dialog.settings["recipes"] = {"r": steps}
    dialog._fill_recipes("r")
    dialog.run_recipe()
    assert dialog.session is None
    assert "damaged" in dialog.status_label.text()


def test_failed_start_does_not_look_running(qapp, dialog, tmp_path, monkeypatch):
    bad = tmp_path / "bad.exe"
    bad.write_text("not a program")
    monkeypatch.setattr(MultiwfnDialog, "_command", lambda self: [str(bad)])
    dialog.start_session([])
    wait(qapp, lambda: dialog._outcome == "crash")
    assert not dialog._clock.isActive()
    assert dialog.start_button.isEnabled()


def test_menus_are_read_again_after_an_interrupted_start(qapp, dialog):
    dialog.show()
    dialog.read_menus()
    dialog.start_session([])
    assert dialog.tree.topLevelItemCount() == 0
    dialog.stop_session()
    wait(qapp, lambda: dialog.tree.topLevelItemCount() == 7)
    dialog.read_menus()
    dialog.close()
    dialog.show()
    wait(qapp, lambda: dialog.tree.topLevelItemCount() == 7)


def test_options_that_open_windows_are_not_probed(qapp, dialog):
    surface = option(dialog.tree.invisibleRootItem(), "Surface tools")
    expand(qapp, dialog, surface)
    item = option(surface, "Start now")
    dialog._set(item, may_open_window=True)
    dialog._on_expanded(item)
    assert not item.data(0, ROLE)["probing"]
    assert "window" in item.text(1)


def test_open_goes_through_the_host():
    from types import SimpleNamespace

    calls = []
    host = SimpleNamespace(
        plugin_manager=SimpleNamespace(file_openers={".cub": []}),
        init_manager=SimpleNamespace(load_command_line_file=calls.append),
    )
    assert plugin.can_open(host, "a.CUB") and plugin.can_open(host, "a.xyz")
    assert not plugin.can_open(host, "a.txt")
    plugin.open_in_app(host, "a.cub")
    assert calls == ["a.cub"]


@pytest.mark.parametrize("stored, shown", [({}, False), ({"silent": True}, True)])
def test_windows_are_suppressed_only_on_request(qapp, stored, shown):
    dlg = MultiwfnDialog(settings=stored)
    assert dlg.silent_check.isChecked() is shown
    dlg.deleteLater()


@pytest.mark.parametrize("silent", [True, False])
def test_window_hint(qapp, dialog, silent):
    dialog.silent_check.setChecked(silent)
    dialog.run_item(option(dialog.tree.invisibleRootItem(), "Hang"))
    wait(qapp, lambda: dialog.steps)
    dialog._last_output -= 10
    dialog._tick()
    assert (
        "RETURN button" in dialog.output_note.text()
    )  # -silent does not stop every window


def test_opens_on_a_host_without_the_version_property(qapp, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(plugin, "load_settings", dict)
    actions, windows = {}, {}
    context = SimpleNamespace(
        add_analysis_tool=actions.__setitem__,
        get_window=windows.get,
        register_window=windows.__setitem__,
        get_main_window=lambda: None,
        get_current_file=lambda: None,
    )
    plugin.initialize(context)
    actions["Multiwfn Console..."]()
    dialog = windows[plugin.WINDOW_ID]
    assert dialog._versions[1] == "MoleditPy: before 5.2"
    dialog.close()
    dialog.deleteLater()


@pytest.mark.parametrize(
    "name, taken",
    [("a.wfn", True), ("A.FCHK", True), ("a.molden.input", True), ("a.pmeprj", False)],
)
def test_file_open_in_the_app_fills_an_empty_input(dialog, tmp_path, name, taken):
    current = tmp_path / name
    current.write_text("x")
    dialog._current_file = lambda: str(current)
    chosen = dialog.input_edit.text()
    dialog.show()
    assert dialog.input_edit.text() == chosen
    dialog.hide()
    dialog.input_edit.clear()
    dialog.show()
    assert dialog.input_edit.text() == (str(current) if taken else "")


def test_filled_input_is_read(qapp, dialog):
    path = dialog.input_edit.text()
    dialog.input_edit.clear()
    dialog.prober.cancel()
    dialog.tree.clear()
    dialog._source = None
    dialog._current_file = lambda: path
    dialog.show()
    wait(qapp, lambda: dialog.tree.topLevelItemCount() == 7)


def test_missing_current_file_is_ignored(dialog, tmp_path):
    dialog.input_edit.clear()
    for path in (None, "", str(tmp_path / "gone.wfn")):
        dialog._current_file = lambda path=path: path
        dialog.use_current_file()
        assert dialog.input_edit.text() == ""


def drop(target, paths):
    """Drag files onto a widget as the window system does; returns (accepted, action)."""
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    rest = (
        Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    enter = QDragEnterEvent(QPoint(5, 5), *rest)
    QApplication.sendEvent(target, enter)
    if not enter.isAccepted():
        return False, None
    event = QDropEvent(QPointF(5, 5), *rest)
    QApplication.sendEvent(target, event)
    return event.isAccepted(), event.dropAction()


@pytest.mark.parametrize("place", ["window", "input", "answer", "console", "tree"])
def test_a_dropped_file_becomes_the_input(qapp, dialog, tmp_path, place):
    target = {
        "window": dialog,
        "input": dialog.input_edit,
        "answer": dialog.line_edit,
        "console": dialog.console.viewport(),
        "tree": dialog.tree.viewport(),
    }[place]
    source = tmp_path / "\u6c34 1.wfn"
    source.write_text("x")
    dialog.show()
    assert drop(target, [source]) == (True, Qt.DropAction.CopyAction)
    assert dialog.input_edit.text() == str(source)
    wait(qapp, lambda: dialog.tree.topLevelItemCount() == 7)


def test_other_drops_are_refused(dialog, tmp_path):
    chosen = dialog.input_edit.text()
    dialog.show()
    for paths in ([tmp_path], [chosen, chosen], [tmp_path / "gone.wfn"], []):
        assert drop(dialog, paths) == (False, None)
    assert dialog.input_edit.text() == chosen
