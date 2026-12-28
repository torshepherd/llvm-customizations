; RUN: opt < %s -passes='function(require<domtree>,pgo-memop-opt,verify<domtree>),verify' -pgo-memop-scale-count=false -S | FileCheck %s --check-prefix=OFF
; RUN: opt < %s -passes='function(require<domtree>,pgo-memop-opt,verify<domtree>),verify' -pgo-memop-scale-count=false -pgo-memop-small-copy-ranges -S | FileCheck %s
; RUN: opt < %s -passes=pgo-memop-opt -pgo-memop-scale-count=false -pgo-memop-small-copy-ranges -memop-value-prof-max-opt-size=30 -S | FileCheck %s --check-prefix=CAP
; RUN: opt < %s -passes=pgo-memop-opt -pgo-memop-scale-count=false -pgo-memop-small-copy-ranges -mtriple=aarch64-linux-gnu -S | FileCheck %s --check-prefix=OFF

target triple = "x86_64-unknown-linux-gnu"

; OFF-NOT: MemOP.Range
; OFF: define void @unchanged
; OFF-NOT: MemOP.Range

; Two sites in one original block exercise the worklist after splitting.
; CHECK-LABEL: define void @two(
; CHECK: %[[N:.*]] = freeze i64 %n
; CHECK: %[[SUB:.*]] = sub i64 %[[N]], 9
; CHECK: %[[IN:.*]] = icmp ult i64 %[[SUB]], 7
; CHECK: br i1 %[[IN]], label %MemOP.Range, label %MemOP.Default, !prof [[BW:![0-9]+]]
; CHECK: MemOP.Range:
; CHECK: %[[OFFSET:.*]] = sub i64 %[[N]], 8
; CHECK: %[[D:.*]] = freeze ptr %d
; CHECK: %[[S:.*]] = freeze ptr %s
; CHECK: %[[ED:.*]] = getelementptr i8, ptr %[[D]], i64 %[[OFFSET]]
; CHECK: %[[ES:.*]] = getelementptr i8, ptr %[[S]], i64 %[[OFFSET]]
; CHECK: call void @llvm.memcpy.p0.p0.i64(ptr align 8 %[[D]], ptr align 4 %[[S]], i64 8, i1 false)
; CHECK: call void @llvm.memcpy.p0.p0.i64(ptr align 1 %[[ED]], ptr align 1 %[[ES]], i64 8, i1 false)
; CHECK: MemOP.Default:
; CHECK: call void @llvm.memcpy.p0.p0.i64(ptr align 8 %d, ptr align 4 %s, i64 %[[N]], i1 false), !prof [[REST:![0-9]+]]
; CHECK: %[[M:.*]] = freeze i64 %m
; CHECK: sub i64 %[[M]], 17
; CHECK: icmp ult i64 {{.*}}, 15
; CHECK: sub i64 %[[M]], 16
; CHECK-COUNT-2: call void @llvm.memcpy.p0.p0.i64({{.*}}i64 16, i1 false)
; CHECK: call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %[[M]], i1 false){{$}}
; CAP-LABEL: define void @two(
; CAP: sub i64 {{.*}}, 9
; CAP-NOT: freeze i64 %m
; CAP: ret void
define void @two(ptr %d, ptr %s, i64 %n, i64 %m) {
  call void @llvm.memcpy.p0.p0.i64(ptr align 8 %d, ptr align 4 %s, i64 %n, i1 false), !prof !0
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %m, i1 false), !prof !1
  ret void
}

; The exact size qualifies at 40%. Give stock promotion priority.
; CHECK-LABEL: define void @exact(
; CHECK-NOT: MemOP.Range
; CHECK: switch i64 %n
; CHECK: i64 8, label %MemOP.Case.8
; CHECK-NOT: MemOP.Range
; CHECK: ret void
define void @exact(ptr %d, ptr %s, i64 %n) {
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false), !prof !2
  ret void
}

; CHECK-LABEL: define void @unchanged(
; CHECK-NOT: br
; CHECK: ret void
define void @unchanged(ptr %d, ptr %s, i64 %n) {
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 true), !prof !1
  call void @llvm.memmove.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false), !prof !1
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false), !prof !3
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false), !prof !4
  call void @llvm.memcpy.p0.p0.i64(ptr %d, ptr %s, i64 %n, i1 false), !prof !5
  ret void
}

declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)
declare void @llvm.memmove.p0.p0.i64(ptr, ptr, i64, i1 immarg)

; CHECK: [[BW]] = !{!"branch_weights", i32 1200, i32 800}
; CHECK: [[REST]] = !{!"VP", i32 1, i64 800, i64 33, i64 500}
!0 = !{!"VP", i32 1, i64 2000, i64 9, i64 1200, i64 33, i64 500}
!1 = !{!"VP", i32 1, i64 1000, i64 17, i64 1000}
!2 = !{!"VP", i32 1, i64 3000, i64 9, i64 1800, i64 8, i64 1200}
!3 = !{!"VP", i32 1, i64 2000, i64 9, i64 1199}
!4 = !{!"VP", i32 1, i64 2000, i64 33, i64 2000}
!5 = !{!"VP", i32 1, i64 1000, i64 9, i64 999}
