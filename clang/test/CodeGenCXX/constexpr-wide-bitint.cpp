// RUN: %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=20000000 -emit-llvm -o - %s | FileCheck %s --check-prefix=FOLDED
// RUN: not %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=20000000 -DRUNTIME -emit-llvm -o %t %s 2>&1 | FileCheck %s --check-prefix=ERROR
// RUN: %if cir-enabled %{ not %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=20000000 -DRUNTIME -fclangir -emit-llvm -o %t %s 2>&1 | FileCheck %s --check-prefix=CIR-ERROR %}

using Wide = unsigned _BitInt(10000000);
#ifndef RUNTIME
consteval int compute() {
  Wide High = Wide(1) << 9999999;
  return __builtin_popcountg(High | 3u);
}

// FOLDED: define{{.*}} i32 @_Z6foldedv()
// FOLDED: ret i32 3
int folded() { return compute(); }

#else
// ERROR: error: error in backend: integer type i10000000 cannot be emitted to LLVM IR (maximum width is 8388608 bits)
// CIR-ERROR: _BitInt width 10000000 exceeds the maximum width for CIR of 8388608
Wide object;
#endif
