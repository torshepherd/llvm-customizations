# Wide constexpr integer benchmark

This suite uses synthetic operands for bit-parallel constant evaluation. Use
the compiler cases to measure frontend cost and the native cases to isolate
APInt arithmetic.

The runtime follow-up compares allocator reuse and transparent huge pages on
the same compiler binary. It includes memory syscall traces, page-fault data,
and repeated clangd edits. [Runtime allocator report and wrapper settings](runtime-allocators.md)

## Build and run

From the repository root, with CMake 3.31 or newer, Ninja, and GNU time:

```sh
cmake -S llvm -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DLLVM_ENABLE_PROJECTS=clang -DLLVM_TARGETS_TO_BUILD=X86 \
  -DLLVM_USE_LINKER=mold -DLLVM_PARALLEL_LINK_JOBS=1 \
  -DCLANG_ENABLE_CIR=OFF -DCLANG_ENABLE_STATIC_ANALYZER=OFF \
  -DCLANG_USE_EXPERIMENTAL_CONST_INTERP=OFF
ninja -C build -j10 clang ADTTests

suite=llvm/utils/benchmark-bitint
work=$(mktemp -d)
base=10daa037174612c2a20985e84b7160a19a1a73eb
python3 "$suite/relink_baseline.py" build "$base" "$work"
python3 "$suite/run.py" --clang "$work/clang-apint-baseline" \
  --max-width 1000000000 --widths 32768 2800000 8388608 \
  --timeout 4 --label original-apint > "$work/clang-before.csv"
python3 "$suite/run.py" --clang build/bin/clang \
  --max-width 1000000000 --timeout 4 --label patched \
  --operations empty declare convert shift add popcount sparse asymmetric \
    division clmul pext pdep mixed decode-and-broadcast > "$work/clang-after.csv"
```

The relink step keeps the frontend, build flags, and all other libraries
identical and replaces only `APInt.cpp.o` in a copy of `libLLVMSupport.a`.
It expects a static Ninja build of Clang. The baseline still accepts the
experimental frontend option because it uses the same patched frontend.
Run `bash "$suite/measure.sh" build "$base" "$work"` to reproduce the
complete bounded comparison, including the moderately wide dense controls.

To build the native APInt driver against each library on this machine:

```sh
for variant in baseline patched; do
  support=build/lib/libLLVMSupport.a
  if [ "$variant" = baseline ]; then
    support="$work/libLLVMSupport-baseline.a"
  fi
  c++ -std=c++17 -O3 -DNDEBUG -Illvm/include -Ibuild/include \
    "$suite/apint.cpp" "$support" build/lib/libLLVMDemangle.a \
    -pthread -ldl -lz -lzstd -o "$work/apint-$variant"
done
python3 "$suite/run.py" --apint "$work/apint-patched" --timeout 4 \
  --operations sparse asymmetric division add popcount clmul pext pdep
python3 "$suite/run.py" --apint "$work/apint-baseline" \
  --widths 32768 2800000 8388608 --timeout 4
```

`run.py` records wall, user and system CPU time, and peak RSS per process.
Native `arithmetic_s` includes constructing the result but excludes operand
setup and result checking. Use `--samples` for repeated process measurements
and `--repetitions` for short native operations. The kernel timing uses a
steady clock. GNU time reports wall and CPU time in hundredths of a second.
Timeout rows are censored. Their RSS covers the portion of the run that GNU
time could account for, which can be the wrapper alone after a forced kill.
Select operations explicitly at the largest widths. `dense`, `series-product`,
`division-near-mask`, and the original APInt multiplication can be expensive.

The compiler's `empty` case measures startup and an empty translation unit.
`declare` adds the type and a layout query. Subsequent cases add actual
constant evaluation, including allocations and copies. `decode-and-broadcast`
uses a synthetic byte vector, a comparison, and a bool-vector bit cast before
multiplication. `mixed` combines geometric division, multiplication, a shift,
predication and population count. `series-product` squares a sparse bit
pattern and checks the resulting coefficients.

## Width limits

- x86's default and LLVM IR's `IntegerType::MAX_INT_BITS` are 8,388,608 bits.
  LLVM stores an integer's width in the 24-bit `Type::SubclassData` field,
  but its supported limit is lower than the field's maximum. The experimental
  frontend option raises the accepted width up to 1,073,741,824 bits and
  sets `__BITINT_MAXWIDTH__` accordingly. The x86 and RISC-V target defaults
  formerly overrode the hook that applied this option.
- Clang's `BitIntType` had a separate 24-bit bit-field. The widened 31-bit
  field and 64-bit integer conversion ranks avoid truncation in type uniquing
  and mixed-width expressions. Sema bounds the width as an APSInt before
  narrowing it. AST type serialization already uses a 32-bit width and stores
  APInt word data separately. The PCH regression checks both the type and a
  constant with its highest bit set.
- Scalar layout rounds the width to the target's _BitInt alignment. The
  experimental ceiling leaves room for that rounding and for signed constant
  arithmetic that widens to twice the operand precision. APInt computes the
  limb count using 64-bit arithmetic. A one-billion-bit value takes about
  119 MiB for its limbs alone. The bytecode interpreter records the precision
  as a 32-bit quantity and allocates the limbs separately from the primitive
  descriptor. It copies limbs when converting between interpreter values
  and APInt. Aggregates, bit-fields, debug information, very long literals,
  and other targets were outside the scalar workload tested here.
- A folded scalar result can be emitted without materializing the intermediate
  integers. A request to construct an unrepresentable LLVM integer type
  uses the existing fatal-usage diagnostic path, which exits with status 1
  in the Clang driver and avoids crash diagnostics. CIR has its own guard.
  This preserves the IR representation and backend limits. Where possible,
  use `consteval` or `static_assert`. A wide local or global that actually
  requires storage can still trigger code generation, even when initialized
  with a constant.

## What the measurements isolate

Callgrind on the unmodified APInt at 500,000 bits attributed 99.33% of
instructions in the asymmetric multiply process to `tcMultiplyPart`, and
98.36% of instructions in the division process to `APInt::divide`.
The WSL2 system lacked a matching perf binary. Callgrind instruction
counts are separate from the native timings.

The original multiply iterated the triangular product of allocated limbs,
including zero multiplier rows. The active-limb path stops at meaningful
limbs, skips empty rows, and uses the shorter active operand for each row.
The indexed path also skips holes within rows when the shorter active
operand is long and sufficiently sparse. Carry propagation and truncation
still use the fixed-width APInt rules. The dense case remains quadratic,
as do pair counts for two increasingly populated sparse series. The indexed
path reduces the work per pair and avoids the gaps.

Unsigned division already trimmed both operands and used Knuth division on
32-bit digits. The additional path applies when both operands consist of
low-bit masks. The quotient of `(2^N - 1) / (2^K - 1)` has bits at
`N-K, N-2K, ... N mod K`. Materializing those positions avoids long
division for this case. The near-mask case reaches the unchanged Knuth
loop. General fast division and dense multiplication are separate algorithm
projects. Carryless multiplication still shifts and XORs an APInt for each
set multiplier bit. PEXT and PDEP still scan the selected width bit by bit.

## Measurements on WSL2

The measurements ran on a Ryzen 7 7800X3D with 30 GiB visible to WSL2,
kernel 6.6.87.2, GCC 13.3, and Release Clang 24. The comparison shares a
frontend between binaries and changes the APInt implementation at link time.
Each main row is one bounded process. Startup and small dense controls have
three samples. Native kernel time comes from the high-resolution timer in
the driver. The CSV files include process wall time, user and system CPU
time, and peak RSS. Failed and bounded cases are recorded alongside completed
ones. [Clang measurements](results/clang.csv) · [Native APInt measurements](results/apint.csv)

| Native operation | Width | Original kernel | Patched kernel |
|---|---:|---:|---:|
| Sparse multiply | 2,800,000 | 1.161 s | 0.081 ms |
| Small bitmap × sparse series | 2,800,000 | 1.237 s | 0.513 ms |
| Sparse-series square | 2,800,000 | 1.177 s | 0.477 ms |
| Dense multiply | 2,800,000 | 2.633 s | 2.679 s |
| Low-mask division | 2,800,000 | 66.6 ms | 0.409 ms |
| Low-mask division | 50,000,000 | 1.185 s | 7.407 ms |
| Near-mask division | 50,000,000 | 1.189 s | 1.163 s |

At 8,388,608 bits, the original sparse, asymmetric and sparse-series
multiplication cases hit the four-second bound. Each completed in under 2 ms
in the patched native kernel. Both dense cases hit the bound at the same
width. Extrapolating only from the measured 2.8-million-bit dense kernel and
its quadratic limb count gives roughly 14 minutes at 50 million bits and
nearly four hours at 200 million bits. Those are estimates. They exclude
changes in cache behavior and evaluator overhead.

The dense controls at 128, 257 and 4,096 bits had median native kernel
times of 55 ns, 96 ns and 6.55 µs before the change, and 59 ns, 97 ns and
5.60 µs after it. The original multiply kernel is used through eight
64-bit limbs.

| Experimental interpreter case | Width | Before wall / CPU / RSS | After wall / CPU / RSS |
|---|---:|---:|---:|
| Small bitmap × sparse series | 2,800,000 | 1.52 s / 1.51 s / 54 MiB | 0.05 s / 0.05 s / 55 MiB |
| Synthetic decode and broadcast | 2,800,000 | 1.47 s / 1.46 s / 55 MiB | 0.13 s / 0.12 s / 56 MiB |
| Geometric division, broadcast and predication | 2,800,000 | 1.51 s / 1.50 s / 49 MiB | 0.05 s / 0.04 s / 49 MiB |
| Geometric division, broadcast and predication | 8,388,608 | 4 s timeout | 0.09 s / 0.09 s / 58 MiB |

Startup was approximately 20–30 ms. Declaring a billion-bit type and
querying its layout cost about the same as declaring a 32,768-bit type.
Actual evaluation was different. At 400 million bits, the patched bytecode
shift case took 2.04 s including 1.61 s of system CPU, and its two
add/subtract checks took 4.40 s with 3.65 s of system CPU. Native APInt
controls complete those operations much faster. The interpreter's
`IntegralAP::getValue()` materializes an APInt from the interpreter limbs,
and result copying and buffers add more whole-width traffic. The old evaluator
also moves APInt temporaries. The timings identify this as an additional
scaling problem after the arithmetic improvements.

Both interpreters support the scalar carryless, PEXT and PDEP cases in this
Clang version. The old evaluator rejects the synthetic vector-to-integer bit
cast. The experimental evaluator handles it, as required for the input-decoding
pattern.

As a smoke test, the existing Day 3 translation unit compiled with
`-std=c++2c -fexperimental-new-constant-interpreter -fsyntax-only`. The
matched original APInt build took 11.00 s wall and 10.99 s CPU. The patched
build took 0.18 s wall and 0.17 s CPU. Peak RSS was about 72 MiB in both.
[Day 3 timings](results/day3.csv)

## Practical widths

| Width | Native bitmap × series | Native low-mask division | Native series square | Peak RSS in series square |
|---|---:|---:|---:|---:|
| 50 million | 11.6 ms | 7.4 ms | 35.5 ms | 27 MiB |
| 200 million | 46.6 ms | 34.6 ms | 0.788 s | 99 MiB |
| 400 million | 74.9 ms | 75.0 ms | 3.321 s | 194 MiB |
| 1 billion | 214.6 ms | 180.0 ms | 21.091 s | 481 MiB |

These columns use kernel time. The billion-bit broadcast and division each
took about 0.74 s including operand setup and checks. The square took
21.65 s end to end, with 21.03 s of user CPU. Its cost still grows with the
number of nonzero limb pairs. Case sizes in the compiler also depend on how
the inputs are constructed. The asymmetric case builds the series with
repeated shifts and ORs. The mixed case builds it with a single low-mask
division, which reduces whole-width evaluator operations.

| Patched experimental evaluator | Wall time | CPU time | Peak RSS |
|---|---:|---:|---:|
| 50-million-bit mixed case | 0.54 s | 0.53 s | 129 MiB |
| 200-million-bit mixed case | 2.38 s | 2.37 s | 378 MiB |
| 400-million-bit mixed case | 6.40 s | 6.39 s | 713 MiB |
| Billion-bit shift and bitwise case | 4.78 s | 4.77 s | 879 MiB |
| Billion-bit low-mask division case | 9.66 s | 9.66 s | 1.32 GiB |
| Billion-bit mixed case, extended run | 18.04 s | 18.04 s | 1.67 GiB |

On this machine 50 million bits is usable for short expressions. At
200–400 million bits, the number of wide temporaries and the way a series is
constructed can dominate a several-second evaluation. At one billion bits,
operations can succeed, with substantial whole-width allocation and page
traffic. System CPU accounted for 15.03 s in the billion-bit mixed case. The
400-million-bit series square took 14.61 s and peaked at 2.19 GiB in the
experimental interpreter. The billion-bit series square hit its 24 s bound.
The synthetic decode-and-broadcast case hit its ten-second limit
at 200 million bits and above. It performs repeated full-width shifts and
ORs after decoding. Twenty or more live values at one billion bits would
occupy several GiB for limb storage alone.

The experiments are unsigned scalar workloads. Signed overflow checking
can need double-width intermediates. The bytecode interpreter's region
allocation retains buffers until evaluation ends. Reusing those buffers
or operating on borrowed read-only limbs could reduce copies after the
arithmetic speedups. Word-at-a-time PEXT and PDEP, faster dense algorithms,
and general large-divisor improvements remain separate opportunities.
