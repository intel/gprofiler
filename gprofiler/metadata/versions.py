#
# Copyright (C) 2022 Intel Corporation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
from threading import Event
from typing import Callable, Optional

from granulate_utils.linux.ns import get_process_nspid
from psutil import NoSuchProcess, Process

from gprofiler.exceptions import ProcessStoppedException, StopEventSetException
from gprofiler.log import get_logger_adapter
from gprofiler.utils import run_process_as_target

logger = get_logger_adapter(__name__)


def get_version_metadata(
    process: Process, probe: Callable[[Process], Optional[str]], description: str
) -> Optional[str]:
    """Collect optional version information while preserving process exit and shutdown."""
    try:
        return probe(process) or None
    except ProcessStoppedException as error:
        raise StopEventSetException from error
    except (NoSuchProcess, StopEventSetException):
        raise
    except Exception:
        logger.warning(f"Failed to collect {description}", pid=process.pid, exc_info=True)
        return None


def get_exe_version(
    process: Process,
    stop_event: Event,
    get_version_timeout: int,
    version_arg: str = "--version",
    try_stderr: bool = False,
) -> str:
    """
    Runs {process.exe()} --version in the appropriate namespace with
    least-privileged credentials derived from the target process.
    """
    target_uid = process.uids().real
    target_gid = process.gids().real
    exe_path = f"/proc/{get_process_nspid(process.pid)}/exe"

    try:
        cp = run_process_as_target(
            [exe_path, version_arg],
            target_pid=process.pid,
            target_uid=target_uid,
            target_gid=target_gid,
            stop_event=stop_event,
            timeout=get_version_timeout,
        )

    except FileNotFoundError as e:
        if not process.is_running():
            raise NoSuchProcess(process.pid)
        else:
            raise e

    stdout = cp.stdout.decode().strip()
    # return stderr if stdout is empty, some apps print their version to stderr.
    if try_stderr and not stdout:
        return cp.stderr.decode().strip()

    return stdout
