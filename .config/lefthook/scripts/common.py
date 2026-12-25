"""Bounded process execution and isolated Git snapshots for local checks."""

import contextlib
import hashlib
import json
import math
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple


class HookError(Exception):
    """An actionable local gate failure."""


class ProcessResult(NamedTuple):
    """Exit status and both bounded streams of a finished child (``capture_result``)."""

    returncode: int
    stdout: bytes
    stderr: bytes


# The bootstrap and failure diagnostics use the same repository-owned Lefthook pin.
LEFTHOOK_MODULE = "tools/lefthook"
LEFTHOOK = "github.com/evilmartians/lefthook/v2"
# Versions come from tool-floors.txt; Go tools retain their repository-owned pins.
TOOL_RESTORES = {
    "actionlint": "go install github.com/rhysd/actionlint/cmd/actionlint@v{floor}",
    "yamllint": "{python} -m pip install --require-hashes -r .config/hook-lint/requirements.txt",
    "shellcheck": (
        "download shellcheck v{floor} for your platform from "
        "https://github.com/koalaman/shellcheck/releases"
    ),
    "hadolint": (
        "install hadolint from a system package or "
        "https://github.com/hadolint/hadolint/releases"
    ),
    "lefthook": "go -C {module} install " + LEFTHOOK,
    "gosec": (
        "go -C {root_q} install -modfile=tools/go/go.mod "
        "github.com/securego/gosec/v2/cmd/gosec"
    ),
    "govulncheck": (
        "go -C {root_q} install -modfile=tools/go/go.mod "
        "golang.org/x/vuln/cmd/govulncheck"
    ),
}


def _shell_quote_path(value):
    """Quote a restore path for Command Prompt on Windows or the POSIX shell."""
    text = str(value)
    if os.name == "nt":
        return '"' + text + '"'
    return "'" + text.replace("'", "'\"'\"'") + "'"


def _module_restore_template(name, template, root, module):
    """Prefix the restore of a missing tools module before the install command that needs it."""
    if name == "lefthook" and not (module / "go.mod").is_file():
        module_file = "tools/lefthook/go.mod"
    elif (
        "-modfile=tools/go/go.mod" in (template or "")
        and not (root / "tools/go/go.mod").is_file()
    ):
        module_file = "tools/go/go.mod"
    else:
        return template
    return (
        f"restore {module_file} from version control (git restore -- {module_file}) "
        "and run: "
        + template
        + "; or install {name} at the floor in .config/lefthook/tool-floors.txt"
    )


def missing_tool_line(name, root=None, *, reason=None, floor=None):
    """Name the tool's failure and its restore source, keeping a supplied reason first."""
    template = TOOL_RESTORES.get(name)
    root = Path(__file__).resolve().parents[3] if root is None else Path(root)
    module = root / LEFTHOOK_MODULE
    template = _module_restore_template(name, template, root, module)
    if template is None or ("{floor}" in template and floor is None):
        template = (
            "read .config/lefthook/tool-floors.txt and install {name} for your platform"
        )
    quoted = {
        key: _shell_quote_path(value)
        for key, value in {
            "module": module,
            "python": sys.executable,
            "root_q": root,
        }.items()
    }
    restore = template.format(
        name=name,
        floor=floor,
        root=root,
        **quoted,
    )
    reason = reason or (
        f"Praetor: {name} not found on PATH; shared hook policy cannot run, call refused"
    )
    version = "version" if name == "lefthook" else "--version"
    return f"{reason}. Restore: {restore}; read-back: {name} {version}"


def require_tool(name):
    """Fail before starting a shared job when its tool is unavailable."""
    if shutil.which(name) is None:
        raise HookError(missing_tool_line(name))


KILL_TREE_TIMEOUT = 10
KILL_REAP_TIMEOUT = 0.5
READER_JOIN_TIMEOUT = 0.2
TASKKILL_NOT_FOUND = 128
# The praetor CLI runs each git or go command in a process group of its own. Asked to stop by a
# catchable signal, it forwards that signal to each command's group, waits up to its
# util.CommandWaitDelay (5 s) for them, and kills the rest
# (internal/util/command_interrupt_unix.go). STOP_GRACE outlasts that before the whole
# group is killed.
STOP_GRACE = 10
STOP_POLL = 0.05
SNAPSHOT_GIT_CONFIG = ("-c", "core.autocrlf=false")
# A commit snapshot clones without checkout or hardlinks; the source keeps a remote name of
# its own so the adopter's origin can be restored under "origin".
SNAPSHOT_CLONE = (
    "git",
    "clone",
    "--quiet",
    "--no-hardlinks",
    "--no-checkout",
    "--origin",
    "praetor-snapshot",
)
# The operating system already bounds a process environment, but the hook applies a lower
# deterministic ceiling before scanning it. Git propagates command-line `-c` values to hooks
# through GIT_CONFIG_COUNT plus indexed key/value variables or through GIT_CONFIG_PARAMETERS.
# Those settings select the outer push transport; they are not policy for nested fixture
# repositories and must not cross the isolated gate boundary.
MAX_PROCESS_ENV_ENTRIES = 4096
# One `git rev-parse` per checkout identity: two absolute paths, answered from local metadata.
# Both calls run inside a native hook's budget (see HookBudget), so each is capped low and
# stopped with a short grace: nothing they start holds a lock that needs time to release.
SESSION_GIT_TIMEOUT = 2
SESSION_GIT_GRACE = 0.5
SESSION_GIT_OUTPUT = 16 * 1024
# Git exits 128 from die(): no repository it can open from that directory.
GIT_FATAL = 128
TRANSIENT_GIT_CONFIG_KEYS = ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
TRANSIENT_GIT_CONFIG_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
MANAGED_PROCESS_ENV = {
    "CI": "true",
    "GOFLAGS": "-mod=readonly",
    "GOWORK": "off",
    "PYTHONDONTWRITEBYTECODE": "1",
}


def _kill_bounded(process, sig=signal.SIGTERM, grace=None):
    """Stop a bounded child and everything it started.

    ``run`` and ``run_bounded`` start children with ``start_new_session=True``, so on POSIX the
    whole process group is stopped -- a bounded command that forks must not leave orphans behind.
    ``stop_process_group`` asks it with ``sig`` first and kills it only after ``STOP_GRACE``.
    That call is POSIX-only: on Windows ``os.killpg`` does not exist, and the timeout path
    raised ``AttributeError`` instead of reporting that a process had exceeded its bound.

    Windows has no process group to signal, and ``Popen.kill`` terminates the direct child
    alone, so a grandchild outlived its bound (#135). ``_kill_process_tree`` runs
    ``SystemRoot\\System32\\taskkill.exe /F /T`` (never ``PATH``), always kills the direct
    child, and raises ``HookError`` if the system tree killer is missing or fails. ``grace``
    bounds the wait in place of ``STOP_GRACE`` and ``KILL_TREE_TIMEOUT``.
    """
    try:
        if hasattr(os, "killpg"):
            stop_process_group(process, sig, grace)
        else:
            _kill_process_tree(process, KILL_TREE_TIMEOUT if grace is None else grace)
    except (ProcessLookupError, PermissionError):
        pass  # The process or group already exited.


def stop_process_group(process, sig=signal.SIGTERM, grace=None):
    """Ask the process group ``process`` leads to stop with ``sig``; kill it after ``grace``.

    SIGKILL on the group of a praetor CLI ends the CLI, which cannot catch it, and misses the
    commands it runs in process groups of their own: they run on, with git's index lock held. A
    catchable signal lets the CLI forward it, so git removes its locks and the CLI waits for its
    commands before it exits. The group is killed once ``process`` and every other member have
    not exited within ``grace``, or at once when the wait itself is interrupted (a second
    Ctrl-C). ``grace`` defaults to ``STOP_GRACE``. POSIX-only.
    """
    if not _signal_group(process.pid, sig):
        return
    try:
        stopped = _await_group_exit(process, STOP_GRACE if grace is None else grace)
    except BaseException:
        _signal_group(process.pid, signal.SIGKILL)
        raise
    if not stopped:
        _signal_group(process.pid, signal.SIGKILL)


def _signal_group(pgid, sig):
    """Send ``sig`` to group ``pgid``; False once no process of ours is left in it."""
    if (
        not isinstance(pgid, int)
        or isinstance(pgid, bool)
        or pgid <= 1
        or pgid == os.getpgrp()
    ):
        return False
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _await_group_exit(process, grace):
    """Wait up to ``grace`` seconds for ``process`` and the rest of its group to exit.

    The group outlives ``process`` when ``process`` is ``go run`` and the CLI it started is
    still stopping its commands. ``process`` is reaped here; other members are reaped by the
    process they are reparented to.
    """
    deadline = time.monotonic() + grace
    for _ in range(math.ceil(grace / STOP_POLL) + 1):
        if process.poll() is not None and not _signal_group(process.pid, 0):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(STOP_POLL, remaining))
    return False


def _start(args, **options):
    """Start a validated non-empty argv for the checkpoint bundle scripts.

    Every process started by the checkpoint bundle scripts (this module and checkpoint.py)
    runs here as an argument sequence with no shell, so the one call below waives ruff S603 and
    the Semgrep subprocess audit rule; the engine's exceptions list holds a dated entry for each.
    Both rules pass some further starts, such as a plain call that lists literals alone with the
    full path of its program; the engine's hook lint refuses a second subprocess call written in
    these scripts. The noqa also lists E501, because the Semgrep rule id alone is longer than a
    line, and RUF100.
    """
    if isinstance(args, (str, bytes, bytearray)):
        raise HookError(
            "checkpoint process argv must be an argument sequence, not str or bytes"
        )
    argv = list(args)
    if not argv:
        raise HookError("checkpoint process argv must not be empty")
    return subprocess.Popen(  # noqa: S603, E501, RUF100 2026-12-19  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit - 2026-12-24 argv from tracked hook code without a shell
        argv, shell=False, **options  # nosec B603  # noqa: E501, RUF100 2026-12-25  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-tainted-env-args.dangerous-subprocess-use-tainted-env-args - 2026-12-25 argv from tracked hook code without a shell
    )


def _system_taskkill():
    """Return SystemRoot\\System32\\taskkill.exe, refusing an unset or unsafe SystemRoot."""
    root = os.environ.get("SystemRoot", "")
    if not root or not root.isprintable():
        raise HookError(
            "SystemRoot is unset or invalid, so system taskkill.exe cannot be located"
        )
    candidate = Path(root)
    if not candidate.is_absolute() or os.pardir in candidate.parts:
        raise HookError(
            "SystemRoot is not a clean absolute path, so system taskkill.exe cannot be located"
        )
    return str(candidate / "System32" / "taskkill.exe")


def _valid_tree_pid(pid):
    """Return True when pid is an integer above 1 and neither this process nor its group."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    return pid != os.getpid() and not (hasattr(os, "getpgrp") and pid == os.getpgrp())


def _run_tree_killer(killer, pid, timeout, *, poll=None):
    """Check taskkill's status before the direct kill can change the child's state."""
    try:
        tree = _start(
            [killer, "/F", "/T", "/PID", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            code = tree.wait(timeout=timeout)
        except BaseException:
            reap = min(timeout / 2, KILL_REAP_TIMEOUT)
            with contextlib.suppress(OSError):
                tree.kill()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                tree.wait(timeout=reap)
            raise
        if code == TASKKILL_NOT_FOUND and poll is not None and poll() is not None:
            return
    except FileNotFoundError as error:
        raise HookError(
            f"missing system taskkill.exe at {killer}; "
            "child process tree could not be stopped"
        ) from error
    except (OSError, subprocess.SubprocessError) as error:
        raise HookError(
            f"system taskkill.exe at {killer} failed ({type(error).__name__}); "
            "child process tree could not be stopped"
        ) from error
    if code:
        raise HookError(
            f"system taskkill.exe exited {code} for PID {pid}; "
            "child process tree could not be stopped"
        )


def _kill_process_tree(process, timeout=KILL_TREE_TIMEOUT):
    """Stop a child and descendants via SystemRoot\\System32\\taskkill.exe."""
    pid = process.pid
    if not _valid_tree_pid(pid):
        raise HookError(
            f"invalid target PID {pid!r}; child process tree could not be stopped"
        )
    try:
        _run_tree_killer(_system_taskkill(), pid, timeout, poll=process.poll)
    finally:
        with contextlib.suppress(OSError):
            process.kill()


def _note_stop_failure(primary, failure):
    """Attach a cleanup failure to an interrupt or exit that must stay the error."""
    # Python 3.10 has no exception notes, and no interpreter prints those of a SystemExit.
    if hasattr(primary, "add_note") and not isinstance(primary, SystemExit):
        primary.add_note(f"hook cleanup failed: {failure}")
        return
    with contextlib.suppress(OSError, ValueError):
        print(f"hook cleanup failed: {failure}", file=sys.stderr)


def _report_stop_failure(primary, failure):
    """Raise a cleanup failure behind its cause; never replace an interrupt or exit."""
    if primary is None:
        raise failure
    if not isinstance(primary, Exception):
        _note_stop_failure(primary, failure)
        return
    if isinstance(primary, subprocess.TimeoutExpired):
        command = [primary.cmd] if isinstance(primary.cmd, str) else list(primary.cmd)
        primary = _command_timeout(command, primary.timeout)
    raise HookError(f"{primary}; {failure}") from primary


def _stop_bounded(process, grace=None):
    """Stop and reap within twice the grace, preserving the exception that triggered cleanup."""
    primary = sys.exc_info()[1]
    sig = signal.SIGINT if isinstance(primary, KeyboardInterrupt) else signal.SIGTERM
    deadline = None if grace is None else time.monotonic() + 2 * grace
    failure = None
    try:
        _kill_bounded(process, sig, grace=grace)
    except (HookError, OSError, subprocess.SubprocessError) as error:
        failure = error
    finally:
        limit = (
            5 if deadline is None else max(0, min(grace, deadline - time.monotonic()))
        )
        reap_error = None
        try:
            process.wait(timeout=limit)
        except (OSError, subprocess.TimeoutExpired) as error:
            reap_error = error
        except BaseException as interrupt:
            if failure is not None:
                _note_stop_failure(interrupt, failure)
            raise
    if reap_error is not None:
        prefix = f"{failure}; " if failure else ""
        failure = HookError(
            f"{prefix}could not reap child PID {process.pid} ({type(reap_error).__name__})"
        )
    if failure is not None:
        _report_stop_failure(primary, failure)


# The thread that may still wait on a pipe of a child. ``Popen.communicate`` starts these on
# Windows. From 3.13.10 and 3.14.1 on it writes stdin from one as well, named with an underscore.
# The collector below uses the same two names for output.
PIPE_THREADS = (
    ("stdin", "_stdin_thread"),
    ("stdout", "stdout_thread"),
    ("stderr", "stderr_thread"),
)


def _close_pipes(process):
    """Close the child's pipes, except one whose thread still waits in a read or a write.

    On Windows the C runtime locks a descriptor for the whole of a blocking read or write and
    close takes the same lock, so closing here would last until the last holder of the pipe
    ends, a grandchild that inherited stdout for example. Such a pipe is left to its thread: a
    daemon that keeps the stream referenced, so neither this process nor its exit waits for it.
    """
    deadline = time.monotonic() + READER_JOIN_TIMEOUT
    for name, thread in PIPE_THREADS:
        stream = getattr(process, name)
        reader = getattr(process, thread, None)
        if stream is None:
            continue
        # A thread without an identity was never started: an interrupt came in between.
        if isinstance(reader, threading.Thread) and reader.ident is not None:
            reader.join(max(0.0, deadline - time.monotonic()))
            if reader.is_alive():
                continue
        with contextlib.suppress(OSError):
            stream.close()


@contextlib.contextmanager
def _managed_child(process, grace=None):
    """Collectors reap on success. Close pipes without Popen.__exit__'s untimed wait."""
    try:
        yield process
    except BaseException:
        _stop_bounded(process, grace)
        raise
    finally:
        _close_pipes(process)


class _SharedBound:
    """Output two reader threads collect under one byte limit."""

    def __init__(self, maximum):
        """Initialize the shared output buffers and reader synchronization state."""
        self.maximum = maximum
        self.output = {"stdout": bytearray(), "stderr": bytearray()}
        self.total = 0
        self.exceeded = False
        self.finished = 0
        self.changed = threading.Condition()

    def add(self, key, chunk):
        """Record a chunk; False once the limit is passed and reading must stop."""
        with self.changed:
            self.total += len(chunk)
            if self.total > self.maximum:
                self.exceeded = True
                self.changed.notify_all()
                return False
            self.output[key].extend(chunk)
            return True

    def finish(self):
        """Record a completed reader and wake the output collector."""
        with self.changed:
            self.finished += 1
            self.changed.notify_all()


def _drain(stream, key, bound):
    """Drain one process stream into the shared bounded output buffer."""
    # Every read consumes at least one byte or observes EOF, so maximum + 2 reads is enough.
    try:
        for _ in range(bound.maximum + 2):
            chunk = os.read(stream.fileno(), min(65536, bound.maximum + 1))
            if not chunk or not bound.add(key, chunk):
                return
    except OSError:
        return  # The pipe closed because the process was stopped.
    finally:
        bound.finish()


def _command_timeout(args, timeout):
    """Name the original limit and bounded command words, excluding directory paths."""
    words = [str(word).replace("\\", "/").rsplit("/", 1)[-1][:80] for word in args[:4]]
    command = " ".join(words)[:240]
    return HookError(f"checkpoint command timed out after {timeout:g} s: {command}")


def _wait_rest(process, deadline, timeout):
    """Reap a child whose output ended, in the time left; an error names the whole limit."""
    try:
        process.wait(timeout=max(0.001, deadline - time.monotonic()))
    except subprocess.TimeoutExpired as error:
        error.timeout = timeout
        raise


def _bounded_output_threaded(process, timeout, maximum):
    """Collect both bounded output streams where select() cannot wait on pipes.

    On Windows ``selectors`` accepts only sockets, so registering a child's pipes raised
    ``OSError`` and every bounded command failed before it produced a byte -- including each git
    call the checkpoint planner makes. Each pipe is drained by its own thread instead, under the
    same shared byte limit and deadline; a reader never blocks the process on a full pipe, and a
    limit or deadline breach is raised for the caller to stop the process, as on POSIX.
    """
    deadline = time.monotonic() + timeout
    bound = _SharedBound(maximum)
    for stream, key in ((process.stdout, "stdout"), (process.stderr, "stderr")):
        reader = threading.Thread(target=_drain, args=(stream, key, bound), daemon=True)
        setattr(
            process, f"{key}_thread", reader
        )  # _close_pipes leaves a pipe to a live reader
        reader.start()
    with bound.changed:
        done = bound.changed.wait_for(
            lambda: bound.exceeded or bound.finished == 2,
            timeout=max(0.0, deadline - time.monotonic()),
        )
        if bound.exceeded:
            raise HookError("checkpoint command output exceeded its byte limit")
        if not done:
            raise _command_timeout(process.args, timeout)
    _wait_rest(process, deadline, timeout)
    return bytes(bound.output["stdout"]), bytes(bound.output["stderr"])


def _bounded_output(process, timeout, maximum):
    """Collect both streams under a shared limit and deadline using a selector."""
    deadline = time.monotonic() + timeout
    output = {"stdout": bytearray(), "stderr": bytearray()}
    total = 0
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")
        # Every iteration either consumes a byte, observes EOF, or waits to deadline.
        for _ in range(maximum + 3):
            if not selector.get_map():
                _wait_rest(process, deadline, timeout)
                return bytes(output["stdout"]), bytes(output["stderr"])
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _command_timeout(process.args, timeout)
            events = selector.select(remaining)
            if not events:
                raise _command_timeout(process.args, timeout)
            for key, _mask in events:
                chunk = os.read(key.fileobj.fileno(), min(65536, maximum - total + 1))
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                total += len(chunk)
                if total > maximum:
                    raise HookError("checkpoint command output exceeded its byte limit")
                output[key.data].extend(chunk)
    raise HookError("checkpoint command exceeded its read bound")


def _spawn_bounded(args, cwd, env):
    """Start args in a session of its own, stdin closed and both streams piped."""
    return _start(
        args,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def run_bounded(
    args,
    cwd=None,
    *,
    timeout=10,
    max_output=1024 * 1024,
    env=None,
    allowed=(0,),
    grace=None,
    capture_result=False,
):
    """Return bounded stdout and enforce allowed statuses by default.

    ``capture_result`` exposes status and both streams for local checks with safe stderr.
    ``grace`` bounds cleanup when a child overruns.
    """
    if not 0 < timeout <= 60 or not 0 < max_output <= 1024 * 1024:
        raise HookError("invalid checkpoint process bounds")
    collect = _bounded_output_threaded if os.name == "nt" else _bounded_output
    try:
        with _managed_child(_spawn_bounded(args, cwd, env), grace) as process:
            stdout, stderr = collect(process, timeout, max_output)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise _process_error(args, timeout, error) from error
    status = process.returncode
    if capture_result:
        return ProcessResult(status, stdout, stderr)
    if status not in allowed:
        raise HookError(f"{args[0]} exited {status}; checkpoint unverified")
    return stdout


def _process_error(args, timeout, error):
    """The HookError run_bounded raises for a spawn or wait failure of args."""
    if isinstance(error, subprocess.TimeoutExpired):
        return _command_timeout(args, timeout)
    if isinstance(error, FileNotFoundError) and error.filename == "lefthook":
        return HookError(missing_tool_line("lefthook"))
    return HookError(f"{args[0]} checkpoint process failed ({type(error).__name__})")


def run(
    args, cwd=None, *, data=None, timeout=180, capture=True, env=None, allowed=(0,)
):
    """Execute argv without a shell; preserve failures and bound every process."""
    settings = dict(os.environ if env is None else env)
    settings["PYTHONDONTWRITEBYTECODE"] = MANAGED_PROCESS_ENV["PYTHONDONTWRITEBYTECODE"]
    try:
        process = _start(
            args,
            cwd=cwd,
            env=settings,
            start_new_session=True,
            # Windows communicate() readers can still hold a buffered pipe lock on timeout.
            bufsize=0 if os.name == "nt" else -1,
            stdin=subprocess.PIPE if data is not None else None,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
        )
        with _managed_child(process):
            stdout, stderr = process.communicate(input=data, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise HookError(f"{args[0]}: {error}") from error
    if process.returncode not in allowed:
        output = (stdout or b"") + (stderr or b"")
        raise HookError(
            f"{' '.join(map(str, args))} exited {process.returncode}\n"
            + output.decode(errors="replace")
        )
    return stdout or b""


def git(*args, cwd=None, env=None, allowed=(0,)):
    """Run git with args; allowed lists the exit codes that are not failures."""
    return run(["git", *args], cwd=cwd, env=env, allowed=allowed)


def resolved_relative_to(path, root):
    """Return ``path`` relative to ``root``, resolving both to their real filesystem form first.

    macOS presents ``/var`` and ``/tmp`` as symlinks to ``/private/var`` and ``/private/tmp``;
    Python's own ``tempfile`` module, ``go list``'s reported package directories, and a test
    fixture's own temp root each pick a side of that symlink independently. Comparing one
    resolved operand against one unresolved operand with ``Path.relative_to`` then raises
    ``ValueError`` for two paths that name the same directory. Every subpath/containment check
    in this package shares this one resolution instead of each call site deciding for itself
    whether to call ``Path.resolve()`` -- mirrors the Go-side collapse onto
    ``internal/util.ResolveExistingPath`` (#282, #135); a caller that needs a custom error
    message catches the ``ValueError`` this raises (identical to ``Path.relative_to``).
    """
    return Path(path).resolve().relative_to(Path(root).resolve())


def unresolved_relative_to(path, root):
    """Return absolute ``path`` relative to ``root``, preserving spellings below ``root``.

    ``resolved_relative_to`` follows all symlinks. Callers like checkpoint_scope.py need
    to see un-resolved paths within ``root`` to detect symlink traversals. But spelling
    matches fail above ``root`` off-Linux (macOS /var vs /private/var, Windows 8.3 names).
    Both broke when tests began sending absolute paths during due checkpoints (#461).

    We match ``root`` by filesystem identity (``os.path.samestat``) against the outermost
    ancestor of ``path`` that is that directory, returning the unresolved remainder.
    """
    candidate = Path(path)
    if not candidate.is_absolute():
        raise ValueError(f"{os.fspath(path)!r} is not an absolute path")
    if os.pardir in candidate.parts:
        raise ValueError(f"{os.fspath(path)!r} contains a parent traversal")
    try:
        target = os.stat(root)
    except OSError as err:
        raise ValueError(f"{os.fspath(root)!r} cannot be inspected") from err
    for ancestor in (*reversed(candidate.parents), candidate):
        try:
            found = os.path.samestat(os.stat(ancestor), target)
        except OSError:
            # A component that cannot be inspected is not ``root``: a file not written
            # yet, or one below a directory this user may not search. The walk goes on.
            continue
        if found:
            return candidate.relative_to(ancestor)
    raise ValueError(f"{os.fspath(path)!r} is not below {os.fspath(root)!r}")


class HookBudget:
    """One deadline every process a native hook starts takes its timeout from.

    A client cancels a command hook at its registered timeout and then lets the call through:
    Claude Code ("A timed-out command ... hook doesn't block the tool call", hooks reference,
    "Timeouts"), Gemini CLI (a timed-out hook resolves unsuccessful with no decision,
    ``HookRunner`` in packages/core/src/hooks/hookRunner.ts) and Codex (a timed-out run is an
    error, never ``should_block``, codex-rs/hooks/src/events/pre_tool_use.rs). Timeouts that
    each fit on their own can add up past that, so each step draws from one budget instead,
    and a step that finds it spent refuses rather than starting.
    """

    def __init__(self, seconds):
        """Set the monotonic deadline shared by this hook's commands."""
        self.expires = time.monotonic() + seconds

    def timeout(self, cap):
        """Seconds the next process may run: ``cap``, or what is left of the budget if less."""
        left = self.expires - time.monotonic()
        if left <= 0:
            raise HookError("native hook budget spent before the check could run")
        return min(cap, left)


def refuse_after(seconds, refuse):
    """Start a timer that ends this process with ``refuse()``'s exit code after ``seconds``.

    A budget bounds each process a hook starts, not every wait the hook makes: a child in
    uninterruptible sleep on a stalled file system outlives SIGKILL, and reaping it blocks, as
    can a ``stat`` of the session directory. The timer thread answers for the hook meanwhile
    and exits without unwinding the blocked thread, so a stalled host still fails closed.
    ``refuse`` returns None when the hook has already answered; the hook then exits itself.
    The caller cancels the timer once it has answered.
    """

    def expire():
        """Refuse the hook when its wall-clock watchdog expires."""
        code = refuse()
        if code is not None:
            os._exit(code)

    timer = threading.Timer(seconds, expire)
    timer.daemon = True
    timer.start()
    return timer


def _checkout_identity(directory, budget):
    """Return the resolved toplevel and Git common directory of the checkout holding a path.

    None when Git exits fatally there: the directory is in no repository Git can open.
    """
    raw = run_bounded(
        [
            "git",
            "rev-parse",
            "--path-format=absolute",
            "--show-toplevel",
            "--git-common-dir",
        ],
        cwd=directory,
        timeout=budget.timeout(SESSION_GIT_TIMEOUT),
        max_output=SESSION_GIT_OUTPUT,
        env=clean_env(),
        allowed=(0, GIT_FATAL),
        grace=SESSION_GIT_GRACE,
    )
    lines = os.fsdecode(raw).splitlines()
    if not lines:
        return None
    if len(lines) != 2 or not all(lines):
        raise HookError("git reported no checkout identity")
    try:
        return Path(lines[0]).resolve(), Path(lines[1]).resolve()
    except (OSError, RuntimeError) as error:
        raise HookError(
            f"checkout identity does not resolve ({type(error).__name__})"
        ) from error


def _session_directory(root, cwd):
    """The payload cwd as a directory worth asking Git about, or None to keep ``root``."""
    if not isinstance(cwd, str) or not cwd or "\0" in cwd:
        return None
    directory = Path(cwd)
    try:
        if (
            not directory.is_absolute()
            or not directory.is_dir()
            or directory.resolve() == Path(root).resolve()
        ):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return directory


def session_root(root, cwd, budget):
    """Return the checkout whose policy, ledger and batch judge a native call made from ``cwd``.

    Claude Code keeps ${CLAUDE_PROJECT_DIR} on the checkout a session started in after the
    session enters a linked worktree, while the payload's ``cwd`` follows it there (hooks
    reference, "Worktrees are different"). A linked worktree of the same repository shares
    ``root``'s Git common directory, and its own toplevel is the checkout the call works in.
    A ``cwd`` Git proves is anything else -- missing, not an absolute directory, outside any
    repository, in a submodule or another repository -- keeps ``root``, so the caller's own
    checks decide it. When Git cannot answer inside ``budget`` (a timeout, a spent budget,
    output that is no checkout identity) this raises ``HookError``, and the caller refuses the
    call instead of guessing which checkout judges it.
    """
    directory = _session_directory(root, cwd)
    if directory is None:
        return root
    own = _checkout_identity(root, budget)
    other = _checkout_identity(directory, budget)
    if own is None or other is None or other[1] != own[1] or other[0] == own[0]:
        return root
    return other[0]


def paths(raw):
    """Decode nonempty filesystem paths from NUL-separated Git output."""
    return [os.fsdecode(item) for item in raw.split(b"\0") if item]


def changed(base, head="HEAD"):
    """List paths changed between the selected Git revisions."""
    return paths(git("diff", "--name-only", "-z", "--no-renames", base, head, "--"))


def index_env():
    """Environment for reading the index Git hands the hook, without the caller's `-c` config.

    Git names the index a commit will record through GIT_INDEX_FILE: `git commit -a` points it
    at index.lock and `git commit <path>` at a next-index-*.lock, both of which differ from
    .git/index while the hook runs. The pre-commit export must read that file, so only the
    command-line configuration is removed here; GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE stay
    exactly as Git set them. clean_env() builds on this and also drops the repository selection.
    """
    env = dict(os.environ)
    if len(env) > MAX_PROCESS_ENV_ENTRIES:
        raise HookError(
            f"process environment exceeds {MAX_PROCESS_ENV_ENTRIES} entries"
        )
    # Scan a statically bounded snapshot. Removing the count and legacy aggregate disables the
    # Git config injection; removing every indexed value also keeps transport URLs and other
    # caller data out of descendant process environments.
    for key in tuple(env)[:MAX_PROCESS_ENV_ENTRIES]:
        if key in TRANSIENT_GIT_CONFIG_KEYS or key.startswith(
            TRANSIENT_GIT_CONFIG_PREFIXES
        ):
            env.pop(key, None)
    return env


def clean_env():
    """Remove inherited repository selection from the hook's index environment."""
    env = index_env()
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        env.pop(key, None)
    env.update(MANAGED_PROCESS_ENV)
    if len(env) > MAX_PROCESS_ENV_ENTRIES:
        raise HookError(
            f"process environment exceeds {MAX_PROCESS_ENV_ENTRIES} entries"
        )
    return env


# A snapshot whose hook was killed (a timeout, a cancelled push) keeps its directory: a commit
# snapshot holds a full clone, 0.6-0.7 GB. Before a new snapshot, the directories of this prefix
# that this user owns and nobody touched for SNAPSHOT_STALE_S are removed; no hook runs that long.
SNAPSHOT_PREFIX = "praetor-hook-"
SNAPSHOT_STALE_S = 3 * 60 * 60
MAX_STALE_SNAPSHOTS = 256
MAX_SNAPSHOT_REFS = 4096


def _writable_retry(function, path, _exc):
    """rmtree onexc: make the parent and the entry writable, then retry the removal once."""
    for target in (os.path.dirname(path), path):
        with contextlib.suppress(OSError):
            os.chmod(target, os.stat(target).st_mode | stat.S_IWUSR | stat.S_IXUSR)
    function(path)


def sweep_stale_snapshots(root=None, now=None):
    """Remove leaked snapshot directories in root (the temporary directory); the count removed."""
    root = Path(root or tempfile.gettempdir())
    now = time.time() if now is None else now
    removed = 0
    for entry in sorted(root.glob(SNAPSHOT_PREFIX + "*"))[:MAX_STALE_SNAPSHOTS]:
        with contextlib.suppress(OSError):
            info = entry.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or now - info.st_mtime < SNAPSHOT_STALE_S
                or (hasattr(os, "getuid") and info.st_uid != os.getuid())
            ):
                continue
            if sys.version_info >= (3, 12):
                shutil.rmtree(entry, onexc=_writable_retry)
            else:  # Python 3.10 and 3.11 (the hooks' floor) name the callback onerror
                shutil.rmtree(
                    entry, onerror=_writable_retry
                )  # pylint: disable=deprecated-argument
            removed += 1
    return removed


@contextlib.contextmanager
def snapshot(ref=None):
    """Export the exact index or commit; never stash, stage, or edit the source. Leaked snapshots of
    killed hooks are swept first (sweep_stale_snapshots)."""
    sweep_stale_snapshots()
    with tempfile.TemporaryDirectory(prefix=SNAPSHOT_PREFIX) as directory:
        dest = Path(directory)
        env = clean_env()
        if ref is None:
            _export_index(dest, env)
        else:
            _export_commit(dest, ref, env)
        yield dest


def _export_index(dest, env):
    """Write the index the commit will record into dest, as a repository of its own."""
    # Snapshot checks consume repository bytes, not the operator's checkout
    # preference. Without this pin, Windows' core.autocrlf=true rewrites LF
    # shell/YAML blobs to CRLF and the isolated gate rejects bytes absent from
    # the index it claims to inspect. The export reads the index the commit will
    # record (index_env), never the stale .git/index clean_env would select.
    git(
        *SNAPSHOT_GIT_CONFIG,
        "checkout-index",
        "--all",
        "--force",
        f"--prefix={dest}/",
        env=index_env(),
    )
    # Lefthook's validator requires a repository even though it only
    # validates configuration. This metadata belongs solely to the export.
    run(["git", "init", "--quiet", str(dest)], env=env)


def _snapshot_ref_updates(refs):
    """Build one Git stdin transaction, refusing remote refs beyond the snapshot bound."""
    entries = refs.decode().splitlines()
    if len(entries) > MAX_SNAPSHOT_REFS:
        raise HookError(f"origin exceeds {MAX_SNAPSHOT_REFS} remote-tracking refs")
    updates = []
    for line in entries[:MAX_SNAPSHOT_REFS]:
        fields = line.split(maxsplit=2)
        if len(fields) != 2:
            raise HookError(
                f"origin snapshot (limit {MAX_SNAPSHOT_REFS} remote-tracking refs): "
                f"malformed ref line {line[:200]!r}"
            )
        oid, name = fields
        updates.append(f"update {name} {oid}\n")
    return "".join(updates).encode()


def _export_commit(dest, ref, env):
    """Clone this repository into dest with origin and its refs, detached at ref."""
    source = git("rev-parse", "--show-toplevel", env=env).decode().strip()
    origin = (
        run(
            ["git", "config", "--get", "remote.origin.url"],
            env=env,
            allowed=(0, 1),
        )
        .decode()
        .strip()
    )
    refs = git(
        "for-each-ref",
        "--format=%(objectname) %(refname)",
        "refs/remotes/origin/",
        env=env,
    )
    updates = _snapshot_ref_updates(refs)
    run([*SNAPSHOT_CLONE, source, str(dest)], env=env)
    if origin:
        run(["git", "remote", "add", "origin", origin], cwd=dest, env=env)
    if updates:
        run(["git", "update-ref", "--stdin"], cwd=dest, env=env, data=updates)
    run(
        ["git", *SNAPSHOT_GIT_CONFIG, "checkout", "--quiet", "--detach", ref],
        cwd=dest,
        env=env,
    )


def present_files(directory, names):
    """Select existing regular files while refusing changed symbolic links."""
    files = []
    for name in names:
        path = directory / name
        if path.is_symlink():
            raise HookError(f"{name}: changed symlinks require explicit review")
        if path.is_file():
            files.append(name)
    return files


# Shared native checkpoint session records: Python adapters and the Go hook caller.
SESSION_ENV = "PRAETOR_CHECKPOINT_SESSION"
SESSION_INPUT_LIMIT = 1024 * 1024
MAX_WORKTREES = 512
MAX_RECORD_BYTES = 512 * 1024


def extract_session_id(payload):
    """Read session ID from agent payload without guessing."""
    if not isinstance(payload, dict):
        return None
    session_id = payload.get("session_id")
    if isinstance(session_id, str) and session_id.strip():
        return session_id.strip()
    conv_id = payload.get("conversationId")
    if isinstance(conv_id, str) and conv_id.strip():
        return conv_id.strip()
    return None


def session_hash_for(session_id):
    """Return first 16 hex chars of SHA256 of session ID. Never store raw ID."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def _git_common_dir(root, budget):
    """Resolve repository common Git directory."""
    raw = run_bounded(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root,
        env=clean_env(),
        timeout=budget.timeout(SESSION_GIT_TIMEOUT),
        max_output=SESSION_GIT_OUTPUT,
        grace=SESSION_GIT_GRACE,
    )
    return Path(raw.decode().strip()).resolve()


def _listed_worktrees(root, budget):
    """Read bounded NUL-delimited worktree listing."""
    raw = run_bounded(
        ["git", "worktree", "list", "--porcelain", "-z"],
        cwd=root,
        env=clean_env(),
        timeout=budget.timeout(SESSION_GIT_TIMEOUT),
        max_output=SESSION_INPUT_LIMIT,
        grace=SESSION_GIT_GRACE,
    )
    entries, entry = [], {}
    for part in raw.split(b"\0"):
        field = os.fsdecode(part)
        if not field:
            if entry and "path" in entry:
                entries.append(entry)
                entry = {}
            if len(entries) >= MAX_WORKTREES:
                break
            continue
        key, sep, val = field.partition(" ")
        if key == "worktree" and sep:
            entry["path"] = val
    if entry and "path" in entry and len(entries) < MAX_WORKTREES:
        entries.append(entry)
    return entries


MAX_EXTRACT_NODES = 256


def _extract_strings(data):
    """Extract string values iteratively from tool input under a scalar bound."""
    result = []
    stack = [data]
    for _ in range(MAX_EXTRACT_NODES):
        if not stack:
            break
        item = stack.pop()
        if isinstance(item, str):
            result.append(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return result


def _extract_tool_info(payload):
    """Extract tool name and tool input from payload."""
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not tool_name and isinstance(payload.get("toolCall"), dict):
        call = payload["toolCall"]
        tool_name = call.get("name")
        tool_input = call.get("args")
    return str(tool_name or ""), tool_input


def _path_matches(resolved_path_str, text):
    """Compare literal paths in tool text after resolving both filesystem spellings."""
    # Keep quoted paths with spaces intact; also find absolute operands embedded
    # in shell commands or scripts. Never execute or expand the command text.
    pattern = r"""(?<![\w./\\-])(?:"[^"]+"|'[^']+'|(?:[A-Za-z]:[/\\]|/|\\\\)[^\s'";&|<>()]+)"""
    candidates = [
        text,
        *(match.group().strip("\"'") for match in re.finditer(pattern, text)),
    ]
    for candidate in candidates:
        if not Path(candidate).is_absolute():
            continue
        try:
            resolved_relative_to(candidate, resolved_path_str)
            return True
        except (OSError, RuntimeError, ValueError):
            continue
    return False


def _is_worktree_touched(resolved, tool_name, tool_input, strings):
    """Whether worktree was touched by tool invocation."""
    if tool_name == "EnterWorktree" and isinstance(tool_input, dict):
        target = tool_input.get("name") or tool_input.get("path")
        if isinstance(target, str) and target.strip() in (resolved.name, str(resolved)):
            return True
    path_str = str(resolved)
    return any(_path_matches(path_str, s) for s in strings)


def _read_session_record(record_file):
    """Read existing worktree paths from session record file."""
    try:
        with record_file.open("rb") as stream:
            raw = stream.read(MAX_RECORD_BYTES + 1)
        if len(raw) > MAX_RECORD_BYTES:
            return set()
        data = json.loads(raw)
        if isinstance(data, list):
            return {str(Path(p).resolve()) for p in data if isinstance(p, str)}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        # Missing or malformed optional session records contribute no worktree paths.
        pass
    return set()


def _write_session_record(sessions_dir, record_file, paths):
    """Atomically write sorted bounded worktree paths to session record."""
    sessions_dir.mkdir(parents=True, exist_ok=True)
    sorted_paths = sorted(paths)[:MAX_WORKTREES]
    payload = json.dumps(sorted_paths).encode("utf-8")
    if len(payload) > MAX_RECORD_BYTES:
        raise ValueError("checkpoint session record exceeds byte bound")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=sessions_dir, delete=False) as handle:
            tmp = Path(handle.name)
            handle.write(payload)
        os.replace(tmp, record_file)
        tmp = None
    finally:
        if tmp is not None:
            # Best-effort cleanup must preserve the original atomic-write failure.
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def ensure_session_record(root, session_hash, budget):
    """Ensure session record file exists before running stop checkpoint."""
    common_dir = _git_common_dir(root, budget)
    sessions_dir = common_dir / "praetor-checkpoint" / "sessions"
    record_file = sessions_dir / f"{session_hash}.json"
    if not record_file.is_file():
        _write_session_record(sessions_dir, record_file, set())


def record_tool_worktrees(payload, root, budget):
    """Record any worktree paths touched by tool event."""
    session_id = extract_session_id(payload)
    if not session_id:
        return
    session_hash = session_hash_for(session_id)
    tool_name, tool_input = _extract_tool_info(payload)
    if not tool_input:
        return
    strings = _extract_strings(tool_input)
    common_dir = _git_common_dir(root, budget)
    sessions_dir = common_dir / "praetor-checkpoint" / "sessions"
    record_file = sessions_dir / f"{session_hash}.json"

    worktrees = _listed_worktrees(root, budget)
    touched = set()
    for entry in worktrees:
        try:
            resolved = Path(entry["path"]).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if resolved == root:
            continue
        if _is_worktree_touched(resolved, tool_name, tool_input, strings):
            touched.add(str(resolved))
    if not touched and record_file.is_file():
        return
    existing = _read_session_record(record_file) if record_file.is_file() else set()
    if touched - existing or not record_file.is_file():
        _write_session_record(sessions_dir, record_file, existing | touched)


def prepare_checkpoint_session(payload, root, budget, stopping):
    """Prepare one shared ownership record and return its hashed identity."""
    session_id = extract_session_id(payload)
    if not session_id:
        return ""
    session_hash = session_hash_for(session_id)
    if stopping:
        ensure_session_record(root, session_hash, budget)
    else:
        record_tool_worktrees(payload, root, budget)
    return session_hash
