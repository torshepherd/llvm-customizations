#!/usr/bin/env python3
"""Run one process per case and write bounded wall/CPU/RSS measurements as CSV."""

import argparse
import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile

COMPILER_OPS = (
    "empty", "declare", "convert", "shift", "add", "popcount", "sparse",
    "asymmetric", "dense", "division", "clmul", "pext", "pdep", "mixed",
    "series-product", "decode-and-broadcast",
)
APINT_OPS = (
    "convert", "shift", "bitwise", "add", "subtract", "popcount", "sparse",
    "asymmetric", "dense", "division",
    "division-near-mask", "clmul", "pext", "pdep", "series-product",
)
FIELDS = (
    "label", "mode", "width", "operation", "sample", "status", "wall_s",
    "user_s", "system_s", "peak_rss_kib", "arithmetic_s", "diagnostic",
)


def clang_command(binary, width, operation, mode, max_width=None, repeat=1):
    command = [
        str(binary.resolve()), "-cc1", "-triple", "x86_64-unknown-linux-gnu",
        "-std=c++23", "-fsyntax-only", f"-DBITS={width}",
        f"-DOP={COMPILER_OPS.index(operation)}",
    ]
    if max_width:
        command.append(f"-fexperimental-max-bitint-width={max_width}")
    if mode == "experimental":
        command.append("-fexperimental-new-constant-interpreter")
    return command + [str(Path(__file__).with_name("constexpr.cpp").resolve())] * repeat


def run(command, limit):
    with tempfile.TemporaryDirectory() as tmp:
        timing = Path(tmp, "time")
        result = subprocess.run(
            ["/usr/bin/time", "-q", "-f", "%e,%U,%S,%M", "-o", str(timing),
             "timeout", "--foreground", "--kill-after=1s", str(limit), *command],
            capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"},
        )
        metrics = timing.read_text().strip().split(",")
    diagnostic = next(
        (line for line in result.stderr.splitlines() if "error:" in line), ""
    )
    if not diagnostic and result.stderr:
        diagnostic = result.stderr.splitlines()[0]
    status = "ok" if result.returncode == 0 else f"exit-{result.returncode}"
    if result.returncode in (124, 137):
        status = "timeout-or-kill"
    return status, metrics, result.stdout.strip(), diagnostic


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    binary = parser.add_mutually_exclusive_group(required=True)
    binary.add_argument("--clang", type=Path)
    binary.add_argument("--apint", type=Path)
    parser.add_argument("--label", default="")
    parser.add_argument("--mode", choices=("old", "experimental", "both"), default="both")
    parser.add_argument("--widths", type=int, nargs="+",
                        default=[32768, 2800000, 8388608, 50000000, 200000000,
                                 400000000, 1000000000])
    parser.add_argument("--max-width", type=int,
                        help="pass the experimental frontend width option to Clang")
    parser.add_argument("--operations", nargs="+")
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--repetitions", type=int, default=1,
                        help="operations per native process")
    options = parser.parse_args()

    available = COMPILER_OPS if options.clang else APINT_OPS
    operations = options.operations or available
    for operation in operations:
        if operation not in available:
            parser.error(f"unknown operation {operation!r} for this binary")
    if min(options.widths) < 64 or max(options.widths) > 1 << 30:
        parser.error("widths must be between 64 and 1073741824 bits")
    if options.samples < 1 or options.repetitions < 1 or options.timeout <= 0:
        parser.error("sample counts, repetition counts and timeout must be positive")
    modes = ["native"]
    if options.clang:
        modes = ["old", "experimental"] if options.mode == "both" else [options.mode]
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(FIELDS)
    for mode in modes:
        for width in options.widths:
            for operation in operations:
                if operation == "empty" and width != options.widths[0]:
                    continue
                if options.clang:
                    command = clang_command(options.clang, width, operation, mode,
                                            options.max_width)
                else:
                    command = [
                        str(options.apint.resolve()), str(width), operation,
                        str(options.repetitions),
                    ]
                for sample in range(1, options.samples + 1):
                    status, metrics, stdout, diagnostic = run(command, options.timeout)
                    arithmetic = stdout if options.apint and status == "ok" else ""
                    writer.writerow([
                        options.label, mode, width, operation, sample, status,
                        *metrics, arithmetic, diagnostic,
                    ])
                    sys.stdout.flush()


if __name__ == "__main__":
    main()
