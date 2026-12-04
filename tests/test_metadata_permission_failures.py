import os
from threading import Event
from typing import Any, Dict, List, Optional, Type

import pytest
from psutil import NoSuchProcess, Process
from pytest import LogCaptureFixture, MonkeyPatch

from gprofiler.exceptions import (
    CalledProcessError,
    CalledProcessTimeoutError,
    ProcessStoppedException,
    StopEventSetException,
)
from gprofiler.metadata.application_metadata import ApplicationMetadata
from gprofiler.profilers import dotnet, java, perf, python, ruby


@pytest.fixture
def process() -> Process:
    return Process(os.getpid())


def test_java_version_permission_failure_is_optional(
    monkeypatch: MonkeyPatch, process: Process, caplog: LogCaptureFixture
) -> None:
    calls: List[int] = []

    def denied_version(process: Process, stop_event: Event) -> Optional[str]:
        calls.append(process.pid)
        raise PermissionError("metadata child cannot drop credentials")

    monkeypatch.setattr(java, "get_java_version", denied_version)

    assert java.get_java_version_logged(process, Event()) is None
    assert calls == [process.pid], "a denied metadata command must not be retried with elevated credentials"
    assert "Failed to collect Java version" in caplog.text


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NoSuchProcess(12345), NoSuchProcess),
        (ProcessStoppedException(), StopEventSetException),
        (StopEventSetException(), StopEventSetException),
    ],
    ids=["process-exited", "process-stopped", "stop-requested"],
)
def test_java_version_handler_preserves_exit_and_cancellation(
    monkeypatch: MonkeyPatch, process: Process, error: Exception, expected: type
) -> None:
    def failed_version(process: Process, stop_event: Event) -> Optional[str]:
        raise error

    monkeypatch.setattr(java, "get_java_version", failed_version)

    with pytest.raises(expected):
        java.get_java_version_logged(process, Event())


@pytest.mark.parametrize(
    "error",
    [
        CalledProcessError(127, ["java", "-version"], "", "error while loading shared libraries: libjli.so"),
        CalledProcessTimeoutError(3, -9, ["java", "-version"], "", ""),
        RuntimeError("unexpected metadata implementation error"),
    ],
    ids=["missing-library", "timeout", "unexpected-error"],
)
def test_java_version_errors_are_optional(
    monkeypatch: MonkeyPatch, process: Process, error: Exception, caplog: LogCaptureFixture
) -> None:
    def failed_version(process: Process, stop_event: Event) -> Optional[str]:
        raise error

    monkeypatch.setattr(java, "get_java_version", failed_version)

    assert java.get_java_version_logged(process, Event()) is None
    assert "Failed to collect Java version" in caplog.text
    assert str(error) in caplog.text


def test_java_metadata_retains_other_fields_when_version_is_denied(monkeypatch: MonkeyPatch, process: Process) -> None:
    def denied_version(process: Process, stop_event: Event) -> Optional[str]:
        raise PermissionError("metadata executable is inaccessible after dropping credentials")

    monkeypatch.setattr(java, "get_java_version", denied_version)
    monkeypatch.setattr(java, "get_mapped_dso_elf_id", lambda process, pattern: "test-libjvm-elf")
    # ApplicationMetadata shares a cache across runtime classes. Keep this
    # artificial Python-hosted Java case local to this test.
    monkeypatch.setattr(ApplicationMetadata, "_cache", {})
    stop_event = Event()
    metadata = java.JavaMetadata(
        stop_event, java.JattachJcmdRunner(stop_event, 3), java.JavaFlagCollectionOptions.NONE
    ).get_metadata(process)

    assert metadata is not None
    assert metadata["java_version"] is None
    assert metadata["libjvm_elfid"] == "test-libjvm-elf"
    assert metadata["jvm_flags"] == []
    assert metadata["exe"] == process.exe()
    assert metadata["execfn"] and not metadata["execfn"].startswith("error:")
    assert metadata["arch"] and not metadata["arch"].startswith("error:")


def test_python_metadata_retains_other_fields_when_version_is_denied(
    monkeypatch: MonkeyPatch, process: Process, caplog: LogCaptureFixture
) -> None:
    def denied_version(
        self: ApplicationMetadata, process: Process, version_arg: str = "--version", try_stderr: bool = False
    ) -> str:
        raise PermissionError("metadata child cannot drop credentials")

    monkeypatch.setattr(python, "is_process_basename_matching", lambda process, pattern: True)
    monkeypatch.setattr(python.PythonMetadata, "get_exe_version", denied_version)
    monkeypatch.setattr(python, "get_elf_id", lambda path: "test-python-exe-elf")
    monkeypatch.setattr(python, "get_mapped_dso_elf_id", lambda process, pattern: "test-libpython-elf")
    monkeypatch.setattr(ApplicationMetadata, "_cache", {})
    metadata = python.PythonMetadata(Event()).get_metadata(process)

    assert metadata is not None
    assert metadata["python_version"] is None
    assert metadata["sys_maxunicode"] is None
    assert metadata["exe_elfid"] == "test-python-exe-elf"
    assert metadata["libpython_elfid"] == "test-libpython-elf"
    assert metadata["exe"] == process.exe()
    assert metadata["execfn"] and not metadata["execfn"].startswith("error:")
    assert metadata["arch"] and not metadata["arch"].startswith("error:")
    assert "Failed to collect Python version" in caplog.text


def test_python_unicode_permission_failure_is_optional(
    monkeypatch: MonkeyPatch, process: Process, caplog: LogCaptureFixture
) -> None:
    calls: List[Dict[str, Any]] = []

    def denied_execution(command: List[str], **kwargs: Any) -> None:
        calls.append({"command": command, **kwargs})
        raise PermissionError("metadata child cannot drop credentials")

    monkeypatch.setattr(python, "is_process_basename_matching", lambda process, pattern: True)
    monkeypatch.setattr(python, "run_process_as_target", denied_execution)

    assert python.PythonMetadata(Event())._get_sys_maxunicode(process) is None
    assert len(calls) == 1, "a denied metadata command must not be retried with elevated credentials"
    assert calls[0]["target_uid"] == process.uids().real
    assert calls[0]["target_gid"] == process.gids().real
    assert "Failed to collect Python sys.maxunicode" in caplog.text


@pytest.mark.parametrize(
    ("simple_version_check", "extended", "expected"),
    [(True, False, True), (False, False, True), (True, True, False)],
    ids=["default-policy", "version-check-disabled", "explicit-extended-policy"],
)
@pytest.mark.parametrize("version", [None, "unrecognized java -version output"], ids=["missing", "unparseable"])
def test_java_unknown_version_preserves_operator_policy(
    process: Process, simple_version_check: bool, extended: bool, expected: bool, version: Optional[str]
) -> None:
    profiler = object.__new__(java.JavaProfiler)
    profiler._simple_version_check = simple_version_check
    profiler._java_safemode = (
        [java.JavaSafemodeOptions.JAVA_EXTENDED_VERSION_CHECKS.value]
        if extended
        else java.JAVA_SAFEMODE_DEFAULT_OPTIONS
    )

    assert profiler._is_jvm_profiling_supported(process, process.exe(), version) is expected


def test_java_known_unsupported_version_is_still_rejected(process: Process) -> None:
    profiler = object.__new__(java.JavaProfiler)
    profiler._simple_version_check = True
    profiler._java_safemode = java.JAVA_SAFEMODE_DEFAULT_OPTIONS
    version = (
        'java version "1.6.0_45"\n'
        "Java(TM) SE Runtime Environment (build 1.6.0_45-b06)\n"
        "Java HotSpot(TM) 64-Bit Server VM (build 20.45-b01, mixed mode)"
    )

    assert not profiler._is_jvm_profiling_supported(process, process.exe(), version)


@pytest.mark.parametrize(
    ("collector", "key", "description", "extra_fields"),
    [
        (dotnet.DotnetMetadata, "dotnet_version", ".NET version", {}),
        (perf.GolangPerfMetadata, "golang_version", "Go version", {"stripped": True, "link": "static"}),
        (perf.NodePerfMetadata, "node_version", "Node.js version", {"link": "static"}),
        (ruby.RubyMetadata, "ruby_version", "Ruby version", {"exe_elfid": "exe-id", "libruby_elfid": "lib-id"}),
    ],
)
@pytest.mark.parametrize("version", ["test-version", None], ids=["available", "permission-denied"])
def test_version_probe_preserves_other_runtime_metadata(
    monkeypatch: MonkeyPatch,
    caplog: LogCaptureFixture,
    process: Process,
    collector: Type[ApplicationMetadata],
    key: str,
    description: str,
    extra_fields: Dict[str, Any],
    version: Optional[str],
) -> None:
    def probe() -> str:
        if version is None:
            raise PermissionError("metadata version probe is inaccessible")
        return version

    monkeypatch.setattr(ApplicationMetadata, "get_exe_version", lambda *args: probe())
    monkeypatch.setattr(ApplicationMetadata, "_cache", {})
    monkeypatch.setattr(dotnet, "is_process_basename_matching", lambda *args: True)
    monkeypatch.setattr(perf, "get_process_golang_version", lambda process: probe())
    monkeypatch.setattr(perf, "elf_is_stripped", lambda path: True)
    monkeypatch.setattr(perf, "is_statically_linked", lambda path: True)
    monkeypatch.setattr(ruby, "is_process_basename_matching", lambda *args: True)
    monkeypatch.setattr(ruby, "get_elf_id", lambda path: "exe-id")
    monkeypatch.setattr(ruby, "get_mapped_dso_elf_id", lambda *args: "lib-id")

    metadata = collector(Event()).get_metadata(process)

    assert metadata is not None
    assert metadata[key] == version
    assert metadata["exe"] == process.exe()
    for field, expected in extra_fields.items():
        assert metadata[field] == expected
    assert (f"Failed to collect {description}" in caplog.text) is (version is None)
