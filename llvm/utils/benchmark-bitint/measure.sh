#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -ne 3 ]; then
  printf 'usage: %s BUILD_DIR BASE_REVISION OUTPUT_DIR\n' "$0" >&2
  exit 2
fi
suite=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$suite" rev-parse --show-toplevel)
build=$(realpath "$1")
base=$2
results=$(realpath -m "$3")
mkdir -p "$results"
cd "$repo"
python3 "$suite/relink_baseline.py" "$build" "$base" "$results"

for variant in baseline patched; do
  support="$build/lib/libLLVMSupport.a"
  compiler="$build/bin/clang"
  if [ "$variant" = baseline ]; then
    support="$results/libLLVMSupport-baseline.a"
    compiler="$results/clang-apint-baseline"
  fi
  "${CXX:-c++}" -std=c++17 -O3 -DNDEBUG -Illvm/include -I"$build/include" "$suite/apint.cpp" \
    "$support" "$build/lib/libLLVMDemangle.a" -pthread -ldl -lz -lzstd \
    -o "$results/apint-$variant"
  native=(python3 "$suite/run.py" --apint "$results/apint-$variant" --label "$variant")
  front=(python3 "$suite/run.py" --clang "$compiler" --label "$variant" --max-width 1000000000)

  "${native[@]}" --timeout 5 --operations convert shift bitwise add subtract popcount clmul pext pdep \
    > "$results/native-$variant-linear.csv"
  "${native[@]}" --timeout 6 --widths 32768 2800000 8388608 50000000 \
    --operations division division-near-mask > "$results/native-$variant-div.csv"
  "${native[@]}" --timeout 4 --widths 32768 2800000 8388608 \
    --operations sparse asymmetric dense series-product > "$results/native-$variant-mul.csv"
  "${native[@]}" --timeout 8 --samples 3 --repetitions 8192 --widths 128 257 4096 \
    --operations dense > "$results/native-$variant-moderate.csv"

  "${front[@]}" --samples 3 --timeout 5 --widths 32768 \
    --operations empty declare > "$results/clang-$variant-start.csv"
  "${front[@]}" --timeout 5 \
    --operations declare convert shift add popcount clmul pext pdep \
    > "$results/clang-$variant-linear.csv"
  "${front[@]}" --timeout 5 --widths 32768 2800000 8388608 50000000 \
    --operations division > "$results/clang-$variant-div.csv"
  "${front[@]}" --timeout 4 --widths 32768 2800000 8388608 \
    --operations sparse asymmetric dense series-product mixed decode-and-broadcast \
    > "$results/clang-$variant-mul.csv"
done

native=(python3 "$suite/run.py" --apint "$results/apint-patched" --label patched)
front=(python3 "$suite/run.py" --clang "$build/bin/clang" --label patched --max-width 1000000000)
"${native[@]}" --timeout 24 --widths 50000000 200000000 400000000 1000000000 \
  --operations sparse asymmetric series-product > "$results/native-patched-wide-mul.csv"
"${native[@]}" --timeout 8 --widths 200000000 400000000 1000000000 \
  --operations division > "$results/native-patched-wide-div.csv"
"${native[@]}" --timeout 4 --widths 50000000 --operations dense \
  > "$results/native-patched-wide-dense.csv"
"${front[@]}" --timeout 10 --widths 50000000 200000000 400000000 1000000000 \
  --operations sparse asymmetric division mixed decode-and-broadcast \
  > "$results/clang-patched-wide.csv"
"${front[@]}" --timeout 24 --widths 50000000 200000000 400000000 1000000000 \
  --operations series-product > "$results/clang-patched-wide-series.csv"
"${front[@]}" --label patched-extended --timeout 30 --mode experimental \
  --widths 1000000000 --operations popcount mixed \
  > "$results/clang-patched-billion.csv"
