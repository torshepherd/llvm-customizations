// RUN: %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fsyntax-only -verify=default %s
// RUN: %clang -target x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=1000000000 -DTEST_BAD_WIDTHS -fsyntax-only -Xclang -verify=wide %s
// RUN: %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=1000000000 -fexperimental-new-constant-interpreter -DTEST_BAD_WIDTHS -fsyntax-only -verify=wide %s
// RUN: %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=1000000000 -emit-pch -x c++-header %s -o %t
// RUN: %clang_cc1 -triple x86_64-unknown-linux-gnu -std=c++23 -fexperimental-max-bitint-width=1000000000 -include-pch %t -fsyntax-only -verify=pch %s

#if __BITINT_MAXWIDTH__ == 8388608
using MaxIR = unsigned _BitInt(8388608);
using TooWide = unsigned _BitInt(8388609); // default-error {{bit sizes greater than 8388608 not supported}}
#elif !defined(TEST_WIDE_BITINT_HEADER)
#define TEST_WIDE_BITINT_HEADER
static_assert(__BITINT_MAXWIDTH__ == 1000000000);
using Wide = unsigned _BitInt(20000003);
using Billion = unsigned _BitInt(1000000000);
using Narrow = unsigned _BitInt(536870911);

// Check rank above the point at which an unsigned 32-bit rank would wrap.
static_assert(__is_same(decltype(Billion{} + Narrow{}), Billion));
static_assert(sizeof(Billion) == 125000000);
static_assert(alignof(Billion) == alignof(long long));

constexpr Wide One = Wide(1) << 20000002;
static_assert(One >> 20000002 == 1);
static_assert(__builtin_popcountg(One | Wide(3)) == 3);
static_assert(static_cast<unsigned>(One | 19u) == 19u);

#ifdef TEST_BAD_WIDTHS
using PastLimit = unsigned _BitInt(1000000001); // wide-error {{bit sizes greater than 1000000000 not supported}}
using WidthOver64Bits = unsigned _BitInt((unsigned __int128)1 << 100); // wide-error {{bit sizes greater than 1000000000 not supported}}
#endif
#else
// The imported AST retains the width and the value's high limb.
static_assert(__is_same(Wide, unsigned _BitInt(20000003)));
static_assert(One >> 20000002 == 1);
// pch-no-diagnostics
#endif
