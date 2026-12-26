"""The Multiwfn window: menu tree, console, recipe and output files."""

from __future__ import annotations

import copy
import os
import re
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .citations import CitationCollector
from .menu_parser import version_line
from .runner import LOG_NAME, Prober, Session, list_outputs, make_run_dir, valid_steps

TITLE = "Multiwfn Console"
INPUT_FILTER = (
    "Multiwfn input (*.fch *.fchk *.fck *.wfn *.wfx *.mwfn *.molden *.molden.input *.input "
    "*.gms *.cub *.cube *.grd *.47 *.xyz *.pdb *.mol *.mol2 *.cif *.chg);;All files (*)"
)
INPUT_EXTENSIONS = tuple(re.findall(r"\*(\.[\w.]+)", INPUT_FILTER))
STATUS_TEXT = {
    "input": "asks for input",
    "unavailable": "not available for this file",
    "returned": "runs at once",
    "timeout": "no answer in time",
    "crash": "crashed",
    "window": "may open a window: run it",
}
ROLE = Qt.ItemDataRole.UserRole
WINDOW_HINT_S = 3
SEARCH_TEXT = "Search the menus read so far"


class MultiwfnDialog(QDialog):
    def __init__(
        self,
        parent=None,
        settings=None,
        save_settings=None,
        can_open=None,
        open_file=None,
        current_file=None,
        versions=(),
    ):
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint, True)
        self.resize(1100, 760)
        self.settings = settings if settings is not None else {}
        self._save_settings = save_settings
        self._can_open = can_open or (lambda _path: False)
        self._open_file = open_file
        self._current_file = current_file or (lambda: None)
        self._versions = list(versions)
        self.session = None
        self.steps = []
        self.run_dir = ""
        self._input_name = ""
        self._outcome = ""
        self._last_output = 0.0
        # The tree lives in memory only: it is read again from the program that
        # is installed now, so an updated Multiwfn can never show an old menu.
        self._source = None
        self._generation = 0
        self.prober = Prober(self)
        self.prober.done.connect(self._on_probed)
        self._save_warned = False
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        self._build()
        self._load_settings()
        self._update_state()

    # -- widgets ------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.exe_edit = self._path_row(form, "Multiwfn:", self._browse_exe)
        self.input_edit = self._path_row(form, "Input file:", self._browse_input)
        self.output_edit = self._path_row(form, "Output folder:", self._browse_output)
        self.output_edit.setPlaceholderText("Beside the input file")
        layout.addLayout(form)

        options = QHBoxLayout()
        self.silent_check = QCheckBox("Suppress most Multiwfn windows")
        self.silent_check.setToolTip(
            "Starts Multiwfn with -silent. Some functions open a window even so, and Multiwfn waits "
            "until you leave them with their RETURN button. MoleditPy stays usable meanwhile."
        )
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(0, 512)
        self.threads_spin.setSpecialValueText("settings.ini")
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(2, 600)
        self.timeout_spin.setSuffix(" s")
        self.timeout_spin.setToolTip(
            "How long to wait for one menu. Runs have no time limit."
        )
        self.read_button = QPushButton("Read Menus")
        self.read_button.clicked.connect(self.read_menus)
        self.version_label = QLabel("")
        options.addWidget(self.silent_check)
        options.addWidget(QLabel("Threads:"))
        options.addWidget(self.threads_spin)
        options.addWidget(QLabel("Menu timeout:"))
        options.addWidget(self.timeout_spin)
        options.addWidget(self.read_button)
        options.addWidget(self.version_label, 1)
        layout.addLayout(options)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_tree())
        splitter.addWidget(self._build_console())
        splitter.addWidget(self._build_side())
        splitter.setSizes([400, 480, 260])
        layout.addWidget(splitter, 1)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.exe_edit.editingFinished.connect(self._paths_changed)
        self.input_edit.editingFinished.connect(self._paths_changed)
        self.output_edit.editingFinished.connect(self._store)
        self.silent_check.toggled.connect(self._store)
        self.threads_spin.valueChanged.connect(self._store)
        self.timeout_spin.valueChanged.connect(self._store)
        # A file may be dropped anywhere: text fields would insert its address.
        for kind in (QLineEdit, QAbstractScrollArea):
            for widget in self.findChildren(kind):
                widget.setAcceptDrops(False)
        self.setAcceptDrops(True)

    def _path_row(self, form, label, browse) -> QLineEdit:
        edit = QLineEdit()
        button = self._button("Browse...", browse)
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(button)
        form.addRow(label, row)
        return edit

    def _button(self, text, slot) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)  # Enter belongs to the console line
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _build_tree(self) -> QWidget:
        box = QGroupBox("Menus")
        layout = QVBoxLayout(box)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(SEARCH_TEXT)
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Option", "Leads to"])
        self.tree.setColumnWidth(0, 280)
        self.tree.itemExpanded.connect(self._on_expanded)
        self.tree.itemDoubleClicked.connect(lambda item, _column: self.run_item(item))
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.currentItemChanged.connect(lambda *_items: self._update_state())
        self.run_item_button = self._button(
            "Run to Selected Option", lambda: self.run_item(self.tree.currentItem())
        )
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.run_item_button)
        return box

    def _build_console(self) -> QWidget:
        box = QGroupBox("Console")
        layout = QVBoxLayout(box)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(20000)  # the log file keeps everything
        font = QFont("Consolas", 9)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.console.setFont(font)
        self.console.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        row = QHBoxLayout()
        self.line_edit = QLineEdit()
        self.line_edit.setPlaceholderText(
            "Type a number or an answer; Enter sends it, also when empty"
        )
        self.line_edit.returnPressed.connect(self.send_line)
        self.send_button = self._button("Send", self.send_line)
        row.addWidget(self.line_edit, 1)
        row.addWidget(self.send_button)
        buttons = QHBoxLayout()
        self.start_button = self._button("Start", lambda: self.start_session([]))
        self.finish_button = self._button("Finish", self.finish_session)
        self.finish_button.setToolTip(
            "Let Multiwfn complete its current task, then exit."
        )
        self.stop_button = self._button("Stop", self.stop_session)
        self.stop_button.setToolTip("End Multiwfn now, with everything it started.")
        for button in (self.start_button, self.finish_button, self.stop_button):
            buttons.addWidget(button)
        layout.addWidget(self.console, 1)
        layout.addLayout(row)
        layout.addLayout(buttons)
        return box

    def _build_side(self) -> QWidget:
        side = QSplitter(Qt.Orientation.Vertical)
        recipe = QGroupBox("Recipe")
        layout = QVBoxLayout(recipe)
        self.recipe_combo = QComboBox()
        self.recipe_combo.currentIndexChanged.connect(
            lambda _index: self._update_state()
        )
        row = QHBoxLayout()
        self.run_recipe_button = self._button("Run", self.run_recipe)
        self.save_recipe_button = self._button("Save Steps...", self.save_recipe)
        self.delete_recipe_button = self._button("Delete", self.delete_recipe)
        for button in (
            self.run_recipe_button,
            self.save_recipe_button,
            self.delete_recipe_button,
        ):
            row.addWidget(button)
        self.step_list = QListWidget()
        layout.addWidget(self.recipe_combo)
        layout.addLayout(row)
        layout.addWidget(QLabel("Steps of this run:"))
        layout.addWidget(self.step_list, 1)

        outputs = QGroupBox("Output files")
        layout = QVBoxLayout(outputs)
        self.output_note = QLabel("")
        self.output_note.setWordWrap(True)
        self.output_list = QListWidget()
        self.output_list.currentItemChanged.connect(
            lambda *_items: self._update_state()
        )
        self.output_list.itemDoubleClicked.connect(lambda _item: self.open_output())
        self.open_button = self._button("Open in MoleditPy", self.open_output)
        self.external_button = self._button("Open with System App", self.open_external)
        self.folder_button = self._button("Show Folder", self.open_folder)
        self.log_button = self._button("Open Log", self.open_log)
        self.log_button.setToolTip(
            "Everything sent to and printed by Multiwfn in this run."
        )
        layout.addWidget(self.output_note)
        layout.addWidget(self.output_list, 1)
        for button in (self.open_button, self.external_button):
            layout.addWidget(button)
        row = QHBoxLayout()
        row.addWidget(self.folder_button)
        row.addWidget(self.log_button)
        layout.addLayout(row)
        side.addWidget(recipe)
        side.addWidget(outputs)

        cite = QGroupBox("Please cite")
        layout = QVBoxLayout(cite)
        self.citation_view = QPlainTextEdit(CitationCollector().as_text())
        self.citation_view.setReadOnly(True)
        row = QHBoxLayout()
        row.addWidget(self._button("Copy", self.copy_citations))
        self.guide_button = self._button("How to Cite (PDF)", self.open_citation_guide)
        row.addWidget(self.guide_button)
        layout.addWidget(self.citation_view, 1)
        layout.addLayout(row)
        side.addWidget(cite)
        return side

    # -- settings -----------------------------------------------------------

    def _load_settings(self) -> None:
        widgets = (self.silent_check, self.threads_spin, self.timeout_spin)
        for widget in widgets:
            widget.blockSignals(True)
        self.exe_edit.setText(str(self.settings.get("executable", "")))
        self.output_edit.setText(str(self.settings.get("output_folder", "")))
        self.silent_check.setChecked(bool(self.settings.get("silent", False)))
        self.threads_spin.setValue(_as_int(self.settings.get("threads"), 0))
        self.timeout_spin.setValue(_as_int(self.settings.get("menu_timeout"), 20))
        for widget in widgets:
            widget.blockSignals(False)
        self._fill_recipes()

    def _recipes(self) -> dict:
        recipes = self.settings.get("recipes")
        if not isinstance(recipes, dict):
            recipes = self.settings["recipes"] = {}
        return recipes

    def _fill_recipes(self, select="") -> None:
        self.recipe_combo.clear()
        self.recipe_combo.addItems(sorted(self._recipes()))
        if select:
            self.recipe_combo.setCurrentText(select)

    def _store(self, *_args, recipe_changes=None) -> bool:
        options = {
            "executable": self.exe_edit.text().strip(),
            "output_folder": self.output_edit.text().strip(),
            "silent": self.silent_check.isChecked(),
            "threads": self.threads_spin.value(),
            "menu_timeout": self.timeout_spin.value(),
        }
        if self._save_settings is None:
            self.settings.update(options)
            for name, steps in (recipe_changes or {}).items():
                self._recipes()[name] = steps
                if steps is None:
                    del self._recipes()[name]
            return True
        known = sorted(self._recipes())
        try:
            self.settings = self._save_settings(options, recipe_changes)
        except OSError as exc:
            if recipe_changes or not self._save_warned:
                self._save_warned = True
                QMessageBox.warning(
                    self, TITLE, f"The settings could not be saved:\n{exc}"
                )
            return False
        if sorted(self._recipes()) != known:
            self._fill_recipes(self.recipe_combo.currentText())
        return True

    # -- paths --------------------------------------------------------------

    def _browse_exe(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Multiwfn", self.exe_edit.text()
        )
        if path:
            self.exe_edit.setText(os.path.normpath(path))
            self._paths_changed()

    def _browse_input(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Input file", self.input_edit.text(), INPUT_FILTER
        )
        if path:
            self.input_edit.setText(os.path.normpath(path))
            self._paths_changed()

    def _browse_output(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Output folder", self.output_edit.text()
        )
        if path:
            self.output_edit.setText(os.path.normpath(path))
            self._store()

    def use_current_file(self) -> None:
        """Take the file open in MoleditPy, unless an input has been entered."""
        path = self._current_file()
        if (
            self._input_path()
            or not path
            or not path.lower().endswith(INPUT_EXTENSIONS)
            or not os.path.isfile(path)
        ):
            return
        self.input_edit.setText(os.path.normpath(os.path.abspath(path)))
        self._update_state()
        self._resume_reading()

    @staticmethod
    def _dropped_file(event) -> str:
        """The path of the one local file being dragged, or nothing."""
        urls = event.mimeData().urls()
        path = urls[0].toLocalFile() if len(urls) == 1 else ""
        return path if os.path.isfile(path) else ""

    def dragEnterEvent(self, event) -> None:
        if self._dropped_file(event):
            # Never "move", after which the sender would delete the file.
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event) -> None:
        path = self._dropped_file(event)
        self.dragEnterEvent(event)
        if path:
            self.input_edit.setText(os.path.normpath(path))
            self._paths_changed()

    def _command(self) -> list:
        return [self.exe_edit.text().strip().strip('"')]

    def _input_path(self) -> str:
        return self.input_edit.text().strip().strip('"')

    def _missing(self) -> str:
        if not os.path.isfile(self._command()[0]):
            return "Choose the Multiwfn executable."
        if not os.path.isfile(self._input_path()):
            return "Choose an input file. Which functions are available depends on it."
        return ""

    def _fingerprint(self):
        """Changes when the program or the input is replaced, whatever its version says."""
        try:
            return tuple(
                (path, os.path.getsize(path), os.path.getmtime(path))
                for path in (self._command()[0], self._input_path())
            )
        except OSError:
            return None

    def _paths_changed(self) -> None:
        self._store()
        if self._missing():
            self._update_state()
        elif self._fingerprint() != self._source:
            self.read_menus()

    # -- menu tree ----------------------------------------------------------

    def read_menus(self, *_args) -> None:
        self.prober.cancel()
        self.tree.clear()
        self.version_label.setText("")
        self._generation += 1
        self._source = None
        problem = self._missing()
        if problem:
            self._say(problem)
            return
        self._source = self._fingerprint()
        self._say("Reading the main menu...")
        self._probe(None)

    def _probe(self, item) -> None:
        keys, menus = [], []
        node = item
        while node is not None:
            data = node.data(0, ROLE)
            keys.insert(0, data["key"])
            menus.insert(0, data["parent_menu"])
            node = node.parent()
        parent_text = item.data(0, ROLE)["parent_text"] if item is not None else ""
        if item is not None:
            self._set(item, probing=True)
            item.setText(1, "reading...")
        self.prober.request(
            (self._generation, item),
            self._command(),
            self._input_path(),
            keys,
            parent_text,
            menus,
            self.timeout_spin.value(),
        )

    @staticmethod
    def _set(item, **changes) -> None:
        data = dict(item.data(0, ROLE))
        data.update(changes)
        item.setData(0, ROLE, data)

    def _on_expanded(self, item) -> None:
        if self._fingerprint() != self._source:
            # Not from inside the tree's own signal: this clears the tree.
            QTimer.singleShot(0, self, self.read_menus)
            return
        data = item.data(0, ROLE)
        if data["probing"]:
            self.prober.prioritise(item)
        elif not data["known"]:
            if item.parent() is not None and data["may_open_window"]:
                item.setText(1, STATUS_TEXT["window"])
                item.setToolTip(
                    1, "Double-click it: Multiwfn may show a window and wait for you."
                )
                item.setExpanded(False)
                return
            self._probe(item)

    def _on_probed(self, token, result) -> None:
        if token is None or token[0] != self._generation:
            return
        item = token[1]
        if item is None:
            if result.menu is None:
                reason = STATUS_TEXT.get(result.status, result.status)
                self._say(
                    f"The main menu could not be read ({reason}). {result.detail}"
                )
                self._source = None
                return
            self.version_label.setText(version_line(result.text))
            self._add_children(self.tree.invisibleRootItem(), result)
            if not self._outcome:
                self._say(
                    "Open an option to read its submenu; double-click it to run it."
                )
            self._read_ahead()
            return
        failed = result.status in ("timeout", "crash")
        self._set(item, probing=False, known=not failed, failed=failed)
        self._show_progress()
        if result.menu is not None:
            item.setText(1, result.menu.title)
            self._add_children(item, result)
            if self.filter_edit.text().strip():
                self._filter(self.filter_edit.text())
            return
        item.setText(1, STATUS_TEXT[result.status])
        item.setToolTip(1, result.detail)
        if result.status in ("timeout", "crash"):
            item.setExpanded(False)  # expanding it again tries again
        else:
            item.setChildIndicatorPolicy(
                QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicator
            )

    def _read_ahead(self) -> None:
        """Read the submenus of the main menu, so that a search finds their options."""
        if self._source is None or self._fingerprint() != self._source:
            return
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            data = item.data(0, ROLE)
            if not (data["known"] or data["probing"] or data["failed"]):
                self._probe(item)
        self._show_progress()

    def _show_progress(self) -> None:
        items = map(self.tree.topLevelItem, range(self.tree.topLevelItemCount()))
        waiting = sum(1 for item in items if item.data(0, ROLE)["probing"])
        self.filter_edit.setPlaceholderText(
            f"Search ({waiting} submenus still to read)" if waiting else SEARCH_TEXT
        )

    def _add_children(self, parent, result) -> None:
        for option in result.menu.items:
            child = QTreeWidgetItem([f"{option.key}  {option.label}", ""])
            child.setToolTip(0, option.label)
            child.setData(
                0,
                ROLE,
                {
                    "key": option.key,
                    "label": option.label,
                    "menu": result.menu.title,
                    "parent_menu": result.menu,
                    "parent_text": result.text,
                    "probing": False,
                    "known": option.is_return,
                    "failed": False,
                    "may_open_window": option.may_open_window,
                },
            )
            if not option.is_return:
                child.setChildIndicatorPolicy(
                    QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator
                )
            parent.addChild(child)

    def _filter(self, text) -> None:
        wanted = text.strip().casefold()

        def visit(item, inherited) -> bool:
            hit = inherited or wanted in item.text(0).casefold()
            shown = hit
            for index in range(item.childCount()):
                shown = visit(item.child(index), hit) or shown
            item.setHidden(not shown)
            return shown

        for index in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(index), not wanted)

    @staticmethod
    def _steps_to(item) -> list:
        steps = []
        while item is not None:
            data = item.data(0, ROLE)
            steps.insert(
                0, {"menu": data["menu"], "item": data["label"], "key": data["key"]}
            )
            item = item.parent()
        return steps

    # -- session ------------------------------------------------------------

    def _running(self) -> bool:
        return self.session is not None and self.session.running()

    def run_item(self, item) -> None:
        if item is None:
            return
        if not self._running():
            self.start_session(self._steps_to(item))
            return
        data = item.data(0, ROLE)
        menu = self.session.current_menu()
        option = menu.find(data["label"], data["key"]) if menu is not None else None
        if option is None:
            self._say(
                f"\u201c{data['label']}\u201d is not in the menu Multiwfn is showing now. "
                "Go there in the console, or finish this run first."
            )
            return
        self.session.send(option.key)

    def start_session(self, steps) -> bool:
        if self._running():
            return False
        problem = self._missing()
        if problem:
            self._say(problem)
            return False
        self._cancel_reading()
        source = self._input_path()
        folder = self.output_edit.text().strip() or os.path.dirname(
            os.path.abspath(source)
        )
        args = ["-silent"] if self.silent_check.isChecked() else []
        if self.threads_spin.value():
            args += ["-nt", str(self.threads_spin.value())]
        about = list(self._versions)
        if self.version_label.text() and self._fingerprint() == self._source:
            about.insert(0, f"Multiwfn: {self.version_label.text()}")
        try:
            run_dir = make_run_dir(folder, source)
            session = Session(self._command(), source, run_dir, args, self, about)
        except OSError as exc:
            QMessageBox.warning(self, TITLE, f"The run could not be prepared:\n{exc}")
            return False
        if self.session is not None:
            self.session.deleteLater()
        self.session = session
        self.run_dir = run_dir
        self._input_name = session.input_name
        self._outcome = ""
        self._last_output = time.monotonic()
        self.steps = []
        self.step_list.clear()
        self.console.clear()
        session.output.connect(self._append)
        session.status.connect(self._say)
        session.paused.connect(self._say)
        session.stepRecorded.connect(self._add_step)
        session.ended.connect(self._on_ended)
        session.citationsChanged.connect(self.citation_view.setPlainText)
        self.citation_view.setPlainText(session.citations.as_text())
        self._say(f"Running in {run_dir}")
        session.replay(steps)
        self._clock.start()  # first: a failed start ends the session at once
        session.start()
        self._refresh_outputs()
        self._update_state()
        self.line_edit.setFocus()
        return True

    def _cancel_reading(self) -> None:
        self.prober.cancel()
        self._reset_probing()
        if not self.tree.topLevelItemCount():
            self._source = None  # not even the main menu was read

    def _resume_reading(self) -> None:
        if self._running() or self._missing():
            return
        if self._source is None and not self.prober.busy():
            message = self.status_label.text() if self._outcome else ""
            self.read_menus()
            if message:
                self._say(message)
        else:
            self._read_ahead()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._resume_reading()
        if not event.spontaneous():  # not when it is only restored
            self.use_current_file()

    def _reset_probing(self) -> None:
        def visit(item):
            if item.data(0, ROLE)["probing"]:
                self._set(item, probing=False)
                item.setText(1, "")
                item.setExpanded(False)
            for index in range(item.childCount()):
                visit(item.child(index))

        for index in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(index))
        self._show_progress()

    def send_line(self) -> None:
        if self._running():
            self.session.send(self.line_edit.text())
            self.line_edit.clear()

    def finish_session(self) -> None:
        if self._running():
            self.session.finish()
            self._say("Multiwfn will exit when its current task is done.")
            self._update_state()

    def stop_session(self) -> None:
        if self._running():
            self.session.stop()

    def _append(self, text) -> None:
        self._last_output = time.monotonic()
        bar = self.console.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4
        cursor = QTextCursor(self.console.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text.replace("\r", "\n"))
        if follow:
            bar.setValue(bar.maximum())

    def _add_step(self, step) -> None:
        self.steps.append(step)
        self.step_list.addItem(_describe(step))
        self.step_list.scrollToBottom()
        self._update_state()

    def _on_ended(self, outcome, message) -> None:
        self._clock.stop()
        self._outcome = outcome
        self._say(message)
        self._refresh_outputs()
        self._update_state()
        if self.isVisible():
            self._resume_reading()

    def _tick(self) -> None:
        self._refresh_outputs()
        silent = int(time.monotonic() - self._last_output)
        note = f"Running; last console output {silent} s ago."
        if silent >= WINDOW_HINT_S and self.session.steps:
            if self.session.current_menu() is None:
                note += " If a Multiwfn window is open, leave it with its RETURN button; X ends Multiwfn."
        self.output_note.setText(note)

    # -- recipes ------------------------------------------------------------

    def run_recipe(self) -> None:
        name = self.recipe_combo.currentText()
        steps = self._recipes().get(name)
        if not valid_steps(steps):
            self._say(f"The recipe \u201c{name}\u201d is damaged and cannot be run.")
            return
        self.start_session(copy.deepcopy(steps))

    def save_recipe(self) -> None:
        if not self.steps:
            return
        name, accepted = QInputDialog.getText(self, TITLE, "Recipe name:")
        name = name.strip()
        if not accepted or not name:
            return
        if name in self._recipes():
            answer = QMessageBox.question(
                self, TITLE, f"Replace the recipe \u201c{name}\u201d?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self._store(recipe_changes={name: copy.deepcopy(self.steps)}):
            self._fill_recipes(name)
            self._say(
                f"Saved the recipe \u201c{name}\u201d with {len(self.steps)} steps."
            )

    def delete_recipe(self) -> None:
        name = self.recipe_combo.currentText()
        if name not in self._recipes():
            return
        answer = QMessageBox.question(
            self, TITLE, f"Delete the recipe \u201c{name}\u201d?"
        )
        if answer == QMessageBox.StandardButton.Yes and self._store(
            recipe_changes={name: None}
        ):
            self._fill_recipes()

    # -- output files -------------------------------------------------------

    def _refresh_outputs(self) -> None:
        names = (
            list_outputs(self.run_dir, self._input_name, self.session.input_stamp)
            if self.run_dir
            else []
        )
        shown = [
            self.output_list.item(i).text() for i in range(self.output_list.count())
        ]
        if names != shown:
            current = self.output_list.currentItem()
            selected = current.text() if current is not None else ""
            self.output_list.clear()
            for name in names:
                item = QListWidgetItem(name)
                item.setToolTip(os.path.join(self.run_dir, name))
                self.output_list.addItem(item)
                if name == selected:
                    self.output_list.setCurrentItem(item)
        if self._outcome in ("crash", "stopped"):
            self.output_note.setText(
                "This run did not finish: files may be incomplete."
            )
        elif self._outcome:
            self.output_note.setText(
                f"{len(names)} file(s)." if names else "No files were written."
            )

    def _selected_output(self) -> str:
        item = self.output_list.currentItem()
        return os.path.join(self.run_dir, item.text()) if item is not None else ""

    def open_output(self) -> None:
        path = self._selected_output()
        if not path:
            return
        if self._open_file is None or not self._can_open(path):
            self._say(
                f"No installed plugin opens {os.path.splitext(path)[1] or 'this'} files."
            )
            return
        if self._running() or self._outcome in ("crash", "stopped"):
            answer = QMessageBox.question(
                self,
                TITLE,
                "This run did not finish, so the file may be incomplete. Open it anyway?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            self._open_file(path)
        except Exception as exc:  # another plugin's opener may raise anything
            QMessageBox.warning(self, TITLE, f"The file could not be opened:\n{exc}")

    def open_external(self) -> None:
        path = self._selected_output()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def open_folder(self) -> None:
        if self.run_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.run_dir))

    def open_log(self) -> None:
        if self.run_dir:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(os.path.join(self.run_dir, LOG_NAME))
            )

    # -- citations ----------------------------------------------------------

    def copy_citations(self) -> None:
        QApplication.clipboard().setText(self.citation_view.toPlainText())

    def _citation_guide(self) -> str:
        folder = os.path.dirname(self._command()[0])
        return os.path.join(folder, "How to cite Multiwfn.pdf") if folder else ""

    def open_citation_guide(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._citation_guide()))

    # -- state --------------------------------------------------------------

    def _say(self, message) -> None:
        self.status_label.setText(message)

    def _update_state(self) -> None:
        running = self._running()
        path = self._selected_output()
        for widget in (
            self.line_edit,
            self.send_button,
            self.finish_button,
            self.stop_button,
        ):
            widget.setEnabled(running)
        self.start_button.setEnabled(not running)
        self.run_item_button.setEnabled(self.tree.currentItem() is not None)
        self.run_recipe_button.setEnabled(not running and self.recipe_combo.count() > 0)
        self.delete_recipe_button.setEnabled(self.recipe_combo.count() > 0)
        self.save_recipe_button.setEnabled(bool(self.steps))
        self.open_button.setEnabled(bool(path) and self._can_open(path))
        self.external_button.setEnabled(bool(path))
        self.folder_button.setEnabled(bool(self.run_dir))
        self.log_button.setEnabled(bool(self.run_dir))
        self.guide_button.setEnabled(os.path.isfile(self._citation_guide()))

    def reject(self) -> None:  # Esc
        self.close()

    def closeEvent(self, event) -> None:
        if self._running():
            # When MoleditPy itself is closing it does not wait for an answer.
            leaving = (
                self.parentWidget() is not None and not self.parentWidget().isVisible()
            )
            if (
                not leaving
                and QMessageBox.question(
                    self, TITLE, "Multiwfn is still running. Stop it and close?"
                )
                != QMessageBox.StandardButton.Yes
            ):
                event.ignore()
                return
            self.session.shutdown()
        self._cancel_reading()
        event.accept()


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _describe(step) -> str:
    if "item" in step:
        return f"{step.get('key', '')}  {step['item']}"
    return f"\u201c{step.get('text', '')}\u201d" if step.get("text") else "(Enter)"
