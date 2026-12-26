"""Run Multiwfn in its own process, so that its crashes stay its own."""

from __future__ import annotations

import codecs
import locale
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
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
_CHUNK = (
    128 * 1024
)  # handled per turn of the event loop, so that the window stays alive
_MAX_BACKLOG = 256 * 1024 * 1024


def safe_input_name(path: str) -> str:
    """An ASCII name without spaces: Fortran programs handle others poorly."""
    stem, ext = os.path.splitext(os.path.basename(path))
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("_.-") or "input"
    name = stem[:60] + ext
    if name.lower() in (LOG_NAME.lower(), CITATION_NAME.lower()):
        name = f"input_{name}"
    return name


def valid_steps(steps) -> bool:
    """Whether a recipe from the settings file can be replayed."""

    def valid(step) -> bool:
        if not isinstance(step, dict):
            return False
        if not all(
            isinstance(step.get(name, ""), str)
            for name in ("menu", "item", "key", "text")
        ):
            return False
        return bool(step["item"].strip()) if "item" in step else "text" in step

    return isinstance(steps, list) and bool(steps) and all(map(valid, steps))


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


def file_stamp(path: str):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


def list_outputs(run_dir: str, input_name: str, input_stamp=None) -> List[str]:
    """Relative paths of everything Multiwfn wrote, newest first.

    The input copy counts once it differs from ``input_stamp``: Multiwfn can
    export over it.
    """
    found = []
    for root, _dirs, names in os.walk(run_dir):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, run_dir)
            if rel in (LOG_NAME, CITATION_NAME):
                continue
            if rel == input_name and input_stamp in (None, file_stamp(full)):
                continue
            try:
                found.append((-os.path.getmtime(full), rel))
            except OSError:
                continue  # removed while we were looking
    return [rel for _time, rel in sorted(found)]


class FileCopy(QObject):
    """Copy a file on a thread: wavefunctions and grids can be gigabytes."""

    finished = Signal(str)  # an error message, or nothing

    def __init__(self, source: str, target: str, parent=None):
        super().__init__(parent)
        self._error = ""
        self._thread = threading.Thread(
            target=self._copy, args=(source, target), daemon=True
        )
        # Polled: the thread must not touch a QObject that may be gone by then.
        self._timer = QTimer(self)
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._poll)

    def start(self) -> None:
        self._thread.start()
        self._timer.start()

    def _copy(self, source: str, target: str) -> None:
        try:
            shutil.copyfile(source, target)
        except OSError as exc:
            self._error = str(exc)

    def _poll(self) -> None:
        if not self._thread.is_alive():
            self._timer.stop()
            self.finished.emit(self._error)


class OutputDecoder:
    """Decode output that arrives in arbitrary pieces, with CRLF turned into LF."""

    def __init__(self):
        self._decoder = codecs.getincrementaldecoder(_encoding())(errors="replace")
        self._held = ""

    def decode(self, data: bytes, final: bool = False) -> str:
        text = self._held + self._decoder.decode(data, final)
        self._held = ""
        if text.endswith("\r") and not final:
            text, self._held = text[:-1], "\r"
        return text.replace("\r\n", "\n")


def _configure(
    process: QProcess, command: Sequence[str], args: Sequence[str], cwd: str
) -> None:
    env = QProcessEnvironment.systemEnvironment()
    known = env.value("Multiwfnpath")
    if not known or not os.path.isfile(os.path.join(known, "settings.ini")):
        env.insert("Multiwfnpath", os.path.dirname(os.path.realpath(command[0])))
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
        self._dir = None
        self._copy: Optional[FileCopy] = None
        self._input_dir = None  # one copy of the input serves every probe
        self._input_key = None
        self._data = bytearray()
        self._timed_out = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    def busy(self) -> bool:
        return self._job is not None or bool(self._queue)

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
        if self._job is None:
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
        if self._copy is not None:
            self._copy.finished.disconnect(self._on_copied)
            self._copy = None
            self._input_key = None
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
        path = self._job[2]
        key = (path, file_stamp(path))
        if key == self._input_key:
            self._launch()
            return
        try:
            self._input_dir = _temporary_folder()
        except OSError as exc:
            self._report(ProbeResult("crash", detail=str(exc)))
            return
        self._input_key = key
        target = os.path.join(self._input_dir.name, safe_input_name(path))
        self._copy = FileCopy(path, target, self)
        self._copy.finished.connect(self._on_copied)
        self._copy.start()

    def _on_copied(self, error: str) -> None:
        self._copy.deleteLater()
        self._copy = None
        if error:
            self._input_key = None
            self._report(ProbeResult("crash", detail=error))
        else:
            self._launch()

    def _launch(self) -> None:
        _token, command, input_path, keys, _parent, _ancestors, timeout_s = self._job
        self._data = bytearray()
        self._timed_out = False
        try:
            self._dir = _temporary_folder()
        except OSError as exc:
            self._report(ProbeResult("crash", detail=str(exc)))
            return
        source = os.path.join(
            "..", os.path.basename(self._input_dir.name), safe_input_name(input_path)
        )
        process = QProcess(self)
        self._process = process
        _configure(process, command, [source, "-silent"], self._dir.name)
        process.readyReadStandardOutput.connect(self._on_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._timer.start(max(1, timeout_s) * 1000)
        process.start()
        if self._process is process:  # a failed start has already been reported
            process.write("".join(f"{key}\n" for key in keys).encode("ascii"))
            process.closeWriteChannel()

    def _on_output(self) -> None:
        if self._process is None:
            return
        room = _MAX_PROBE_OUTPUT - len(self._data)
        if room > 0:
            self._data += bytes(self._process.read(room).data())
        if self._process.bytesAvailable():
            self._process.skip(self._process.bytesAvailable())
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
        text = OutputDecoder().decode(bytes(self._data), final=True)
        ok = code == 0 and status == QProcess.ExitStatus.NormalExit
        self._report(classify(text, self._job[4], self._job[5], self._timed_out, ok))

    def _report(self, result: ProbeResult) -> None:
        token = self._job[0]
        if self._process is not None:
            self._process.deleteLater()
            self._process = None
        self._job = None
        self._cleanup()
        self.done.emit(token, result)
        if self._job is None:
            self._next()

    def _cleanup(self) -> None:
        self._timer.stop()
        if self._dir is not None:
            self._dir.cleanup()
            self._dir = None


def _temporary_folder() -> tempfile.TemporaryDirectory:
    # Removed with the object, so also when the window is destroyed under us.
    return tempfile.TemporaryDirectory(
        prefix="moleditpy_multiwfn_", ignore_cleanup_errors=True
    )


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
    STALL_MS = 10000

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
        self._exit = None
        self._too_much = False
        self._decoder = OutputDecoder()
        self.input_stamp = None
        self._input_copy = os.path.join(run_dir, self.input_name)
        self._copy = FileCopy(input_path, self._input_copy, self)
        self._copy.finished.connect(self._on_copied)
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
        self._stall = QTimer(self)
        self._stall.setSingleShot(True)
        self._stall.timeout.connect(self._report_stall)
        self._drain = QTimer(self)
        self._drain.setSingleShot(True)
        self._drain.timeout.connect(self._on_output)

    def start(self) -> None:
        self._copy.start()

    def _on_copied(self, error: str) -> None:
        if self._over:
            return
        if error:
            self._end("crash", f"The input file could not be copied: {error}")
            return
        self.input_stamp = file_stamp(self._input_copy)
        self._process.start()

    def running(self) -> bool:
        return not self._over

    def current_menu(self) -> Optional[Menu]:
        return last_menu(self._recent)

    def replay(self, steps: Sequence[Dict[str, str]]) -> None:
        self._pending.extend(dict(step) for step in steps)
        self._quiet.start(self.QUIET_MS)

    def send(self, line: str) -> None:
        """Send what the user typed or chose, which takes over from a replay."""
        if self._over or self._closed_input or self.input_stamp is None:
            return
        if self._pending:
            left = len(self._pending)
            self._pending.clear()
            self._mismatch.stop()
            self.paused.emit(
                f"You answered by hand, so the last {left} step(s) were not run."
            )
        self._send(line)

    def _send(self, line: str) -> None:
        line = line.replace("\r", "").replace("\n", "")
        menu = self.current_menu()
        item = menu.by_key(line) if menu is not None else None
        step = {"text": line}
        if menu is not None and item is not None:
            step = {"menu": menu.title, "item": item.label, "key": item.key}
        # Multiwfn ignores an empty line at a menu: it goes on waiting there.
        ignored = menu is not None and not line.strip()
        if not ignored:
            self._recent = ""
        self._mismatch.stop()
        self._write_log(f"{line}\n")
        self.output.emit(f"{line}\n")
        self._process.write(f"{line}\n".encode(_encoding(), errors="replace"))
        if ignored:
            return
        self.steps.append(step)
        if "item" in step and self.citations.add_option(step["item"]):
            self._write_citations()
        self.stepRecorded.emit(step)
        if self._pending:
            self._stall.start(self.STALL_MS)

    def finish(self) -> None:
        """Close the input: Multiwfn completes what it is doing and then exits."""
        if not self._over and not self._closed_input:
            self._closed_input = True
            self._drop_steps()
            self._process.closeWriteChannel()

    def stop(self) -> None:
        if not self._over:
            self._stopping = True
            self._drop_steps()
            if (
                self._process.state() == QProcess.ProcessState.NotRunning
                and self._exit is None
            ):
                self._end("stopped", "Stopped before Multiwfn was started.")
            else:
                kill_tree(self._process)

    def shutdown(self) -> None:
        """Stop and wait, for when the window goes away."""
        self.stop()
        if not self._over:
            self._process.waitForFinished(3000)
        if not self._over and self._exit is not None:
            self._drain.stop()
            self._on_output()

    # -- replay -------------------------------------------------------------

    def _drop_steps(self) -> None:
        self._pending.clear()
        self._mismatch.stop()
        self._stall.stop()

    def _advance(self) -> None:
        if self._over or not self._pending or not self._recent.strip():
            return
        step = self._pending[0]
        menu = self.current_menu()
        if "item" not in step:
            text = str(step.get("text", ""))
            if menu is not None and menu.by_key(text) is not None:
                self._pause(
                    f"The next step is the answer \u201c{text}\u201d, but Multiwfn is showing a menu, "
                    "where it would choose an option. Nothing was sent."
                )
                return
            self._pending.popleft()
            self._send(text)
            if menu is not None and not text.strip():
                self._quiet.start(self.QUIET_MS)  # no output will follow
            return
        item = (
            menu.find(step["item"], step.get("key", "")) if menu is not None else None
        )
        if item is not None:
            self._pending.popleft()
            self._send(item.key)
        elif menu is not None:
            if not self._mismatch.isActive():
                self._mismatch.start(self.MISMATCH_MS)
        else:
            self._stall.start(self.STALL_MS)
            self.status.emit(f"Waiting for the menu with \u201c{step['item']}\u201d")

    def _pause(self, reason: str) -> None:
        self._drop_steps()
        self.paused.emit(f"{reason} Continue by hand in the console.")

    def _give_up_step(self) -> None:
        if self._over or not self._pending:
            return
        label = self._pending[0].get("item", "")
        self._pause(
            f"\u201c{label}\u201d is not in the menu Multiwfn is showing, so nothing was sent."
        )

    def _report_stall(self) -> None:
        if self._pending and not self._over:
            self.status.emit(
                f"No answer from Multiwfn yet; {len(self._pending)} step(s) are waiting. "
                "It may be calculating, or waiting in one of its own windows."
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
        """Handle one piece of the output; the event loop runs before the next."""
        if self._over or self._drain.isActive():
            return
        if self._stopping:
            self._process.skip(self._process.bytesAvailable())
        elif self._process.bytesAvailable() > _MAX_BACKLOG:
            self._too_much = True
            self.stop()
            return
        data = bytes(self._process.read(_CHUNK).data())
        more = self._process.bytesAvailable() > 0
        self._take(
            self._decoder.decode(data, final=self._exit is not None and not more)
        )
        if more:
            self._drain.start(0)
        elif self._exit is not None:
            self._conclude(*self._exit)

    def _take(self, text: str) -> None:
        if not text:
            return
        self._recent = (self._recent + text)[-_MAX_RECENT:]
        self._tail = (self._tail + text)[-8000:]
        self._write_log(text)
        self._mismatch.stop()
        self._stall.stop()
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
        self._exit = (code, status)
        self._drain.stop()
        self._on_output()

    def _conclude(self, code: int, status) -> None:
        normal = status == QProcess.ExitStatus.NormalExit
        if self._too_much:
            self._end("stopped", "Stopped: Multiwfn printed more than could be shown.")
        elif self._stopping:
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
        self._drop_steps()
        self._quiet.stop()
        self._drain.stop()
        self._write_log(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S} {message}]\n")
        self._log.close()
        self.ended.emit(outcome, message)
