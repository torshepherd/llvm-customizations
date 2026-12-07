#!/usr/bin/env python3
"""Count and time memory syscalls in a separate, ptrace-instrumented Clang run."""

import argparse
from collections import defaultdict
import csv
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from run import COMPILER_OPS, clang_command
from runtime import PROFILES, environment, profile_variables

CALLS = "brk,mmap,munmap,mremap,madvise,mprotect,prctl"
COMPLETED = re.compile(r"(\w+)\((.*)\)\s+=\s+(.*?)\s+<([\d.]+)>$")
PROBE_ARGUMENT = re.compile(r"\b(MADV_\w+|MAP_HUGETLB|PR_SET_THP_DISABLE)\b")


def counts(lines):
    result = defaultdict(lambda: [0, 0, 0.0])
    pending = {}
    for line in lines:
        pid, _, call = line.strip().partition(" ")
        call = call.lstrip()
        if call.endswith("<unfinished ...>"):
            pending[pid] = call.removesuffix("<unfinished ...>").rstrip()
            continue
        if call.startswith("<... "):
            call = pending.pop(pid, "") + call.partition(" resumed>")[2]
        match = COMPLETED.fullmatch(call)
        if not match:
            continue
        syscall, arguments, ret, elapsed = match.groups()
        keys = [syscall] + [f"{syscall}:{arg}" for arg in set(PROBE_ARGUMENT.findall(arguments))]
        for key in keys:
            entry = result[key]
            entry[0] += 1
            entry[1] += ret.startswith("-1 ")
            entry[2] += float(elapsed)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clang", type=Path, default=Path("build/bin/clang"))
    parser.add_argument("--strace", default="strace")
    parser.add_argument("--allocators", type=Path,
                        default=Path.home() / ".local/lib/clang-wide-allocators")
    parser.add_argument("--profiles", choices=PROFILES, nargs="+", default=["stock", "glibc-thp"])
    parser.add_argument("--width", type=int, default=1_000_000_000)
    parser.add_argument("--operation", choices=COMPILER_OPS, default="mixed")
    parser.add_argument("--timeout", type=float, default=45)
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("profile", "width", "operation", "syscall", "calls", "failures", "traced_wall_s"))
    command = clang_command(args.clang, args.width, args.operation, "experimental", 1 << 30)
    for name in args.profiles:
        variables = profile_variables(name, args.allocators.resolve())
        env_arguments = [arg for k, v in variables.items() for arg in ("-E", f"{k}={v}")]
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp, "trace")
            subprocess.run([args.strace, "--kill-on-exit", "-f", "-qq", "-T", "-e", f"trace={CALLS}",
                            "-o", str(trace), *env_arguments, "--", *command],
                           env=environment({}), timeout=args.timeout, check=True)
            with trace.open() as source:
                total = counts(source)
        for event, (num, failures, elapsed) in sorted(total.items()):
            writer.writerow((name, args.width, args.operation, event, num, failures, f"{elapsed:.6f}"))
        sys.stdout.flush()


if __name__ == "__main__":
    main()
