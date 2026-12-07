#!/usr/bin/env python3
"""Measure allocator retention across real clangd edits and document close."""

import argparse
import csv
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

from run import COMPILER_OPS
from runtime import PROFILES, environment, proc_kib, profile_variables


class LSP:
    def __init__(self, child):
        self.child = child
        self.buffer = b""

    def send(self, method, params=None, request_id=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if request_id is not None:
            message["id"] = request_id
        body = json.dumps(message).encode()
        self.child.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        self.child.stdin.flush()

    def receive_until(self, condition, timeout):
        deadline = time.monotonic() + timeout
        fd = self.child.stdout.fileno()
        while True:
            header, separator, body = self.buffer.partition(b"\r\n\r\n")
            if separator:
                fields = dict(line.lower().split(b":", 1) for line in header.split(b"\r\n"))
                size = int(fields[b"content-length"])
                if len(body) >= size:
                    message = json.loads(body[:size])
                    self.buffer = body[size:]
                    if condition(message):
                        return message
                    if message.get("method") and "id" in message:
                        response = json.dumps({"jsonrpc": "2.0", "id": message["id"],
                                               "result": None}).encode()
                        self.child.stdin.write(
                            f"Content-Length: {len(response)}\r\n\r\n".encode() + response
                        )
                        self.child.stdin.flush()
                    continue
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                raise TimeoutError("waiting for a clangd response")
            data = os.read(fd, 65536)
            if not data:
                raise RuntimeError("clangd closed its output")
            self.buffer += data


def row(writer, name, width, phase, child, seconds, errors):
    stat = Path(f"/proc/{child.pid}/stat").read_text().rsplit(")", 1)[1].split()
    hz = os.sysconf("SC_CLK_TCK")
    writer.writerow((name, width, phase, f"{seconds:.6f}", errors,
                     proc_kib(child.pid, "status", "VmRSS"),
                     proc_kib(child.pid, "status", "VmHWM"),
                     proc_kib(child.pid, "status", "VmPTE"),
                     proc_kib(child.pid, "smaps_rollup", "AnonHugePages"),
                     stat[7], stat[9], int(stat[11]) / hz, int(stat[12]) / hz))
    sys.stdout.flush()


def experiment(writer, name, args, variables):
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        source = directory / "bench.cpp"
        original = Path(__file__).with_name("constexpr.cpp").read_text()
        source.write_text(original)
        (directory / "compile_flags.txt").write_text(
            f"-std=c++23\n-DBITS={args.width}\n-DOP={COMPILER_OPS.index('mixed')}\n"
            "-fexperimental-max-bitint-width=1073741824\n-fexperimental-new-constant-interpreter\n"
        )
        uri = source.as_uri()
        common = {"uri": uri}
        command = [str(args.clangd.resolve()), "--enable-config=false", "--background-index=false",
                   "--clang-tidy=false", "--log=error", "-j=2"]
        if args.no_trim:
            command.append("--malloc-trim=false")
        with tempfile.TemporaryFile() as stderr, subprocess.Popen(
            command, env=environment(variables), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=stderr,
        ) as child:
            lsp = LSP(child)
            try:
                lsp.send("initialize", {"processId": os.getpid(), "rootUri": directory.as_uri(),
                                        "capabilities": {"textDocument": {
                                            "publishDiagnostics": {"versionSupport": True}
                                        }}}, 1)
                lsp.receive_until(lambda m: m.get("id") == 1, args.timeout)
                lsp.send("initialized", {})
                for version in range(1, args.edits + 1):
                    start = time.monotonic()
                    # A real text change invalidates the AST while preserving
                    # the constexpr workload and the preamble.
                    text = original + f"\n// Revision {version}\n"
                    document = {**common, "version": version}
                    if version == 1:
                        method = "textDocument/didOpen"
                        params = {"textDocument": {**document, "languageId": "cpp", "text": text}}
                    else:
                        method = "textDocument/didChange"
                        params = {"textDocument": document, "contentChanges": [{"text": text}],
                                  "wantDiagnostics": True}
                    lsp.send(method, params)
                    def matches(message):
                        if message.get("method") != "textDocument/publishDiagnostics":
                            return False
                        diagnostics = message["params"]
                        return diagnostics["uri"] == uri and diagnostics.get("version", version) == version

                    result = lsp.receive_until(matches, args.timeout)
                    errors = sum(d.get("severity", 1) == 1 for d in result["params"]["diagnostics"])
                    row(writer, name, args.width, f"edit-{version}", child,
                        time.monotonic() - start, errors)
                    if errors:
                        raise RuntimeError(json.dumps(result["params"]["diagnostics"]))

                start = time.monotonic()
                if not args.keep_open:
                    lsp.send("textDocument/didClose", {"textDocument": common})
                time.sleep(args.idle)
                row(writer, name, args.width, "open-idle" if args.keep_open else "closed-idle", child,
                    time.monotonic() - start, 0)
                lsp.send("shutdown", request_id=2)
                lsp.receive_until(lambda m: m.get("id") == 2, args.timeout)
                lsp.send("exit")
                child.wait(timeout=args.timeout)
            except BaseException:
                child.kill()
                child.wait()
                stderr.seek(0)
                print(stderr.read().decode(errors="replace"), file=sys.stderr)
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clangd", type=Path, default=Path("build/bin/clangd"))
    parser.add_argument("--allocators", type=Path,
                        default=Path.home() / ".local/lib/clang-wide-allocators")
    parser.add_argument("--profiles", choices=PROFILES, nargs="+", default=["stock", "glibc-thp"])
    parser.add_argument("--width", type=int, default=200_000_000)
    parser.add_argument("--edits", type=int, default=3)
    parser.add_argument("--idle", type=float, default=8)
    parser.add_argument("--timeout", type=float, default=45)
    parser.add_argument("--no-trim", action="store_true")
    parser.add_argument("--keep-open", action="store_true")
    args = parser.parse_args()
    if not 64 <= args.width <= 1 << 30 or min(args.edits, args.timeout) <= 0 or args.idle < 0:
        parser.error("invalid width, edit count, idle or timeout")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("profile", "width", "phase", "wall_s", "errors", "rss_kib",
                     "hwm_kib", "pte_kib", "anon_huge_kib", "minor_faults_total",
                     "major_faults_total", "user_s_total", "system_s_total"))
    for name in args.profiles:
        experiment(writer, name, args, profile_variables(name, args.allocators.resolve()))


if __name__ == "__main__":
    main()
