"""Read-only Apple Silicon memory telemetry, in bytes. No external utilities."""
import ctypes as c
import os
import sys

MIB = 1024**2
GIB = 1024**3


class Mac:
    def __init__(self):
        self.lib = c.CDLL(None)
        self.lib.mach_host_self.restype = c.c_uint32
        self.host = self.lib.mach_host_self()
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.proc = c.CDLL("/usr/lib/libproc.dylib")
        self.total = self._get("hw.memsize", c.c_uint64) or 0
        self.chip = self._get("machdep.cpu.brand_string", c.c_char * 96) or b"Apple Silicon"
        self.chip = self.chip.decode(errors="replace")

    def _get(self, name, kind):
        out = kind()
        length = c.c_size_t(c.sizeof(out))
        if self.lib.sysctlbyname(name.encode(), c.byref(out), c.byref(length), None, 0) == 0:
            return out.value
        return None

    def pressure(self):
        value = self._get("kern.memorystatus_vm_pressure_level", c.c_int)
        return {1: "normal", 2: "warning", 4: "critical"}.get(value, "unknown")

    def available(self):
        # VM_STATISTICS64, HOST_VM_INFO64 = 4. Free already includes speculative.
        # Inactive pages can require write-back, so this is only an estimate.
        stats = (c.c_uint32 * 64)()
        count = c.c_uint32(len(stats))
        if self.lib.host_statistics64(self.host, 4, stats, c.byref(count)) != 0:
            return None
        return (stats[0] + stats[2]) * self.page

    def footprint(self, pid):
        # Darwin rusage_info_v2: UUID (16 B), 7 uint64 fields, phys_footprint.
        info = (c.c_uint64 * 64)()
        if self.proc.proc_pid_rusage(pid, 2, c.byref(info)) != 0:
            return None
        return info[9]


if __name__ == "__main__":
    m = Mac()
    print(m.total, m.chip, m.pressure(), m.available(), m.footprint(os.getpid()))
