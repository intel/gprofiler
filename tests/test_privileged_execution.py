import ctypes
import errno
import os
import shutil
import subprocess
import sys
from pathlib import Path
from subprocess import CompletedProcess
from threading import Event
from types import SimpleNamespace
from typing import Any, Dict, List, cast

import pytest
from psutil import Process
from pytest import MonkeyPatch

from gprofiler import utils
from gprofiler.metadata import versions
from gprofiler.profilers import java, python
from gprofiler.profilers.ruby import RubyMetadata


class FakeProcess:
    pid = 123

    def uids(self) -> SimpleNamespace:
        return SimpleNamespace(real=1001)

    def gids(self) -> SimpleNamespace:
        return SimpleNamespace(real=1002)

    def is_running(self) -> bool:
        return True


def make_fake_process() -> Process:
    return cast(Process, FakeProcess())


@pytest.mark.parametrize(
    ("target_uid", "expected_uid", "expected_gid"),
    [(0, 65534, 65534), (1001, 1001, 1002)],
)
def test_run_process_as_target_applies_least_privileged_credentials(
    monkeypatch: MonkeyPatch,
    target_uid: int,
    expected_uid: int,
    expected_gid: int,
) -> None:
    captured: Dict[str, Any] = {}

    def fake_run_process(cmd: List[str], **kwargs: Any) -> "CompletedProcess[bytes]":
        captured["cmd"] = cmd
        captured.update(kwargs)
        return CompletedProcess(cmd, 0, b"version", b"")

    monkeypatch.setattr(utils, "run_process", fake_run_process)
    monkeypatch.setattr(utils, "is_linux", lambda: True)
    monkeypatch.setattr(utils, "is_root", lambda: True)

    def drop_credentials(uid: int, gid: int) -> None:
        captured.update(uid=uid, gid=gid)

    def run_in_namespace(namespaces: List[str], callback: Any, target_pid: int) -> Any:
        captured.update(namespaces=namespaces, target_pid=target_pid)
        return callback()

    monkeypatch.setattr(utils, "_metadata_credentials", lambda: drop_credentials)
    monkeypatch.setattr(utils, "run_in_ns_wrapper", run_in_namespace)

    result = utils.run_process_as_target(
        ["/proc/self/exe", "--version"],
        target_pid=123,
        target_uid=target_uid,
        target_gid=1002,
        user=9999,
        group=9999,
        extra_groups=[9999],
        env={"SECRET": "inherited"},
        executable="/untrusted",
        pass_fds=(99,),
        pdeathsigger=True,
    )

    assert result.stdout == b"version"
    executable_fd = captured["pass_fds"][0]
    assert captured == {
        "cmd": ["/proc/self/exe", "--version"],
        "namespaces": ["pid", "mnt"],
        "target_pid": 123,
        "uid": expected_uid,
        "gid": expected_gid,
        "env": {"LANG": "C", "LC_ALL": "C"},
        "executable": f"/proc/self/fd/{executable_fd}",
        "pass_fds": (executable_fd,),
        "pdeathsigger": False,
    }
    with pytest.raises(OSError):
        os.fstat(executable_fd)


def test_run_process_as_target_does_not_change_credentials_when_unprivileged(
    monkeypatch: MonkeyPatch,
) -> None:
    captured: Dict[str, Any] = {}

    def fake_run_process(cmd: List[str], **kwargs: Any) -> "CompletedProcess[bytes]":
        captured.update(kwargs)
        return CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(utils, "run_process", fake_run_process)
    monkeypatch.setattr(utils, "is_linux", lambda: True)
    monkeypatch.setattr(utils, "is_root", lambda: False)

    utils.run_process_as_target(["/bin/true"], target_pid=123, target_uid=1001, target_gid=1002)

    assert captured == {"pdeathsigger": False}


@pytest.mark.parametrize(
    ("target_uid", "target_gid", "expected_uid", "expected_gid"),
    [(65534, 65534, 65534, 65534), (0, 0, 65534, 65534)],
)
@pytest.mark.skipif(os.geteuid() != 0, reason="requires permission to change child credentials")
def test_run_process_as_target_changes_child_credentials(
    target_uid: int,
    target_gid: int,
    expected_uid: int,
    expected_gid: int,
) -> None:
    result = utils.run_process_as_target(
        [
            sys.executable,
            "-c",
            "import os; print(os.getuid(), os.getgid(), os.getgroups(), os.getenv('SECRET'))",
        ],
        target_pid=os.getpid(),
        target_uid=target_uid,
        target_gid=target_gid,
        stop_event=Event(),
        timeout=3,
        env={"SECRET": "inherited"},
    )

    assert result.stdout.decode().strip() == f"{expected_uid} {expected_gid} [] None"
    assert os.geteuid() == 0


def test_get_exe_version_runs_as_target_in_target_namespaces(monkeypatch: MonkeyPatch) -> None:
    captured: Dict[str, Any] = {}

    def fake_run_process_as_target(cmd: List[str], **kwargs: Any) -> "CompletedProcess[bytes]":
        captured["cmd"] = cmd
        captured.update(kwargs)
        return CompletedProcess(cmd, 0, b"ruby 3.4.0\n", b"")

    monkeypatch.setattr(versions, "get_process_nspid", lambda pid: 7)
    monkeypatch.setattr(versions, "run_process_as_target", fake_run_process_as_target)

    stop_event = Event()
    result = versions.get_exe_version(make_fake_process(), stop_event, 3)

    assert result == "ruby 3.4.0"
    assert captured == {
        "cmd": ["/proc/7/exe", "--version"],
        "target_uid": 1001,
        "target_gid": 1002,
        "stop_event": stop_event,
        "timeout": 3,
        "target_pid": 123,
    }


def test_isolation_failure_does_not_execute_target(monkeypatch: MonkeyPatch) -> None:
    opened_fds: List[int] = []
    real_open = os.open

    def record_open(path: str, flags: int) -> int:
        fd = real_open(path, flags)
        opened_fds.append(fd)
        return fd

    def deny_credentials(uid: int, gid: int) -> None:
        raise PermissionError("cannot set no_new_privs")

    monkeypatch.setattr(utils, "is_linux", lambda: True)
    monkeypatch.setattr(utils, "is_root", lambda: True)
    monkeypatch.setattr(os, "open", record_open)
    monkeypatch.setattr(utils, "_metadata_credentials", lambda: deny_credentials)
    monkeypatch.setattr(utils, "run_in_ns_wrapper", lambda namespaces, callback, target_pid: callback())
    monkeypatch.setattr(utils, "run_process", lambda *args, **kwargs: pytest.fail("executed without isolation"))

    with pytest.raises(PermissionError, match="cannot set no_new_privs"):
        utils.run_process_as_target([sys.executable, "--version"], target_pid=123, target_uid=1001, target_gid=1002)

    assert len(opened_fds) == 1
    with pytest.raises(OSError):
        os.fstat(opened_fds[0])


@pytest.mark.parametrize(
    ("arch", "pointer_size"),
    [("riscv64", 8), ("x86_64", 4), ("aarch64", 4), ("", 8)],
)
def test_unknown_credential_abi_stops_before_launch(monkeypatch: MonkeyPatch, arch: str, pointer_size: int) -> None:
    monkeypatch.setattr(os, "uname", lambda: SimpleNamespace(machine=arch))
    monkeypatch.setattr(ctypes, "sizeof", lambda obj: pointer_size)
    monkeypatch.setattr(utils, "is_linux", lambda: True)
    monkeypatch.setattr(utils, "is_root", lambda: True)
    monkeypatch.setattr(utils, "run_process", lambda *args, **kwargs: pytest.fail("executed for an unsupported ABI"))
    utils._metadata_credentials.cache_clear()
    with pytest.raises(OSError) as exc:
        utils.run_process_as_target([sys.executable, "--version"], target_pid=os.getpid(), target_uid=1, target_gid=1)
    assert exc.value.errno == errno.ENOTSUP


@pytest.mark.skipif(os.geteuid() != 0 or shutil.which("gcc") is None, reason="requires root and gcc")
@pytest.mark.parametrize(
    ("target_uid", "target_gid", "setuid"),
    [(1000, 1000, False), (65534, 65534, False), (0, 0, False), (1000, 1000, True), (0, 0, True)],
)
@pytest.mark.parametrize("collector", ["ruby", "python-version", "python-maxunicode", "java"])
def test_real_metadata_execution_is_unprivileged(
    tmp_path_world_accessible: Path,
    monkeypatch: MonkeyPatch,
    target_uid: int,
    target_gid: int,
    setuid: bool,
    collector: str,
) -> None:
    source = Path(__file__).parent / "containers/privileged_execution/target.c"
    basename = "java" if collector == "java" else "ruby-privilege-probe" if collector == "ruby" else "python3"
    executable = tmp_path_world_accessible / basename
    subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(executable), str(source)], check=True)
    executable.chmod(0o4755 if setuid else 0o755)
    monkeypatch.setenv("GPROFILER_PRIVDROP_SECRET", "must-not-leak")
    parent_status = Path("/proc/self/status").read_text()
    parent_no_new_privs = next(line for line in parent_status.splitlines() if line.startswith("NoNewPrivs:"))

    target = subprocess.Popen([str(executable)], user=target_uid, group=target_gid, extra_groups=[])
    try:
        process = Process(target.pid)
        # Popen's exec handshake has finished; verify the target's actual
        # credentials rather than assuming the launcher applied them.
        assert process.uids().real == target_uid
        assert process.uids().effective == (
            0 if setuid else target_uid
        ), "setuid probes require a filesystem without nosuid; set TMPDIR or --basetemp accordingly"
        assert process.gids().real == target_gid
        stop_event = Event()
        if collector == "java":
            output = java.get_java_version(process, stop_event)
        elif collector == "python-maxunicode":
            output = python.PythonMetadata(stop_event)._get_sys_maxunicode(process)
        elif collector == "python-version":
            output = python.PythonMetadata(stop_event)._get_python_version(process)
        else:
            output = RubyMetadata(stop_event)._get_ruby_version(process)

        expected_uid = target_uid if target_uid != 0 else 65534
        expected_gid = target_gid if target_uid != 0 else 65534
        assert output == (
            f"uid={expected_uid} euid={expected_uid} gid={expected_gid} egid={expected_gid} groups="
            " capprm=0000000000000000 capeff=0000000000000000 capamb=0000000000000000"
            " nonewprivs=1 secret=unset"
        )
        parent_status_after = Path("/proc/self/status").read_text()
        assert parent_no_new_privs in parent_status_after.splitlines()
    finally:
        target.kill()
        target.wait()
        executable.unlink()
        java.get_java_version.cache_clear()


def test_get_java_version_runs_as_target(monkeypatch: MonkeyPatch) -> None:
    captured: Dict[str, Any] = {}

    def fake_run_process_as_target(cmd: List[str], **kwargs: Any) -> "CompletedProcess[bytes]":
        captured["cmd"] = cmd
        captured.update(kwargs)
        return CompletedProcess(cmd, 0, b"", b'openjdk version "21.0.7"\n')

    java.get_java_version.cache_clear()
    monkeypatch.setattr(java, "_get_process_ns_java_path", lambda process: "/proc/7/exe")
    monkeypatch.setattr(java, "run_process_as_target", fake_run_process_as_target)

    stop_event = Event()
    result = java.get_java_version(make_fake_process(), stop_event)

    assert result == 'openjdk version "21.0.7"'
    assert captured == {
        "cmd": ["/proc/7/exe", "-version"],
        "target_uid": 1001,
        "target_gid": 1002,
        "stop_event": stop_event,
        "timeout": 5,
        "target_pid": 123,
    }


def test_get_sys_maxunicode_runs_as_target(monkeypatch: MonkeyPatch) -> None:
    captured: Dict[str, Any] = {}

    def fake_run_process_as_target(cmd: List[str], **kwargs: Any) -> "CompletedProcess[bytes]":
        captured["cmd"] = cmd
        captured.update(kwargs)
        return CompletedProcess(cmd, 0, b"1114111\n", b"")

    monkeypatch.setattr(python, "is_process_basename_matching", lambda process, pattern: True)
    monkeypatch.setattr(python, "get_process_nspid", lambda pid: 7)
    monkeypatch.setattr(python, "run_process_as_target", fake_run_process_as_target)

    stop_event = Event()
    metadata = python.PythonMetadata(stop_event)
    result = metadata._get_sys_maxunicode(make_fake_process())

    assert result == "1114111"
    assert captured == {
        "cmd": ["/proc/7/exe", "-S", "-c", "import sys; print(sys.maxunicode)"],
        "target_uid": 1001,
        "target_gid": 1002,
        "stop_event": stop_event,
        "timeout": 3,
        "target_pid": 123,
    }
