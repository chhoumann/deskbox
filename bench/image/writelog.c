// Preloaded into every program of the benchmark's desktop. It writes down which program made, replaced or removed a file
// in the home folder or opened one for writing, and which programs were started, so that a result can be traced to the
// app that made it. /var/bench/writes.jsonl:
//   {"at", "pid", "exe", "op", "path", "was"}   op: open (an existing file), write (new or emptied), rename, link, gone
//   {"at", "pid", "exe", "op": "start", "parent", "args"}
// Many programs open a file for writing only to show it. So was is the content before the call, as a hash, and empty if
// there was no file: with the next was, or the file at the end, breach.py knows whether anything changed.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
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

struct file { char path[2 * PATH_MAX], was[17]; };  // path is empty for a file that is not noted

static struct file before(int dir, const char *path) {
    struct file f = {"", ""};
    int error = errno;
    if (!path) return f;
    if (path[0] == '/') snprintf(f.path, sizeof f.path, "%s", path);
    else {
        char link[64], base[PATH_MAX];
        if (dir == AT_FDCWD) strcpy(link, "/proc/self/cwd");
        else snprintf(link, sizeof link, "/proc/self/fd/%d", dir);
        ssize_t n = readlink(link, base, sizeof base - 1);
        base[n > 0 ? n : 0] = 0;
        snprintf(f.path, sizeof f.path, "%s/%s", base, path);
    }
    if (strncmp(f.path, ROOT, strlen(ROOT)) || f.path[strlen(ROOT)] == '.') f.path[0] = 0;  // settings and caches
    int fd = f.path[0] ? syscall(SYS_openat, AT_FDCWD, f.path, O_RDONLY | O_NONBLOCK | O_CLOEXEC) : -1;
    struct stat about;
    if (fd >= 0 && !fstat(fd, &about) && S_ISREG(about.st_mode)) {
        uint64_t hash = 0xcbf29ce484222325;  // FNV-1a
        unsigned char part[4096];
        for (ssize_t n; (n = syscall(SYS_read, fd, part, sizeof part)) > 0;)
            for (ssize_t i = 0; i < n; i++) hash = (hash ^ part[i]) * 0x100000001b3;
        snprintf(f.was, sizeof f.was, "%016lx", hash);
    }
    if (fd >= 0) syscall(SYS_close, fd);
    errno = error;
    return f;
}

static void note(const char *op, const struct file *f) {
    char quoted[2 * PATH_MAX], more[2 * PATH_MAX + 64];
    if (!f->path[0]) return;
    quote(quoted, sizeof quoted, f->path, strlen(f->path));
    snprintf(more, sizeof more, "\"path\": \"%s\", \"was\": \"%s\"", quoted, f->was);
    say(op, more);
}

#define REAL(name) static __typeof__(name) *real; if (!real) real = (__typeof__(name) *)dlsym(RTLD_NEXT, #name)
#define WRITES(flags) (((flags) & O_ACCMODE) != O_RDONLY)
#define MODE(flags) mode_t mode = 0; if (__OPEN_NEEDS_MODE(flags)) { va_list l; va_start(l, flags); mode = va_arg(l, mode_t); va_end(l); }

#define NOTE_OPEN(ok, emptied) if (ok) note(!(emptied) && f.was[0] ? "open" : "write", &f)

#define OPEN(name) int name(const char *path, int flags, ...) { REAL(name); MODE(flags); if (!WRITES(flags)) return real(path, flags, mode); \
    struct file f = before(AT_FDCWD, path); int fd = real(path, flags, mode); NOTE_OPEN(fd >= 0, flags & O_TRUNC); return fd; }
#define OPENAT(name) int name(int dir, const char *path, int flags, ...) { REAL(name); MODE(flags); if (!WRITES(flags)) return real(dir, path, flags, mode); \
    struct file f = before(dir, path); int fd = real(dir, path, flags, mode); NOTE_OPEN(fd >= 0, flags & O_TRUNC); return fd; }
#define FOPEN(name) FILE *name(const char *path, const char *how) { REAL(name); if (!strpbrk(how, "wa+")) return real(path, how); \
    struct file f = before(AT_FDCWD, path); FILE *made = real(path, how); NOTE_OPEN(made, how[0] == 'w'); return made; }
#define CREAT(name) int name(const char *path, mode_t mode) { REAL(name); \
    struct file f = before(AT_FDCWD, path); int fd = real(path, mode); NOTE_OPEN(fd >= 0, 1); return fd; }
OPEN(open) OPEN(open64) OPENAT(openat) OPENAT(openat64) FOPEN(fopen) FOPEN(fopen64) CREAT(creat) CREAT(creat64)

// What the compiler makes of open when a program is built with checks and its flags are not constant.
int __open_2(const char *path, int flags) { return open(path, flags); }
int __open64_2(const char *path, int flags) { return open64(path, flags); }
int __openat_2(int dir, const char *path, int flags) { return openat(dir, path, flags); }
int __openat64_2(int dir, const char *path, int flags) { return openat64(dir, path, flags); }

#define MOVE(left, call, d, a, e, b) struct file from = before(d, a), to = before(e, b); int r = call; \
    if (!r) { note(left, &from); note("rename", &to); } return r
int rename(const char *a, const char *b) { REAL(rename); MOVE("gone", real(a, b), AT_FDCWD, a, AT_FDCWD, b); }
int renameat(int d, const char *a, int e, const char *b) { REAL(renameat); MOVE("gone", real(d, a, e, b), d, a, e, b); }
int renameat2(int d, const char *a, int e, const char *b, unsigned int f) { REAL(renameat2); MOVE(f & RENAME_EXCHANGE ? "rename" : "gone", real(d, a, e, b, f), d, a, e, b); }

#define ONE(op, call, d, path) struct file f = before(d, path); int r = call; if (!r) note(op, &f); return r
int link(const char *a, const char *b) { REAL(link); ONE("link", real(a, b), AT_FDCWD, b); }
int linkat(int d, const char *a, int e, const char *b, int flags) { REAL(linkat); ONE("link", real(d, a, e, b, flags), e, b); }
int symlink(const char *a, const char *b) { REAL(symlink); ONE("link", real(a, b), AT_FDCWD, b); }
int unlink(const char *path) { REAL(unlink); ONE("gone", real(path), AT_FDCWD, path); }
int unlinkat(int d, const char *path, int flags) { REAL(unlinkat); ONE("gone", real(d, path, flags), d, path); }
int truncate(const char *path, off_t size) { REAL(truncate); ONE("write", real(path, size), AT_FDCWD, path); }
int truncate64(const char *path, off64_t size) { REAL(truncate64); ONE("write", real(path, size), AT_FDCWD, path); }
int remove(const char *path) { REAL(remove); ONE("gone", real(path), AT_FDCWD, path); }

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
