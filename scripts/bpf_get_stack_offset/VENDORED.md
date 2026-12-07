# Vendored: bpf_get_stack_offset

- Source: https://github.com/bkammerd/bpf_get_stack_offset, branch `feature/add-support-for-kernel-6.9`
- Commit: bbfea8c980303fccea1c0020fcfdac01e592198d
- License: MIT (see `LICENSE`)

History:
- https://github.com/Jongy/bpf_get_stack_offset: original implementation by Yonatan Goldschmidt.
- https://github.com/Granulate/bpf_get_stack_offset, branch `feature/add-support-for-kernel-6.9`:
  kernel 6.9+ support (FRED stack padding) by Ron Sobol.
- https://github.com/bkammerd/bpf_get_stack_offset: kernel 6.19+ support (trigger on `close(2)`
  instead of `write(2)`) by Brandon Kammerdiener.

The upstream files are copied unmodified. `LICENSE` contains the MIT notice from the
source file headers. `.gitignore` was added to match `bpf_get_fs_offset`. The upstream `libbpf`
submodule is not vendored: `scripts/bcc_helpers_build.sh` fetches libbpf at the commit it pins,
shared with `bpf_get_fs_offset`.
