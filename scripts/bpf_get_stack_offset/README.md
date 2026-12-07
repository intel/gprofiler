## get_stack_offset

This tiny BPF program & driver can be used to determine the offset of `task_struct->stack` in runtime, without using kernel headers.

This was a follow-up to https://github.com/Jongy/bpf_get_fs_offset.

### How it works

The driver program calls `close(2)` with 2 magic values as extra arguments (in `rsi` and `rdx`). `close(2)` ignores them, but the kernel saves all registers on syscall entry, so they are kept in the `pt_regs` struct that is stored on the kernel thread's stack.

The BPF program is triggered by this `close(2)` call, through the `syscalls:sys_enter_close` tracepoint. It scans the current `task_struct`'s memory for 16kb, and for each word, it tries to treat it as if it was the `->stack` pointer, and checks if at the expected offset from the stack base, the 2 magic values are found.

The driver then reports the found offset, or the error (none found / found more than 1 / `bpf_probe_read` error).

### Why `close(2)`

Earlier versions triggered on `write(2)`. Since Linux 6.19 (commit 2e82e256df19, "perf: tracing: Have perf system calls read user space"), syscall trace events whose arguments point to user memory, such as `write`'s `buf`, read that memory before running attached BPF programs, and those programs are no longer reliably invoked. On such kernels the BPF program never ran and the driver failed with `failed to lookup output map: -1`. `close(2)` has no pointer arguments, so its tracepoint isn't affected.
