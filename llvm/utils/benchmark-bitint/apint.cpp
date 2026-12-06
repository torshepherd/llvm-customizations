// Standalone operation benchmark. Link with LLVMSupport from an LLVM build.
#include "llvm/ADT/APInt.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <string_view>

using llvm::APInt;
using Clock = std::chrono::steady_clock;

int main(int argc, char **argv) {
  if (argc != 4)
    return 2;
  unsigned Width = std::strtoul(argv[1], nullptr, 10);
  std::string_view Operation(argv[2]);
  unsigned Repetitions = std::strtoul(argv[3], nullptr, 10);
  if (Width < 64 || Repetitions == 0)
    return 2;
  unsigned Stride = std::min(Width / 4, 20022u);
  unsigned Copies = Width / Stride;
  unsigned Span = Copies * Stride;

  APInt A(Width, 0), B(Width, 0), Expected(Width, 0);
  if (Operation == "sparse") {
    A = APInt(Width, 5);
    B = APInt(Width, 3);
    A.setBit(Width - 2);
    B.setBit(Width - 3);
    Expected = (APInt(Width, 3) << (Width - 3)) | 15;
  } else if (Operation == "asymmetric") {
    for (unsigned I = 0; I < Span; I += Stride)
      A.setBit(I);
    B.setLowBits(Stride);
    Expected.setLowBits(Span);
  } else if (Operation == "series-product") {
    for (unsigned I = 0; I < Span; I += Stride)
      A.setBit(I);
    B = A;
    for (unsigned J = 0; J < Copies; ++J)
      Expected.insertBits(J + 1, J * Stride, std::min(Stride, 32u));
    if (Span < Width)
      Expected.insertBits(Copies - 1, Span, std::min(Width - Span, 32u));
  } else if (Operation == "dense") {
    A.setAllBits();
    B = A - 1;
    Expected = APInt(Width, 2);
  } else if (Operation == "division" || Operation == "division-near-mask") {
    A.setLowBits(Span);
    B.setLowBits(Stride);
    if (Operation == "division-near-mask") {
      // The hole keeps the numerator outside the low-bit-mask fast path.
      A.clearBit(Stride + 1);
    } else {
      for (unsigned I = 0; I < Span; I += Stride)
        Expected.setBit(I);
    }
  } else if (Operation == "add") {
    A.setAllBits();
    B = APInt(Width, 1);
  } else if (Operation == "subtract") {
    B = APInt(Width, 1);
    Expected.setAllBits();
  } else if (Operation == "shift") {
    A.setAllBits();
    Expected.setLowBits(Width - 17);
  } else if (Operation == "bitwise") {
    A.setAllBits();
    B.setLowBits(Width - 17);
    Expected.setHighBits(17);
  } else if (Operation == "convert") {
    A.setAllBits();
    Expected.setLowBits(Width - 1);
  } else if (Operation == "popcount") {
    A.setLowBits(Width - 17);
  } else if (Operation == "clmul") {
    A = APInt(Width, 5);
    A.setBit(Width - 2);
    B = APInt(Width, 3);
    Expected = (APInt(Width, 3) << (Width - 2)) | 15;
  } else if (Operation == "pext" || Operation == "pdep") {
    B.setBit(Width - 1);
    B.setBit(0);
    if (Operation == "pext") {
      A.setAllBits();
      Expected = APInt(Width, 3);
    } else {
      A = APInt(Width, 3);
      Expected = B;
    }
  } else {
    return 2;
  }

  double ArithmeticSeconds = 0.0;
  for (unsigned I = 0; I < Repetitions; ++I) {
    APInt Result;
    unsigned Count = 0;
    auto Start = Clock::now();
    if (Operation == "division" || Operation == "division-near-mask")
      Result = A.udiv(B);
    else if (Operation == "add")
      Result = A + B;
    else if (Operation == "subtract")
      Result = A - B;
    else if (Operation == "shift")
      Result = A.lshr(17);
    else if (Operation == "bitwise")
      Result = A ^ B;
    else if (Operation == "convert")
      Result = A.trunc(Width - 1).zext(Width);
    else if (Operation == "popcount")
      Count = A.popcount();
    else if (Operation == "clmul")
      Result = llvm::APIntOps::clmul(A, B);
    else if (Operation == "pext")
      Result = llvm::APIntOps::pext(A, B);
    else if (Operation == "pdep")
      Result = llvm::APIntOps::pdep(A, B);
    else
      Result = A * B;
    ArithmeticSeconds +=
        std::chrono::duration<double>(Clock::now() - Start).count();

    if (Operation == "popcount") {
      if (Count != Width - 17)
        return 1;
    } else if (Operation != "division-near-mask" && Result != Expected) {
      return 1;
    }
  }
  std::printf("%.9f\n", ArithmeticSeconds / Repetitions);
}
