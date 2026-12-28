; RUN: llc -O3 -verify-machineinstrs -stop-after=finalize-isel < %s | FileCheck %s --check-prefix=MIR
; RUN: llc -O3 -verify-machineinstrs < %s | FileCheck %s --check-prefix=ASM

target triple = "x86_64-unknown-linux-gnu"

declare void @left()
declare void @right()
declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)

; The two memcpy libcalls have identical tails. Preserve both call sites.
; MIR-LABEL: name: separate
; MIR-COUNT-2: nomerge CALL64pcrel32 {{.*}}&memcpy
; ASM-LABEL: separate:
; ASM-COUNT-2: callq memcpy@PLT
; ASM: retq
define i32 @separate(ptr %d, ptr %s, i64 %n, i1 %b) {
  br i1 %b, label %a, label %c

a:
  call void @left()
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false) nomerge
  ret i32 1

c:
  call void @right()
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false) nomerge
  ret i32 1
}

; An unannotated dynamic copy remains eligible for merging.
; MIR-LABEL: name: plain
; MIR-NOT: nomerge CALL
; MIR: CALL64pcrel32 {{.*}}&memcpy
; ASM-LABEL: plain:
; ASM: callq memcpy@PLT
define i32 @plain(ptr %d, ptr %s, i64 %n) {
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false)
  ret i32 1
}
