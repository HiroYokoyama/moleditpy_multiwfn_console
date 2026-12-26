"""Run Multiwfn in its own process, so that its crashes stay its own."""

from __future__ import annotations

import locale
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional, Sequence

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from .citations import FILE_NAME as CITATION_NAME
from .citations import CitationCollector
from .menu_parser import Menu, ProbeResult, classify, ended_by_eof, last_menu

LOG_NAME = "multiwfn_console.log"
_MAX_PROBE_OUTPUT = 4_000_000
_MAX_RECENT = 400_000


def safe_input_name(path: str) -> str:
    """An ASCII name without spaces: Fortran programs handle others poorly."""
    stem, ext = os.path.splitext(os.path.basename(path))
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("_.-") or "input"
    return stem[:60] + ext


def describe_executable(path: str) -> str:
    """Size and date, because different builds of Multiwfn share a version number."""
    try:
        info = os.stat(path)
    except OSError:
        return path
    return f"{path}, {info.st_size} bytes, {datetime.fromtimestamp(info.st_mtime):%Y-%m-%d %H:%M}"


def make_run_dir(output_dir: str, input_path: str) -> str:
    stem = os.path.splitext(safe_input_name(input_path))[0]
    base = os.path.join(output_dir, f"{stem}_multiwfn_{datetime.now():%Y%m%d_%H%M%S}")
    path, number = base, 2
    while True:
        try:
            os.makedirs(path)
            return path
        except FileExistsError:
            path, number = f"{base}_{number}", number + 1


def list_outputs(run_dir: str, input_name: str) -> List[str]:
    """Relative paths of everything Multiwfn wrote, newest first."""
    found = []
    for root, _dirs, names in os.walk(run_dir):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, run_dir)
            if rel in (input_name, LOG_NAME, CITATION_NAME):
                continue
            try:
                found.append((-os.path.getmtime(full), rel))
            except OSError:
                continue  # removed while we were looking
    return [rel for _time, rel in sorted(found)]


def _configure(
    process: QProcess, command: Sequence[str], args: Sequence[str], cwd: str
) -> None:
    env = QProcessEnvironment.systemEnvironment()
    env.insert("Multiwfnpath", os.path.dirname(os.path.abspath(command[0])))
    if not env.contains("OMP_STACKSIZE"):
        env.insert("OMP_STACKSIZE", "200M")
    process.setProcessEnvironment(env)
    process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    process.setWorkingDirectory(cwd)
    process.setProgram(command[0])
    process.setArguments([*command[1:], *args])
    if sys.platform != "win32" and hasattr(process, "setUnixProcessParameters"):
        # Its own process group, so that kill_tree reaches what Multiwfn started.
        process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)


def kill_tree(process: QProcess) -> None:
    pid = process.processId()
    if process.state() == QProcess.ProcessState.NotRunning or not pid:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        elif os.getpgid(pid) == pid:
            os.killpg(pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    process.kill()


def _encoding() -> str:
    return locale.getpreferredencoding(False) or "utf-8"


class Prober(QObject):
    """Find out what a menu item leads to, one short run at a time.

    Each probe is a fresh process in a temporary folder, fed the option numbers
    and then end-of-input, so a crash or a hang costs that item only.
    """

    done = Signal(object, object)  # token, ProbeResult

    def __init__(self, parent=None):
        super().__init__(parent)
        self._queue: deque = deque()
        self._process: Optional[QProcess] = None
        self._job = None
        self._dir = ""
        self._data = bytearray()
        self._timed_out = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    def busy(self) -> bool:
        return self._process is not None or bool(self._queue)

    def request(
        self,
        token,
        command: Sequence[str],
        input_path: str,
        keys: Sequence[str],
        parent_text: str = "",
        ancestors: Sequence[Menu] = (),
        timeout_s: int = 20,
    ) -> None:
        self._queue.append(
            (
                token,
                list(command),
                input_path,
                list(keys),
                parent_text,
                list(ancestors),
                timeout_s,
            )
        )
        if self._process is None:
            self._next()

    def prioritise(self, item) -> None:
        """Move the waiting probe of this tree item to the front."""
        for job in self._queue:
            if job[0][1] is item:
                self._queue.remove(job)
                self._queue.appendleft(job)
                return

    def cancel(self) -> None:
        """Forget everything queued or running, without reporting it."""
        self._queue.clear()
        self._job = None
        if self._process is not None:
            process, self._process = self._process, None
            process.blockSignals(True)
            kill_tree(process)
            process.waitForFinished(2000)
            process.deleteLater()
        self._cleanup()

    def _next(self) -> None:
        if not self._queue:
            return
        self._job = self._queue.popleft()
        _token, command, input_path, keys, _parent, _ancestors, timeout_s = self._job
        self._data = bytearray()
        self._timed_out = False
        try:
            self._dir = tempfile.mkdtemp(prefix="moleditpy_multiwfn_")
            name = safe_input_name(input_path)
            shutil.copyfile(input_path, os.path.join(self._dir, name))
        except OSError as exc:
            self._report(ProbeResult("crash", detail=str(exc)))
            return
        process = QProcess(self)
        self._process = process
        _configure(process, command, [name, "-silent"], self._dir)
        process.readyReadStandardOutput.connect(self._on_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._timer.start(max(1, timeout_s) * 1000)
        process.start()
        process.write("".join(f"{key}\n" for key in keys).encode("ascii"))
        process.closeWriteChannel()

    def _on_output(self) -> None:
        if self._process is None:
            return
        self._data += bytes(self._process.readAllStandardOutput().data())
        if len(self._data) > _MAX_PROBE_OUTPUT:
            self._on_timeout()

    def _on_timeout(self) -> None:
        if self._process is not None and not self._timed_out:
            self._timed_out = True
            kill_tree(self._process)

    def _on_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart and self._process is not None:
            self._report(ProbeResult("crash", detail=self._process.errorString()))

    def _on_finished(self, code: int, status) -> None:
        if self._process is None or self._job is None:
            return
        self._on_output()
        text = self._data.decode(_encoding(), errors="replace").replace("\r\n", "\n")
        ok = code == 0 and status == QProcess.ExitStatus.NormalExit
        self._report(classify(text, self._job[4], self._job[5], self._timed_out, ok))

    def _report(self, result: ProbeResult) -> None:
        self._timer.stop()
        token = self._job[0] if self._job else None
        if self._process is not None:
            self._process.deleteLater()
            self._process = None
        self._job = None
        self._cleanup()
        self.done.emit(token, result)
        if self._process is None:
            self._next()

    def _cleanup(self) -> None:
        self._timer.stop()
        if self._dir:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = ""


class Session(QObject):
    """One interactive Multiwfn run whose log and files outlive it.

    Steps are ``{"menu", "item", "key"}`` (an option, found by its label) or
    ``{"text"}`` (anything else that was typed).
    """

    output = Signal(str)
    status = Signal(str)
    paused = Signal(str)  # a replay stopped; the session itself is still usable
    stepRecorded = Signal(dict)
    citationsChanged = Signal(str)
    ended = Signal(str, str)  # ok | stopped | crash, message

    QUIET_MS = 250
    MISMATCH_MS = 2000

    def __init__(
        self, command, input_path: str, run_dir: str, args=(), parent=None, about=()
    ):
        super().__init__(parent)
        self.run_dir = run_dir
        self.args = list(args)
        self.input_name = safe_input_name(input_path)
        self.steps: List[Dict[str, str]] = []
        self._pending: deque = deque()
        self._recent = ""
        self._tail = ""
        self._stopping = False
        self._closed_input = False
        self._over = False
        shutil.copyfile(input_path, os.path.join(run_dir, self.input_name))
        self._log = open(
            os.path.join(run_dir, LOG_NAME), "w", encoding="utf-8", newline="\n"
        )
        self._write_log(
            f"[Started {datetime.now():%Y-%m-%d %H:%M:%S}]\n"
            f"[Input: {os.path.abspath(input_path)}]\n"
            f"[Command: {subprocess.list2cmdline([*command, self.input_name, *args])}]\n"
            f"[Executable: {describe_executable(command[0])}]\n"
            + "".join(f"[{line}]\n" for line in about)
            + f"[System: {platform.platform()}]\n\n"
        )
        self.citations = CitationCollector()
        self._write_citations()
        self._process = QProcess(self)
        _configure(self._process, command, [self.input_name, *args], run_dir)
        self._process.readyReadStandardOutput.connect(self._on_output)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.timeout.connect(self._advance)
        self._mismatch = QTimer(self)
        self._mismatch.setSingleShot(True)
        self._mismatch.timeout.connect(self._give_up_step)

    def start(self) -> None:
        self._process.start()

    def running(self) -> bool:
        return not self._over

    def current_menu(self) -> Optional[Menu]:
        return last_menu(self._recent)

    def replay(self, steps: Sequence[Dict[str, str]]) -> None:
        self._pending.extend(dict(step) for step in steps)
        self._quiet.start(self.QUIET_MS)

    def send(self, line: str) -> None:
        if self._over or self._closed_input:
            return
        line = line.replace("\r", "").replace("\n", "")
        menu = self.current_menu()
        item = menu.by_key(line) if menu is not None else None
        if menu is not None and item is not None:
            step = {"menu": menu.title, "item": item.label, "key": item.key}
        else:
            step = {"text": line}
        self._recent = ""
        self._mismatch.stop()
        self._write_log(f"{line}\n")
        self.output.emit(f"{line}\n")
        self._process.write(f"{line}\n".encode(_encoding(), errors="replace"))
        self.steps.append(step)
        if "item" in step and self.citations.add_option(step["item"]):
            self._write_citations()
        self.stepRecorded.emit(step)

    def finish(self) -> None:
        """Close the input: Multiwfn completes what it is doing and then exits."""
        if not self._over and not self._closed_input:
            self._closed_input = True
            self._pending.clear()
            self._process.closeWriteChannel()

    def stop(self) -> None:
        if not self._over:
            self._stopping = True
            self._pending.clear()
            kill_tree(self._process)

    def shutdown(self) -> None:
        """Stop and wait, for when the window goes away."""
        self.stop()
        if not self._over:
            self._process.waitForFinished(3000)

    # -- replay -------------------------------------------------------------

    def _advance(self) -> None:
        if self._over or not self._pending or not self._recent.strip():
            return
        step = self._pending[0]
        if "item" not in step:
            self._pending.popleft()
            self.send(str(step.get("text", "")))
            return
        menu = self.current_menu()
        item = (
            menu.find(step["item"], step.get("key", "")) if menu is not None else None
        )
        if item is not None:
            self._pending.popleft()
            self.send(item.key)
        elif menu is not None:
            if not self._mismatch.isActive():
                self._mismatch.start(self.MISMATCH_MS)
        else:
            self.status.emit(f"Waiting for the menu with \u201c{step['item']}\u201d")

    def _give_up_step(self) -> None:
        if self._over or not self._pending:
            return
        label = self._pending[0].get("item", "")
        self._pending.clear()
        self.paused.emit(
            f"\u201c{label}\u201d is not in the menu Multiwfn is showing, so nothing was sent. "
            "Continue by hand in the console."
        )

    # -- process ------------------------------------------------------------

    def _write_citations(self) -> None:
        text = self.citations.as_text()
        try:
            path = os.path.join(self.run_dir, CITATION_NAME)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        except OSError:
            pass  # the window still shows them
        self.citationsChanged.emit(text)

    def _write_log(self, text: str) -> None:
        try:
            self._log.write(text)
            self._log.flush()  # a crash must not take the log with it
        except (OSError, ValueError):
            pass

    def _on_output(self) -> None:
        data = bytes(self._process.readAllStandardOutput().data())
        if not data:
            return
        text = data.decode(_encoding(), errors="replace").replace("\r\n", "\n")
        self._recent = (self._recent + text)[-_MAX_RECENT:]
        self._tail = (self._tail + text)[-8000:]
        self._write_log(text)
        self._mismatch.stop()
        if self.citations.feed(text):
            self._write_citations()
        self.output.emit(text)
        self._quiet.start(self.QUIET_MS)

    def _on_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._end(
                "crash", f"Multiwfn could not be started: {self._process.errorString()}"
            )

    def _on_finished(self, code: int, status) -> None:
        self._on_output()
        normal = status == QProcess.ExitStatus.NormalExit
        if self._stopping:
            self._end("stopped", "Stopped. Files written so far may be incomplete.")
        elif (normal and code == 0) or (
            self._closed_input and ended_by_eof(self._tail)
        ):
            note = (
                " The end-of-file message above is normal after Finish." if code else ""
            )
            self._end("ok", f"Multiwfn finished.{note}")
        else:
            self._end(
                "crash",
                f"Multiwfn ended unexpectedly (exit code {code}). "
                "The log and the files written so far are kept, but may be incomplete.",
            )

    def _end(self, outcome: str, message: str) -> None:
        if self._over:
            return
        self._over = True
        self._pending.clear()
        self._quiet.stop()
        self._mismatch.stop()
        self._write_log(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S} {message}]\n")
        self._log.close()
        self.ended.emit(outcome, message)
