#!/usr/bin/env python3
"""Compare process-local allocator settings on the existing Clang benchmarks."""

import argparse
import csv
import os
from pathlib import Path
import re
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import time

from run import COMPILER_OPS, clang_command

GLIBC_HEAP = "mmap_max=0,trim_threshold=1073741824"
JEMALLOC_KEEP = "oversize_threshold:0,retain:true,dirty_decay_ms:-1,muzzy_decay_ms:-1"
JEMALLOC_BALANCED = ("oversize_threshold:0,retain:true,dirty_decay_ms:5000,"
                     "muzzy_decay_ms:0,background_thread:true,thp:always")

PROFILES = {
    "stock": (None, {}),
    "glibc-thp": ("glibc", "hugetlb=1"),
    "glibc-explicit": ("glibc", "hugetlb=2"),
    "glibc-threshold": ("glibc", "mmap_threshold=268435456"),
    "glibc-no-mmap": ("glibc", "mmap_max=0"),
    "glibc-trim": ("glibc", "trim_threshold=1073741824"),
    "glibc-pad": ("glibc", "top_pad=134217728"),
    "glibc-heap": ("glibc", GLIBC_HEAP),
    "glibc-heap-thp": ("glibc", GLIBC_HEAP + ",hugetlb=1"),
    "glibc-heap-pad-thp": ("glibc", GLIBC_HEAP + ",top_pad=134217728,hugetlb=1"),
    "mimalloc": ("mimalloc", {}),
    "mimalloc-keep": ("mimalloc", {"MIMALLOC_PURGE_DELAY": "-1"}),
    "mimalloc-eager": ("mimalloc", {
        "MIMALLOC_PURGE_DELAY": "-1",
        "MIMALLOC_ARENA_RESERVE": "2G",
        "MIMALLOC_ARENA_EAGER_COMMIT": "1",
        "MIMALLOC_EAGER_COMMIT": "1",
        "MIMALLOC_EAGER_COMMIT_DELAY": "0",
    }),
    "mimalloc-thp": ("mimalloc", {"MIMALLOC_ALLOW_LARGE_OS_PAGES": "1"}),
    "mimalloc-thp-keep": ("mimalloc", {
        "MIMALLOC_ALLOW_LARGE_OS_PAGES": "1", "MIMALLOC_PURGE_DELAY": "-1",
    }),
    "mimalloc-balanced": ("mimalloc", {
        "MIMALLOC_ALLOW_LARGE_OS_PAGES": "1", "MIMALLOC_PURGE_DELAY": "5000",
    }),
    "mimalloc-free": ("mimalloc", {
        "MIMALLOC_ALLOW_LARGE_OS_PAGES": "1", "MIMALLOC_PURGE_DELAY": "5000",
        "MIMALLOC_PURGE_DECOMMITS": "0",
    }),
    "mimalloc-explicit": ("mimalloc", {"MIMALLOC_RESERVE_HUGE_OS_PAGES": "1"}),
    "mimalloc3": ("mimalloc3", {}),
    "mimalloc3-keep": ("mimalloc3", {"MIMALLOC_ALLOW_THP": "2", "MIMALLOC_PURGE_DELAY": "-1"}),
    "mimalloc3-keep-no-thp": ("mimalloc3", {
        "MIMALLOC_ALLOW_THP": "0", "MIMALLOC_PURGE_DELAY": "-1",
    }),
    "mimalloc3-eager": ("mimalloc3", {
        "MIMALLOC_ALLOW_THP": "2", "MIMALLOC_PURGE_DELAY": "-1",
        "MIMALLOC_ARENA_RESERVE": "2G", "MIMALLOC_RESERVE_OS_MEMORY": "2G",
        "MIMALLOC_ARENA_EAGER_COMMIT": "1",
    }),
    "mimalloc3-balanced": ("mimalloc3", {
        "MIMALLOC_ALLOW_THP": "2", "MIMALLOC_PURGE_DELAY": "5000",
    }),
    "jemalloc": ("jemalloc", {}),
    "jemalloc-unmap": ("jemalloc", {"MALLOC_CONF": "abort_conf:true,retain:false"}),
    "jemalloc-thp": ("jemalloc", {"MALLOC_CONF": "abort_conf:true,thp:always"}),
    "jemalloc-no-oversize": ("jemalloc", {"MALLOC_CONF": "abort_conf:true,oversize_threshold:0"}),
    "jemalloc-decay-keep": ("jemalloc", {
        "MALLOC_CONF": "abort_conf:true,dirty_decay_ms:-1,muzzy_decay_ms:-1",
    }),
    "jemalloc-keep": ("jemalloc", {"MALLOC_CONF": "abort_conf:true," + JEMALLOC_KEEP}),
    "jemalloc-thp-keep": ("jemalloc", {
        "MALLOC_CONF": "abort_conf:true,thp:always," + JEMALLOC_KEEP,
    }),
    "jemalloc-balanced": ("jemalloc", {"MALLOC_CONF": "abort_conf:true," + JEMALLOC_BALANCED}),
    "tcmalloc": ("tcmalloc", {}),
    "tcmalloc-keep": ("tcmalloc", {"TCMALLOC_RELEASE_RATE": "0"}),
}
LIBRARIES = {
    "mimalloc": "libmimalloc.so.2",
    "mimalloc3": "libmimalloc.so.3",
    "jemalloc": "libjemalloc.so.2",
    "tcmalloc": "libtcmalloc_minimal.so.4",
}
FIELDS = (
    "profile", "width", "operation", "repeat_tus", "sample", "status",
    "wall_s", "user_s", "system_s", "peak_rss_kib", "minor_faults", "major_faults",
    "observed_anon_huge_kib", "observed_pte_kib", "diagnostic",
)


def profile_variables(name, allocators):
    library, config = PROFILES[name]
    if library == "glibc":
        return {"GLIBC_TUNABLES": ":".join("glibc.malloc." + entry
                                          for entry in config.split(","))}
    if library is None:
        return {}
    path = allocators / LIBRARIES[library]
    if not path.is_file():
        raise ValueError(f"missing allocator {path}")
    return {"LD_PRELOAD": str(path), **config}


def environment(variables):
    clean = {k: v for k, v in os.environ.items()
             if k not in ("GLIBC_TUNABLES", "LD_PRELOAD", "LD_DEBUG")
             and not k.startswith(("MALLOC_", "MIMALLOC_", "TCMALLOC_"))}
    return {**clean, "LC_ALL": "C", **variables}


def proc_kib(pid, filename, field):
    try:
        content = Path(f"/proc/{pid}/{filename}").read_text()
        match = re.search(rf"^{field}:\s+(\d+)\s+kB", content, re.MULTILINE)
        return int(match[1]) if match else 0
    except OSError:
        return 0


def measure(command, env, timeout, observe):
    with tempfile.TemporaryFile() as err:
        start = time.monotonic()
        child = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL,
                                 stderr=err, start_new_session=True)
        huge = pte = 0
        timed_out = False
        try:
            fd = os.pidfd_open(child.pid)
            try:
                poll = select.poll()
                poll.register(fd, select.POLLIN)
                while True:
                    remaining = timeout - (time.monotonic() - start)
                    if remaining <= 0:
                        timed_out = True
                        if not poll.poll(0):
                            try:
                                os.killpg(child.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        break
                    interval = min(remaining, 0.25) if observe else remaining
                    if poll.poll(max(1, round(interval * 1000))):
                        break
                    if observe:
                        huge = max(huge, proc_kib(child.pid, "smaps_rollup", "AnonHugePages"))
                        pte = max(pte, proc_kib(child.pid, "status", "VmPTE"))
            finally:
                os.close(fd)
        except BaseException:
            child.kill()
            child.wait()
            raise
        _, status, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        elapsed = time.monotonic() - start
        err.seek(0)
        diagnostic = err.readline().decode(errors="replace").strip()

    status = ("timeout" if timed_out else "ok" if child.returncode == 0
              else f"exit-{child.returncode}")
    if status == "ok" and "cannot be preloaded" in diagnostic:
        status = "preload-failed"
    return (status, f"{elapsed:.6f}", f"{usage.ru_utime:.6f}",
            f"{usage.ru_stime:.6f}", usage.ru_maxrss, usage.ru_minflt, usage.ru_majflt,
            huge if observe else "", pte if observe else "", diagnostic)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clang", type=Path, default=Path("build/bin/clang"))
    parser.add_argument("--allocators", type=Path,
                        default=Path.home() / ".local/lib/clang-wide-allocators")
    parser.add_argument("--profiles", nargs="+", choices=PROFILES,
                        default=["stock", "glibc-thp", "glibc-heap-thp"])
    parser.add_argument("--widths", type=int, nargs="+",
                        default=[200_000_000, 400_000_000, 1_000_000_000])
    parser.add_argument("--operations", choices=COMPILER_OPS, nargs="+", default=["mixed"])
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--repeat-tus", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=45)
    parser.add_argument("--observe", action="store_true",
                        help="separately sample /proc for THP and page tables")
    parser.add_argument("--emit", action="store_true", help="print commands instead of running")
    args = parser.parse_args()
    if not (64 <= min(args.widths) <= max(args.widths) <= 1 << 30):
        parser.error("widths must be between 64 and 1073741824")
    if min(args.samples, args.repeat_tus, args.timeout) <= 0:
        parser.error("samples, repeated inputs and timeout must be positive")
    try:
        profiles = [(name, profile_variables(name, args.allocators.resolve()))
                    for name in args.profiles]
    except ValueError as error:
        parser.error(str(error))

    writer = csv.writer(sys.stdout, lineterminator="\n")
    if not args.emit:
        writer.writerow(FIELDS)
    # Rotate profiles so the same allocator is not always measured on a cold
    # or on a recently warmed VM.
    for sample in range(1, args.samples + 1):
        offset = (sample - 1) % len(profiles)
        ordered = profiles[offset:] + profiles[:offset]
        for width in args.widths:
            for operation in args.operations:
                command = clang_command(args.clang, width, operation, "experimental",
                                        1 << 30, args.repeat_tus)
                for name, variables in ordered:
                    if args.emit:
                        unset = [arg for key in os.environ if key not in environment({})
                                 for arg in ("-u", key)]
                        print(shlex.join(["env", *unset, "LC_ALL=C",
                                          *(f"{k}={v}" for k, v in variables.items()), *command]))
                        continue
                    writer.writerow([name, width, operation, args.repeat_tus, sample,
                                     *measure(command, environment(variables),
                                              args.timeout, args.observe)])
                    sys.stdout.flush()


if __name__ == "__main__":
    main()
