#!/usr/bin/env bash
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
set -euo pipefail

# TODO support aarch64, after we support it in PyPerf
if [ "$(uname -m)" != "x86_64" ]; then
    mkdir -p /bpf_get_fs_offset /bpf_get_stack_offset
    touch /bpf_get_fs_offset/get_fs_offset
    touch /bpf_get_stack_offset/get_stack_offset
    exit 0
fi

LLVM_STRIP=llvm-strip
if ! command -v "$LLVM_STRIP" > /dev/null 2>&1 ; then
    LLVM_STRIP=llvm-strip-12
fi

LIBBPF_MAKE_FLAGS="BPFTOOL=/bpftool CLANG=clang-12 LLVM_STRIP=$LLVM_STRIP CFLAGS=-static"

# The helpers' sources are vendored in scripts/bpf_get_{fs,stack}_offset and copied to / by executable.Dockerfile.
# Upstream, each has libbpf as a git submodule; here both build against this libbpf commit.
LIBBPF_COMMIT=4f05fb027a08a8a66d03916cf6a68a91e2c720ea
git init -q /libbpf
git -C /libbpf fetch -q --depth=1 https://github.com/libbpf/libbpf.git "$LIBBPF_COMMIT"
git -C /libbpf checkout -q FETCH_HEAD
ln -s /libbpf /bpf_get_fs_offset/libbpf
ln -s /libbpf /bpf_get_stack_offset/libbpf

# shellcheck disable=SC2086
cd /bpf_get_fs_offset && make $LIBBPF_MAKE_FLAGS

# shellcheck disable=SC2086
cd /bpf_get_stack_offset && make $LIBBPF_MAKE_FLAGS
