# Runtime allocator tuning for wide constexpr evaluation

This follow-up uses the existing Clang 24 and clangd 24 binaries and the
mixed benchmark in [constexpr.cpp](constexpr.cpp). The arithmetic and
interpreters were unchanged. Tests ran on a Ryzen 7 7800X3D in WSL 2.6.1.0
with Linux 6.6.87.2, glibc 2.39, 4 KiB base pages, and about 30 GiB of guest
RAM. The original 18.04 s result was historical. Today's stock median was
11.71 s, so the comparisons below use today's controls.

## One-shot compilation

The main matrix reports medians of three serial process runs, with the
experimental constexpr interpreter and the same binary for every profile.
Times in the width columns are wall seconds. CPU, faults, and RSS are for
the billion-bit case. RSS is peak resident memory for the whole process.
The large cases in the main matrix had zero major faults.

| Profile | 200M | 400M | 1B | 1B user s | 1B system s | 1B minor faults | 1B peak RSS |
|---|---:|---:|---:|---:|---:|---:|---:|
| Stock glibc | 1.740 | 4.838 | 11.715 | 1.852 | 9.828 | 2,503,901 | 1,713 MiB |
| glibc THP | 0.424 | 1.580 | 3.617 | 1.452 | 2.037 | 46,496 | 1,712 MiB |
| glibc heap reuse | 0.678 | 1.410 | 4.806 | 1.641 | 3.156 | 764,334 | 1,713 MiB |
| glibc heap reuse + THP | 0.481 | 0.833 | 2.507 | 1.337 | 1.188 | 2,935 | 1,714 MiB |
| mimalloc 2 THP + retention | 0.368 | 0.714 | 1.704 | 1.335 | 0.297 | 2,115 | 1,732 MiB |
| mimalloc 2 THP, 5 s purge | 0.336 | 0.775 | 1.744 | 1.394 | 0.278 | 2,114 | 1,732 MiB |
| jemalloc THP + retention | 0.337 | 0.653 | 1.991 | 1.564 | 0.420 | 2,510 | 1,738 MiB |
| jemalloc THP + background decay | 0.612 | 1.062 | 2.549 | 1.421 | 1.052 | 21,026 | 1,737 MiB |
| TCMalloc minimal | 0.797 | 1.590 | 3.736 | 1.602 | 2.142 | 460,759 | 1,719 MiB |

Each metric is independently medianed. Small differences at the fast end
vary between batches. In a separate comparison, mimalloc 3 with retention,
an eagerly committed arena, and a 2 GiB arena reservation took 1.662 s at a
billion bits. Mimalloc 2 with retention took 1.883 s in that batch. The
best preload-free result was 1.881 s using glibc heap reuse, THP, and
128 MiB of top padding. [Main matrix](results/runtime/matrix.csv) ·
[Second batch](results/runtime/modern.csv)

In the final head-to-head at one billion bits, the matched stock median was
11.964 s. Jemalloc with THP and retention took **1.689 s**, retained mimalloc 2
took 1.786 s, and eager mimalloc 3 took 1.798 s. The preload-free heap-and-pad
profile took 2.387 s. Jemalloc reduced median system CPU from 9.721 s to
0.362 s, with 2,383 minor faults and 1,737 MiB peak RSS. The tuned allocators
are close enough that their order should not be treated as stable.
[Final head-to-head](results/runtime/finals.csv)

## Where the system time went

The first stock billion-bit run had about 2.50 million minor faults. At
4 KiB per fault that is about 9.55 GiB of page-sized fault events, with
address ranges potentially touched more than once. Peak RSS was only about
1.67 GiB. The experiment therefore separates live storage from the cumulative
cost of discarding and repopulating pages. A cold first sample had 17 major
faults. The repeated stock measurements had zero.

A separate billion-bit syscall trace found 118 `mmap` calls and 84
`munmap` calls. The sampled syscall wall times were about 2 ms for
`mmap` and 1.77 s for `munmap`. This puts time in resident-page teardown
as well as outside the traced syscalls. Minor faults occur while the compiler
touches memory and are absent from syscall counts. Tracer wall time also
includes observer overhead. Treat it as a cross-check on the mechanism and
the location of the cost.

A 512 MiB anonymous-memory control isolates several parts of that behavior.
The 4 KiB run spent 0.410 s of system CPU on its initial one-byte-per-page
write, 0.126 s dropping resident pages with `MADV_DONTNEED`, and 0.114 s
populating shared-zero mappings. A full resident `memset` took 44 ms of user
CPU and had zero faults. The THP run faulted in 256 mappings in place of
131,072 base pages. Fresh physical population still cost 0.456 s of system
CPU in that run. Whole-page zeroing and obtaining physical memory therefore
remain material even when fault count drops. THP dropped the resident pages
in about 2 ms of system CPU. Writable prefaulting immediately after installing
shared-zero mappings faulted at 4 KiB granularity in this experiment.
[VM control results](results/runtime/vm-pages.csv) ·
[Linux THP documentation](https://www.kernel.org/doc/html/v6.6/admin-guide/mm/transhuge.html)

The shared-zero phase exercises page-table installation without allocating
a private data page for every virtual page. Its time still includes the
kernel's prefault walk and bookkeeping. `VmPTE` is a snapshot of bytes
charged to process page tables. It does not count page-table installation
or teardown. These controls distinguish reserve, population, teardown,
and resident writes. They do not give a cycle-by-cycle split between
zeroing, page-table operations, and hypervisor work inside each fault.

After tuning, userspace copying was the largest remaining sampled cost.
In a separate userspace-only perf run, 88 of 134 samples under eager
mimalloc 3 landed in glibc's `memmove`/`memcpy` implementation. Stock had
111 of 177 samples there and 26 in `memset`. These are user-CPU samples.
They exclude the kernel's page initialization and the rest of system CPU.
[Userspace profile summary](results/runtime/perf-user.txt)

## Allocator options and page size verification

- **glibc 2.39.** Setting a static 256 MiB mmap threshold by itself was
  ineffective. In the 200M trace it traded repeated unmapping for repeated
  heap changes. Setting `trim_threshold` by itself still left the large
  allocations on the mmap path. Combining `mmap_max=0` with a 1 GiB trim
  threshold let those blocks be reused. Adding `hugetlb=1` requested THP.
  An additional 128 MiB of `top_pad` helped the 400M and 1B one-shot
  cases in the second batch. [glibc malloc tunables](https://www.sourceware.org/glibc/manual/latest/html_node/Memory-Allocation-Tunables.html)
- **Mimalloc 2.1.2 and 3.7.2.** Ubuntu's v2 library gained most from the
  large-page advice and reuse. With v2, `MIMALLOC_ALLOW_LARGE_OS_PAGES=1`
  allowed THP on this kernel even though explicit huge mappings were
  unavailable. Purge delay `-1` retains unused memory for reuse. The v3
  test used `MIMALLOC_ALLOW_THP=2`. The eager v3 profile also set
  `ARENA_RESERVE=2G`, `RESERVE_OS_MEMORY=2G`, and
  `ARENA_EAGER_COMMIT=1`. Reservation and eager commitment did not
  turn the entire virtual arena into live RSS at startup.
  [Mimalloc runtime options](https://microsoft.github.io/mimalloc/environment.html)
- **Jemalloc 5.3.0.** Retaining address space alone still permits physical
  pages to be purged and faulted back. Slow or disabled decay, disabled
  dedicated oversize routing, and `thp:always` together made it
  competitive. The balanced profile purged with background decay and
  stayed somewhat slower in the one-shot runs. At 200M, disabling only
  oversize routing still produced about 502,000 minor faults. Keeping
  pages by disabling decay brought that to about 87,000, with or without
  disabling the oversize routing. [Isolated option controls](results/runtime/isolated-options.csv)
  [Jemalloc manual](https://jemalloc.net/jemalloc.3.html)
- **TCMalloc minimal, gperftools 2.15.** Its default page heap reused
  allocations effectively with base pages. `TCMALLOC_RELEASE_RATE=0`
  reduced faults in the smaller trial. It still had a higher fault count
  than the heap-reuse and THP combinations.
  [gperftools TCMalloc](https://gperftools.github.io/gperftools/tcmalloc.html)

The kernel's THP policy was `madvise`, with 2 MiB PMD pages. Both explicit
hugetlb pools were zero. A direct `MAP_HUGETLB` probe for 2 MiB and 1 GiB
returned `ENOMEM`. The trace and live `AnonHugePages` figures distinguish
successful transparent huge pages from failed explicit requests.
`LD_DEBUG=bindings` verified that Clang and libstdc++ resolved
`malloc`, `calloc`, `free`, and C++ array allocation to the requested
allocator. Mimalloc's verbose options and jemalloc's `confirm_conf`
verified the selected settings.
[Loader verification](results/runtime/bindings.txt)

| Billion-bit profile | Observed anonymous THP | Largest observed VmPTE | mmap calls | munmap calls | MADV_HUGEPAGE calls |
|---|---:|---:|---:|---:|---:|
| Stock glibc | 0 | 3,320 KiB | 118 | 84 | 0 |
| glibc THP | 1,524 MiB | 3,372 KiB | 117 | 83 | 83 |
| glibc heap reuse + pad + THP | 1,588 MiB | 3,444 KiB | 35 | 1 | 13 |
| mimalloc 2 THP + retention | 1,688 MiB | 3,648 KiB | 49 | 1 | 3 |
| mimalloc 3 eager + THP | 1,714 MiB | 3,712 KiB | 52 | 1 | 3 |
| jemalloc THP + retention | 1,654 MiB | 3,596 KiB | 58 | 6 | 14 |
| TCMalloc minimal | 0 | 3,596 KiB | 40 | 1 | 0 |

The THP and PTE values in this table are sampled maxima in a separate run
that reads `/proc/<pid>/smaps_rollup` and `status`. The syscall counts come
from a separate ptrace run. Mimalloc 2's four explicit requests all failed
before THP succeeded. glibc's explicit mode made 84 failed hugetlb
requests at 200M. The eager mimalloc 3 profile went straight to THP.
[Live page accounting](results/runtime/observed.csv) ·
[Billion-bit syscalls](results/runtime/syscalls.csv) ·
[200M option traces](results/runtime/syscalls-200m.csv)

## Same-process reuse and clangd

Three 200M inputs in one `clang -cc1` process took 4.82 s with stock glibc,
0.91 s with glibc THP, and 0.59 s with retained mimalloc 2. This kept the
allocator alive across translation units. The LSP trial also drove the
existing clangd through a real pipe protocol using three successive edits
of the 400M benchmark. It measured time to diagnostics and then waited
eight seconds after closing the file. Background indexing and clang-tidy
were disabled for the controlled LSP test. The compile and constexpr paths
remained active.

| clangd profile | First edit | Second edit | Third edit | RSS after close and idle |
|---|---:|---:|---:|---:|
| Stock glibc | 5.45 s | 4.87 s | 4.67 s | 103 MiB |
| glibc THP | 1.22 s | 1.03 s | 0.88 s | 101 MiB |
| glibc heap reuse + THP | 0.92 s | 0.53 s | 0.53 s | 837 MiB |
| mimalloc 2 THP + retention | 1.20 s | 0.62 s | 0.54 s | 928 MiB |
| mimalloc 2 THP, 5 s purge | 1.43 s | 0.85 s | 1.03 s | 877 MiB |
| mimalloc 3 THP + retention | 0.86 s | 0.51 s | 0.52 s | 927 MiB |
| mimalloc 3 THP, 5 s purge | 0.84 s | 0.65 s | 0.81 s | 229 MiB |
| jemalloc THP + retention | 0.75 s | 0.49 s | 0.42 s | 94 MiB |
| jemalloc THP + background decay | 1.01 s | 0.56 s | 0.56 s | 94 MiB |

These are short sessions on one file. Retention can grow with different
sizes, multiple documents and worker threads. The mimalloc 2 delay did
not ensure prompt release during a quiet interval. The glibc heap-reuse
profile still held roughly 0.8 GiB after close with and without clangd's
default periodic `malloc_trim` callback. The tests preserve that default
except in the labeled comparison. [Repeated compiler inputs](results/runtime/repeat.csv) ·
[Repeated clangd edits](results/runtime/lsp.csv) ·
[clangd without periodic trim](results/runtime/lsp-no-trim.csv)

In an eight-second pause **with the file still open**, glibc THP settled
at 103 MiB RSS and background-decay jemalloc reached 96 MiB. Retained
jemalloc stayed at 815 MiB until the server shut down. Balanced mimalloc 3
stayed at 229 MiB. Background-decay jemalloc's warm edits took about
0.49–0.50 s in this run. Its RSS briefly reached 936 MiB before purging,
so the footprint during a burst is larger than the idle figure.
[Open-file idle measurements](results/runtime/lsp-open.csv)

At 32,768 and 2.8M bits, compilation was close to the process startup
floor. At 2.8M bits the three-sample median was 34 ms for stock, 21 ms
for glibc THP, and 18 ms for retained mimalloc 2. Preloaded libraries
added several MiB at this size. The small samples are a control for
gross regressions. [Small controls](results/runtime/controls.csv) ·
[Shift, population count, division and multiply controls](results/runtime/operations.csv)

## WSL2 contribution

The Hyper-V balloon driver is bound in the guest, and the kernel exposes
free page reporting. WSL documents page reporting and automatic cached
memory reclamation as VM controls. The observed batch had zero deltas
for swap-in, swap-out, major faults, direct reclaim scans, kswapd scans
and compaction stalls. It kept the same VM and kernel settings throughout.
The large improvement from allocator options alone identifies repeated
guest page population and teardown as actionable causes. Host-side page
reporting, nested translation, or host scheduling can add cost to those
paths. The guest counters cannot isolate those costs, and there was no
matched bare-metal, host ETW, or VM-policy A/B run. The installed Ubuntu
`perf` binary could count userspace events directly. Kernel sampling and
syscall tracepoints were unavailable at the existing permissions.
[WSL VM settings](https://learn.microsoft.com/windows/wsl/wsl-config) ·
[Guest counter deltas](results/runtime/guest-vmstat.txt)

## Wrapper profiles

For everyday clangd use, the glibc THP profile is the simplest tested
choice. It left about the same idle footprint as stock and preserved
glibc's normal release policy.

```bash
#!/usr/bin/env bash
ulimit -s unlimited
export GLIBC_TUNABLES=glibc.malloc.hugetlb=1
exec /home/tor/llvm-customizations/build/bin/clangd "$@"
```

For maximum one-shot performance, the final head-to-head favors jemalloc
with THP and disabled decay. The corresponding clangd wrapper is
suitable for a dedicated wide-constexpr session where holding memory
after a large edit is acceptable. To use it for a one-shot compile,
point the last line at `build/bin/clang++` and pass the same compile
arguments.

```bash
#!/usr/bin/env bash
ulimit -s unlimited
export LD_PRELOAD="$HOME/.local/lib/clang-wide-allocators/libjemalloc.so.2"
export MALLOC_CONF='abort_conf:true,thp:always,oversize_threshold:0,retain:true,dirty_decay_ms:-1,muzzy_decay_ms:-1'
exec /home/tor/llvm-customizations/build/bin/clangd "$@"
```

For a faster everyday configuration with jemalloc preloaded, use
`MALLOC_CONF='abort_conf:true,thp:always,oversize_threshold:0,retain:true,dirty_decay_ms:5000,muzzy_decay_ms:0,background_thread:true'`
in the second wrapper. The process can reuse pages during an edit burst and
release them during the pause. The preload-free glibc wrapper remains the
simpler default.

A close preload-free one-shot profile is
`GLIBC_TUNABLES=glibc.malloc.mmap_max=0:glibc.malloc.trim_threshold=1073741824:glibc.malloc.top_pad=134217728:glibc.malloc.hugetlb=1`.
Select one allocator profile at a time. All settings are inherited by
the launched process. The existing clangd wrapper was left as-is.

## Reproduce

Run from the checkout root. Use the allocator profiles listed in
[runtime.py](runtime.py). The default library directory is
`~/.local/lib/clang-wide-allocators`. The libmimalloc v2, libjemalloc,
and libtcmalloc-minimal libraries came from Ubuntu's packages. Mimalloc
v3 was built separately from upstream tag `v3.7.2` as a shared library.
LLVM and clangd were never rebuilt for this comparison.

```bash
suite=llvm/utils/benchmark-bitint

python3 "$suite/runtime.py" --samples 3 \
  --widths 200000000 400000000 1000000000 \
  --profiles stock glibc-thp glibc-heap glibc-heap-thp \
  mimalloc-thp-keep mimalloc-balanced jemalloc-thp-keep jemalloc-balanced tcmalloc

python3 "$suite/runtime.py" --observe --widths 1000000000 \
  --profiles stock glibc-thp mimalloc3-eager jemalloc-thp-keep

python3 "$suite/runtime_trace.py" \
  --profiles stock glibc-heap-pad-thp mimalloc3-eager jemalloc-thp-keep

python3 "$suite/runtime_lsp.py" --width 400000000 --edits 3 --idle 8 \
  --profiles stock glibc-thp mimalloc3-balanced jemalloc-balanced

cc -O2 "$suite/vmprobe.c" -o /tmp/wide-vmprobe
/tmp/wide-vmprobe 4k
/tmp/wide-vmprobe thp
/tmp/wide-vmprobe explicit
```

The trace runner needs permission to trace its own child. The observe mode
samples page accounting and is kept separate from uninstrumented timings.
`strace` 6.8 is in `~/.local/bin`. `perf-wsl` there selects the installed
Ubuntu tool directly, bypassing the kernel-version dispatch wrapper.
