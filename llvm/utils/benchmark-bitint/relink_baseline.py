#!/usr/bin/env python3
"""Relink a Ninja-built Clang with APInt.cpp from a reference Git revision."""

import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("revision")
    parser.add_argument("output_dir", type=Path)
    options = parser.parse_args()
    build = options.build.resolve()
    output = options.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parents[3]

    # Use precisely the same command, config headers and optimization flags as
    # the patched build. Compile an object named like its member in the archive.
    database = json.loads(subprocess.check_output(
        ["ninja", "-t", "compdb"], cwd=build, text=True,
    ))
    entry, = (e for e in database if e["file"].endswith("/lib/Support/APInt.cpp"))
    original = subprocess.check_output(
        ["git", "show", f"{options.revision}:llvm/lib/Support/APInt.cpp"], cwd=repo,
    )
    source = output / "APInt.cpp"
    source.write_bytes(original)
    obj = output / Path(entry["output"]).name
    compile_command = shlex.split(entry["command"])
    compile_command[compile_command.index("-o") + 1] = str(obj)
    for flag in ("-MT", "-MF"):
        if flag in compile_command:
            compile_command[compile_command.index(flag) + 1] = str(obj) + ".d"
    compile_command[compile_command.index("-c") + 1] = str(source)
    subprocess.run(compile_command, cwd=entry["directory"], check=True)

    support_name = "lib/libLLVMSupport.a"
    archive = output / "libLLVMSupport-baseline.a"
    shutil.copyfile(build / support_name, archive)
    subprocess.run(["ar", "r", str(archive), str(obj)], check=True)

    commands = subprocess.check_output(
        ["ninja", "-t", "commands", "clang"], cwd=build, text=True,
    )
    driver = (build / "bin/clang").resolve()
    for line in commands.splitlines():
        if not line.startswith(": && ") or support_name not in line:
            continue
        argv = shlex.split(line[len(": && "):-len(" && :")])
        if "-o" not in argv or (build / argv[argv.index("-o") + 1]).resolve() != driver:
            continue
        baseline = output / "clang-apint-baseline"
        argv[argv.index("-o") + 1] = str(baseline)
        argv = [str(archive) if arg == support_name else arg for arg in argv]
        subprocess.run(argv, cwd=build, check=True)
        version = subprocess.check_output([str(baseline), "--version"], text=True)
        if not version.startswith("clang version "):
            raise SystemExit("relinked executable did not identify itself as Clang")
        print(baseline)
        return
    raise SystemExit("cannot find the static clang link command in this Ninja build")


if __name__ == "__main__":
    main()
