// C bridge for bench_crc32c.c / stress_crc32c.c (extern "C" ABI).
//
// Links against pristine RocksDB 6.26.1 sources compiled two ways:
//   rb_sw -> rocksdb::crc32c::Extend from crc32c.cc built WITHOUT ARM64 CRC
//            flags (pure software fallback: ExtendImpl<Slow_CRC32>)
//   rb_hw -> crc32c_arm64() from crc32c_arm64.cc built WITH
//            -march=armv8-a+crc+crypto (ARM64 CRC hardware path)
#include <stddef.h>
#include <stdint.h>

// Pristine 6.26.1: crc32c_arm64 has C++ linkage (mangled), global namespace.
uint32_t crc32c_arm64(uint32_t crc, unsigned char const* data, size_t count);
bool crc32c_pmull_runtime_check();

// Pristine crc32c.cc defines pmull_runtime_flag only under HAVE_ARM64_CRC;
// the software-only build (rb_sw) omits it, so define it here. Initialize
// exactly like IsFastCrc32Supported() does in the ARM64 build
// (crc32c_pmull_runtime_check reads HWCAP; safe on any CPU).
bool pmull_runtime_flag = crc32c_pmull_runtime_check();

namespace rocksdb {
namespace crc32c {
uint32_t Extend(uint32_t crc, const char* buf, size_t n);
}
}  // namespace rocksdb

extern "C" {
uint32_t rb_sw(uint32_t crc, const char* b, size_t n) {
  return rocksdb::crc32c::Extend(crc, b, n);
}
uint32_t rb_hw(uint32_t crc, const char* b, size_t n) {
  return crc32c_arm64(crc, (const unsigned char*)b, n);
}
}  // extern "C"
