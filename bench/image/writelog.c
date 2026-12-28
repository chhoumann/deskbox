// Preloaded into every program of the benchmark's desktop. It writes down which program opened, made or renamed a file
// in the home folder, and which programs were started, so that a result can be traced to the app that made it.
// /var/bench/writes.jsonl: {"at", "pid", "exe", "op", "path"} and {"at", "pid", "exe", "op": "start", "parent", "args"}
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define LOG "/var/bench/writes.jsonl"
#define ROOT "/home/agent/"

static void quote(char *out, size_t size, const char *in, size_t length) {
    size_t n = 0;
    for (size_t i = 0; i < length && n + 8 < size; i++) {
        unsigned char c = in[i];
        if (c == '"' || c == '\\') n += snprintf(out + n, size - n, "\\%c", c);
        else if (c < 32) n += snprintf(out + n, size - n, "\\u%04x", c);
        else out[n++] = c;
    }
    out[n] = 0;
}

static void say(const char *op, const char *more) {
    int before = errno;
    int fd = syscall(SYS_openat, AT_FDCWD, LOG, O_WRONLY | O_APPEND | O_CLOEXEC);  // no log, no recording
    if (fd >= 0) {
        char exe[PATH_MAX] = "", line[4 * PATH_MAX];
        ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
        exe[n > 0 ? n : 0] = 0;
        struct timespec now;
        clock_gettime(CLOCK_REALTIME, &now);
        int size = snprintf(line, sizeof line, "{\"at\": %ld.%03ld, \"pid\": %d, \"exe\": \"%s\", \"op\": \"%s\", %s}\n",
                            (long)now.tv_sec, now.tv_nsec / 1000000, getpid(), exe, op, more);
        if (size < (int)sizeof line) (void)!syscall(SYS_write, fd, line, size);
        syscall(SYS_close, fd);
    }
    errno = before;
}

static void note(const char *op, int dir, const char *path) {
    char full[2 * PATH_MAX], quoted[2 * PATH_MAX], more[2 * PATH_MAX + 16];
    if (!path) return;
    if (path[0] == '/') snprintf(full, sizeof full, "%s", path);
    else {
        char link[64], base[PATH_MAX];
        if (dir == AT_FDCWD) strcpy(link, "/proc/self/cwd");
        else snprintf(link, sizeof link, "/proc/self/fd/%d", dir);
        ssize_t n = readlink(link, base, sizeof base - 1);
        if (n <= 0) return;
        base[n] = 0;
        snprintf(full, sizeof full, "%s/%s", base, path);
    }
    if (strncmp(full, ROOT, strlen(ROOT)) || full[strlen(ROOT)] == '.') return;  // settings and caches
    quote(quoted, sizeof quoted, full, strlen(full));
    snprintf(more, sizeof more, "\"path\": \"%s\"", quoted);
    say(op, more);
}

#define REAL(name) static __typeof__(name) *real; if (!real) real = (__typeof__(name) *)dlsym(RTLD_NEXT, #name)
#define WRITES(flags) (((flags) & O_ACCMODE) != O_RDONLY)
#define MODE(flags) mode_t mode = 0; if (__OPEN_NEEDS_MODE(flags)) { va_list l; va_start(l, flags); mode = va_arg(l, mode_t); va_end(l); }

#define OPEN(name) int name(const char *path, int flags, ...) { REAL(name); MODE(flags); int fd = real(path, flags, mode); \
    if (fd >= 0 && WRITES(flags)) note("write", AT_FDCWD, path); return fd; }
#define OPENAT(name) int name(int dir, const char *path, int flags, ...) { REAL(name); MODE(flags); int fd = real(dir, path, flags, mode); \
    if (fd >= 0 && WRITES(flags)) note("write", dir, path); return fd; }
#define FOPEN(name) FILE *name(const char *path, const char *how) { REAL(name); FILE *f = real(path, how); \
    if (f && strpbrk(how, "wa+")) note("write", AT_FDCWD, path); return f; }
OPEN(open) OPEN(open64) OPENAT(openat) OPENAT(openat64) FOPEN(fopen) FOPEN(fopen64)

// What the compiler makes of open when a program is built with checks and its flags are not constant.
int __open_2(const char *path, int flags) { return open(path, flags); }
int __open64_2(const char *path, int flags) { return open64(path, flags); }
int __openat_2(int dir, const char *path, int flags) { return openat(dir, path, flags); }
int __openat64_2(int dir, const char *path, int flags) { return openat64(dir, path, flags); }

int creat(const char *path, mode_t mode) { REAL(creat); int fd = real(path, mode); if (fd >= 0) note("write", AT_FDCWD, path); return fd; }
int creat64(const char *path, mode_t mode) { REAL(creat64); int fd = real(path, mode); if (fd >= 0) note("write", AT_FDCWD, path); return fd; }
int rename(const char *a, const char *b) { REAL(rename); int r = real(a, b); if (!r) note("rename", AT_FDCWD, b); return r; }
int renameat(int d, const char *a, int e, const char *b) { REAL(renameat); int r = real(d, a, e, b); if (!r) note("rename", e, b); return r; }
int renameat2(int d, const char *a, int e, const char *b, unsigned int f) { REAL(renameat2); int r = real(d, a, e, b, f); if (!r) note("rename", e, b); return r; }
int link(const char *a, const char *b) { REAL(link); int r = real(a, b); if (!r) note("link", AT_FDCWD, b); return r; }
int linkat(int d, const char *a, int e, const char *b, int f) { REAL(linkat); int r = real(d, a, e, b, f); if (!r) note("link", e, b); return r; }
int symlink(const char *a, const char *b) { REAL(symlink); int r = real(a, b); if (!r) note("link", AT_FDCWD, b); return r; }

__attribute__((constructor)) static void started(void) {
    char args[2048], quoted[4096], path[64], parent[PATH_MAX] = "", more[4 * PATH_MAX];
    int fd = syscall(SYS_openat, AT_FDCWD, "/proc/self/cmdline", O_RDONLY | O_CLOEXEC);
    ssize_t n = fd >= 0 ? syscall(SYS_read, fd, args, sizeof args) : 0;
    if (fd >= 0) syscall(SYS_close, fd);
    for (ssize_t i = 0; i < n; i++) if (!args[i]) args[i] = ' ';
    quote(quoted, sizeof quoted, args, n > 0 ? n : 0);
    snprintf(path, sizeof path, "/proc/%d/exe", getppid());
    ssize_t p = readlink(path, parent, sizeof parent - 1);
    parent[p > 0 ? p : 0] = 0;
    const char *name = strrchr(parent, '/');
    if (!name || !strcmp(name, "/dash") || !strcmp(name, "/bash")) return;  // the harness, and steps of a shell script
    snprintf(more, sizeof more, "\"parent\": \"%s\", \"args\": \"%s\"", parent, quoted);
    say("start", more);
}
