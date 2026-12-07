// Process-local controls for anonymous mappings on Linux.
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

struct sample {
  struct timespec clock;
  struct rusage usage;
};

static void check(int status, const char *operation) {
  if (status != 0) {
    perror(operation);
    exit(1);
  }
}

static struct sample sample(void) {
  struct sample s;
  check(clock_gettime(CLOCK_MONOTONIC, &s.clock), "clock_gettime");
  check(getrusage(RUSAGE_SELF, &s.usage), "getrusage");
  return s;
}

static double cpu(struct timeval t) {
  return t.tv_sec + t.tv_usec * 1e-6;
}

static void report(const char *mode, const char *phase, struct sample before) {
  struct sample after = sample();
  double wall = after.clock.tv_sec - before.clock.tv_sec +
                (after.clock.tv_nsec - before.clock.tv_nsec) * 1e-9;
  printf("%s,%s,%.6f,%.6f,%.6f,%ld,%ld\n", mode, phase, wall,
         cpu(after.usage.ru_utime) - cpu(before.usage.ru_utime),
         cpu(after.usage.ru_stime) - cpu(before.usage.ru_stime),
         after.usage.ru_minflt - before.usage.ru_minflt,
         after.usage.ru_majflt - before.usage.ru_majflt);
}

static void *map(size_t size) {
  const size_t align = 2u * 1024 * 1024;
  unsigned char *base = mmap(NULL, size + align, PROT_READ | PROT_WRITE,
                             MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  check(base == MAP_FAILED, "mmap");
  size_t prefix = (-(uintptr_t)base) & (align - 1);
  if (prefix)
    check(munmap(base, prefix), "munmap prefix");
  check(munmap(base + prefix + size, align - prefix), "munmap suffix");
  return base + prefix;
}

static void observe(void) {
  char line[256];
  const char *files[] = {"/proc/self/smaps_rollup", "/proc/self/status"};
  for (unsigned i = 0; i != sizeof(files) / sizeof(files[0]); ++i) {
    FILE *file = fopen(files[i], "r");
    if (!file)
      continue;
    while (fgets(line, sizeof(line), file))
      if (!strncmp(line, "AnonHugePages:", 14) || !strncmp(line, "VmPTE:", 6))
        fputs(line, stderr);
    fclose(file);
  }
}

static void explicit_pages(unsigned order) {
  size_t size = 1ul << order;
  void *p = mmap(NULL, size, PROT_READ | PROT_WRITE,
                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_HUGETLB | (order << MAP_HUGE_SHIFT),
                 -1, 0);
  if (p == MAP_FAILED) {
    fprintf(stderr, "MAP_HUGETLB (%zu bytes): ", size);
    perror("mmap");
  } else {
    fprintf(stderr, "MAP_HUGETLB mapped %zu bytes\n", size);
    check(munmap(p, size), "munmap explicit huge map");
  }
}

int main(int argc, char **argv) {
  if (argc == 2 && !strcmp(argv[1], "explicit")) {
    explicit_pages(21);
    explicit_pages(30);
    return 0;
  }
  if (argc != 2 || (strcmp(argv[1], "4k") && strcmp(argv[1], "thp"))) {
    fprintf(stderr, "usage: %s {4k|thp|explicit}\n", argv[0]);
    return 2;
  }

  const char *mode = argv[1];
  int advice = !strcmp(mode, "thp") ? MADV_HUGEPAGE : MADV_NOHUGEPAGE;
  const size_t size = 512ul * 1024 * 1024;
  long page_size = sysconf(_SC_PAGESIZE);
  check(page_size < 1, "sysconf page size");
  static void *(*volatile fill)(void *, int, size_t) = memset;

  puts("mode,phase,wall_s,user_s,system_s,minor_faults,major_faults");
  struct sample before = sample();
  void *p = map(size);
  check(madvise(p, size, advice), "madvise page policy");
  report(mode, "reserve", before);

  before = sample();
  for (size_t i = 0; i < size; i += page_size)
    ((volatile unsigned char *)p)[i] = 1;
  report(mode, "first-write-one-byte-per-page", before);
  observe();

  before = sample();
  fill(p, 7, size);
  report(mode, "resident-memset", before);

  before = sample();
  check(madvise(p, size, MADV_DONTNEED), "MADV_DONTNEED");
  report(mode, "drop-resident-pages", before);

  before = sample();
  check(madvise(p, size, MADV_POPULATE_READ), "MADV_POPULATE_READ");
  report(mode, "populate-shared-zero", before);

  before = sample();
  check(madvise(p, size, MADV_POPULATE_WRITE), "MADV_POPULATE_WRITE");
  report(mode, "populate-private-writable", before);

  before = sample();
  check(munmap(p, size), "munmap");
  report(mode, "unmap-resident", before);
}
