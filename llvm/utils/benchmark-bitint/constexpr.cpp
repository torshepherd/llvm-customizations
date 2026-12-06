// Compile with -DBITS=<width> -DOP=<operation>. See run.py for operation names.
#if OP != 0
using U = unsigned _BitInt(BITS);
extern U declaration_only;
static_assert(sizeof(U) * 8 >= BITS);

#if OP > 1
constexpr unsigned Stride = BITS / 4 < 20022 ? BITS / 4 : 20022;
constexpr unsigned Copies = BITS / Stride;
constexpr unsigned Span = Copies * Stride;
using Tile = unsigned _BitInt(Stride);

constexpr U series(unsigned Count) {
  U Result = 0;
  U Block = 1;
  unsigned Offset = 0;
  for (unsigned Step = Stride; Count; Count >>= 1, Step *= 2) {
    if (Count & 1) {
      Result |= Block << Offset;
      Offset += Step;
    }
    if (Count > 1)
      Block |= Block << Step;
  }
  return Result;
}

static_assert([] {
#if OP == 2
  U Value = static_cast<U>(-1);
  using Narrower = unsigned _BitInt(BITS - 1);
  return static_cast<U>(static_cast<Narrower>(Value)) == (Value >> 1);
#elif OP == 3
  U A = U(5) << (BITS - 4);
  return ((A ^ (A >> 1)) & A) == A;
#elif OP == 4
  U A = ~U(0);
  return (A + 1) == 0 && (U(0) - 1) == A;
#elif OP == 5
  U A = ~U(0) >> 17;
  return __builtin_popcountg(A) == BITS - 17 && __builtin_clzg(A) == 17 &&
         __builtin_ctzg(A << 9) == 9;
#elif OP == 6
  U A = (U(1) << (BITS - 2)) | 5;
  U B = (U(1) << (BITS - 3)) | 3;
  return A * B == ((U(3) << (BITS - 3)) | 15);
#elif OP == 7
  U A = series(Copies);
  U B = U(static_cast<Tile>(-1));
  return __builtin_popcountg(A * B) == Span;
#elif OP == 8
  U A = ~U(0);
  return A * (A - 1) == 2;
#elif OP == 9
  U A = ~U(0) >> (BITS - Span);
  return __builtin_popcountg(A / ((U(1) << Stride) - 1)) == Copies;
#elif OP == 10
  U A = (U(1) << (BITS - 2)) | 5;
  return __builtin_elementwise_clmul(A, U(3)) ==
         ((U(3) << (BITS - 2)) | 15);
#elif OP == 11
  U Mask = (U(1) << (BITS - 1)) | 1;
  return __builtin_elementwise_pext(~U(0), Mask) == 3;
#elif OP == 12
  U Mask = (U(1) << (BITS - 1)) | 1;
  return __builtin_elementwise_pdep(U(3), Mask) == Mask;
#elif OP == 13
  U Mask = (~U(0) >> (BITS - Span)) / ((U(1) << Stride) - 1);
  U Broadcast = Mask * U(7);
  U Both = Broadcast & (Broadcast << 1);
  return __builtin_popcountg(Both) == 2 * Copies;
#elif OP == 14
  U A = series(Copies);
  U Product = A * A;
  return static_cast<Tile>(Product) == 1 &&
         static_cast<Tile>(Product >> (Span - Stride)) == Copies;
#elif OP == 15
  using Bytes = unsigned char __attribute__((ext_vector_type(256)));
  using Mask = bool __attribute__((ext_vector_type(256)));
  Bytes Input{0, '#', 0, '#'};
  auto Decoded = __builtin_bit_cast(
      unsigned _BitInt(256), __builtin_convertvector(Input == '#', Mask));
  return __builtin_popcountg(series(Copies) * U(Decoded)) == 2 * Copies;
#endif
}());
#endif
#endif
