# Vendored: bpf_get_fs_offset

- Source: https://github.com/Jongy/bpf_get_fs_offset
- Commit: 8326d39cf44845d4b643ed4267994afca8ccecb3 (tag `v0.0.2`)
- Author: Yonatan Goldschmidt
- License: MIT (see `LICENSE`)

The upstream files are copied unmodified. `LICENSE` contains the MIT notice from the
source file headers. The upstream `libbpf` submodule is not vendored:
`scripts/bcc_helpers_build.sh` fetches libbpf at the commit it pins, shared with `bpf_get_stack_offset`.
