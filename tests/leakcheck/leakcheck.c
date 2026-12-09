/*
 * leakcheck.c -- a tiny malloc/free interposer for Sushi's leak gate.
 *
 * Loaded via LD_PRELOAD (Linux) / DYLD_INSERT_LIBRARIES (macOS) when the test
 * runner re-runs a leak-gated binary. It wraps malloc/calloc/realloc/free,
 * tracks the outstanding byte balance, and at process exit prints ONE line to
 * stderr:
 *
 *     SUSHI_LEAKCHECK: leaked=<bytes> blocks=<n> ... open_fds=<delta> guard=<0|1>
 *
 * The runner parses that line (see tests/enhanced_test_runner.py::_check_leaks)
 * and fails the test if leaked > 0.
 *
 * `open_fds` is the DESCRIPTOR half of the same gate, and it lives here rather
 * than in a shim of its own on purpose: two shims would mean two build steps
 * racing to link onto one path, which is the hazard that already makes it unsafe
 * to run pytest and the enhanced runner together. The malloc interposer counts
 * BYTES and can never see a descriptor, so a handle test gets no coverage from
 * `EXPECT_NO_LEAKS` at all -- that is what `EXPECT_NO_OPEN_FDS` is for.
 *
 * The count is a directory read, not an interposition: the per-process fd
 * directory (/dev/fd on macOS, /proc/self/fd on Linux) is counted in the
 * constructor and again in the destructor, and the delta is reported. Standard
 * input, output and error are excluded, and so is the handle the count itself
 * holds open. A platform with no such directory reports -1, which the runner
 * treats as a loud skip and never as a pass.
 *
 * Noise-free accounting: every wrapped allocation records the immediate caller
 * (__builtin_return_address(0)). Only allocations whose caller lies in the MAIN
 * EXECUTABLE's text range are tracked. All of Sushi's own code -- backend
 * codegen output AND the stdlib bitcode, which is merged into the module before
 * object emission -- lives in the main image, so its allocations count; libc
 * internals (stdio buffers, locale, the ObjC runtime) are called from other
 * images and are ignored. A correct RAII program nets exactly zero, no baseline.
 *
 * We return the allocator's pointer UNMODIFIED (no header/offset) and remember
 * {pointer -> size} for tracked blocks in a side table. Offsetting the pointer
 * would break malloc_size()/malloc introspection that libSystem and the ObjC
 * runtime perform on every allocation.
 *
 * The guard mode (#1399) is the one exception to that rule. It is off by default;
 * SUSHI_LEAKCHECK_GUARD=1 in the environment turns it on, and the runner sets it for
 * a fixture with EXPECT_NO_OVERREAD. In the guard mode each TRACKED block comes from
 * mmap, not from the allocator: the block ends exactly at the end of its last
 * readable page (no rounding of the size) and the next page is PROT_NONE, so a read
 * or a write one byte past the end gives SIGSEGV (SIGBUS on macOS). Thus the pointer
 * is not an allocator pointer, and the interposer must answer for it everywhere:
 *   - free of a guard block munmaps it; every other block goes to the real free;
 *   - realloc of a guard block makes a new guard block, copies the smaller size and
 *     unmaps the old block;
 *   - malloc_size (macOS) and malloc_usable_size (Linux) give the requested size of
 *     a guard block, and forward every other pointer to the real function.
 * Untracked blocks stay allocator blocks, so the system code is not changed. If the
 * pages of a block cannot be mapped (on Linux, vm.max_map_count limits a process to
 * about 32k live guard blocks), the block is an allocator block: it is counted, but
 * it has no guard page. The side table records which blocks are guard blocks.
 * SUSHI_LEAKCHECK_GUARD_LIMIT=<n> sets a lower limit of live guard blocks, so that a
 * test can reach that path on every platform. A guard block is only as aligned as its
 * size: a block of 13 bytes starts at an odd address. In the guard mode, a double free
 * of a guard block whose table slot another address has taken is not detected, and
 * the real free crashes on it; this needs a full table and a program that already
 * frees a block twice. The report line carries guard=1 or guard=0, so the runner can
 * see the mode.
 */

#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <stdio.h>
#include <stdatomic.h>
#include <dlfcn.h>
#include <dirent.h>
#include <errno.h>
#include <sys/mman.h>

#if defined(__APPLE__)
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <malloc/malloc.h>
#else
#include <link.h>
#endif

static void *(*real_malloc)(size_t);
static void  (*real_free)(void *);
static void *(*real_calloc)(size_t, size_t);
static void *(*real_realloc)(void *, size_t);
static size_t (*real_usable_size)(void *);

static uintptr_t g_text_lo, g_text_hi;
static int g_ready;
static int g_guard;
static size_t g_page;
static long g_guard_limit;
static atomic_long g_guard_live;

/* ---- outstanding-balance side table (tracked blocks only) ---------------- */
#define TAB_CAP  (1u << 16)
#define TAB_MASK (TAB_CAP - 1u)

/* Slot states. A freed slot KEEPS its key and becomes ST_DEAD rather than being
 * overwritten with a tombstone sentinel: that is what makes a second free of the
 * same pointer distinguishable from a free of memory we never tracked. The old
 * scheme lost the key on removal, so both cases probed to an empty slot and were
 * reported identically -- i.e. the gate was structurally unable to see a
 * double-free, which is the failure mode of the whole #238/#250/#256/#277 family.
 * ST_DEAD also keeps the probe chain intact exactly as the tombstone did.
 *
 * A retained key is only valid while the address is unused. tab_retire drops it as soon as
 * the allocator hands the address out again (#359). */
#define ST_EMPTY 0u
#define ST_LIVE  1u
#define ST_DEAD  2u

/* tab_remove outcomes. */
#define RM_UNTRACKED   0
#define RM_FREED       1
#define RM_DOUBLE_FREE 2

static struct {
    uintptr_t key; size_t size; unsigned char state; unsigned char guarded;
} g_tab[TAB_CAP];
static long g_live_bytes;
static long g_live_blocks;
static long g_double_frees;
static atomic_flag g_lock = ATOMIC_FLAG_INIT;

static void lock(void)   { while (atomic_flag_test_and_set_explicit(&g_lock, memory_order_acquire)) {} }
static void unlock(void) { atomic_flag_clear_explicit(&g_lock, memory_order_release); }

static size_t slot(uintptr_t key) {
    return (size_t)((key * 0x9E3779B97F4A7C15ULL) >> 48) & TAB_MASK;
}

/* Where to put `key`, in preference order:
 *   1. this key's own ST_DEAD slot -- the allocator commonly hands back an address it
 *      just freed, and reviving that slot is what keeps a later legitimate free from
 *      being misread as a double free (#359);
 *   2. the ST_EMPTY at the end of the probe chain;
 *   3. only if the table holds no ST_EMPTY at all, another key's ST_DEAD slot.
 *
 * Taking ANOTHER key's tombstone is what step 3 is a last resort for. The loop used to
 * take the first ST_EMPTY *or* ST_DEAD it met, so a colliding insert consumed a live
 * tombstone and the genuine second free of that key then read as untracked and went
 * UNREPORTED -- a false negative in the gate every other claim rests on (#371).
 *
 * The cost is that a dead slot is no longer recycled by a different key, so occupancy
 * grows with distinct addresses rather than with live blocks. Step 3 bounds it: a
 * saturated table behaves exactly as it did before. */
static int tab_insert_as(uintptr_t key, size_t size, unsigned char guarded) {
    lock();
    size_t i = slot(key);
    size_t target = TAB_CAP, foreign_dead = TAB_CAP;
    for (unsigned n = 0; n < TAB_CAP; n++) {
        unsigned char st = g_tab[i].state;
        if (st == ST_EMPTY) { target = i; break; }
        if (st == ST_DEAD) {
            if (g_tab[i].key == key) { target = i; break; }
            if (foreign_dead == TAB_CAP) foreign_dead = i;
        }
        i = (i + 1) & TAB_MASK;
    }
    if (target == TAB_CAP) target = foreign_dead;
    if (target != TAB_CAP) {
        g_tab[target].key = key;
        g_tab[target].size = size;
        g_tab[target].guarded = guarded;
        g_tab[target].state = ST_LIVE;
        g_live_bytes += (long)size;
        g_live_blocks += 1;
    }
    unlock();
    return target != TAB_CAP;
}

static int tab_insert(uintptr_t key, size_t size) { return tab_insert_as(key, size, 0); }

/* The size of a LIVE guard block, for malloc_size and malloc_usable_size. */
static int tab_find_guarded(uintptr_t key, size_t *outsize) {
    int found = 0;
    lock();
    size_t i = slot(key);
    for (unsigned n = 0; n < TAB_CAP; n++) {
        unsigned char st = g_tab[i].state;
        if (st == ST_EMPTY) break;
        if (g_tab[i].key == key) {
            if (st == ST_LIVE && g_tab[i].guarded) { *outsize = g_tab[i].size; found = 1; }
            break;
        }
        i = (i + 1) & TAB_MASK;
    }
    unlock();
    return found;
}

/* An address handed out AGAIN is no longer the block that was freed, so its retained key
 * must stop matching -- otherwise the tombstone outlives the thing it describes and the
 * next free of that address reads as a double free that nobody committed (#359). Only an
 * UNTRACKED allocation needs this: a tracked one revives the slot through tab_insert.
 *
 * The slot stays ST_DEAD, because it is still part of a probe chain; only the key is
 * cleared. Zero is never a tracked key -- the wrappers insert only a non-NULL pointer. */
static void tab_retire(uintptr_t key) {
    lock();
    size_t i = slot(key);
    for (unsigned n = 0; n < TAB_CAP; n++) {
        unsigned char st = g_tab[i].state;
        if (st == ST_EMPTY) break;          /* never used: probe chain ends here */
        if (g_tab[i].key == key) {
            if (st == ST_DEAD) g_tab[i].key = 0;
            break;                          /* an ST_LIVE match is not ours to touch */
        }
        i = (i + 1) & TAB_MASK;
    }
    unlock();
}

/* Classify a free of `key`: untracked, a normal first free, or a double free.
 * On RM_FREED the block is debited and *outsize set. On RM_DOUBLE_FREE nothing is
 * debited -- the block was already debited by the first free, so the balance stays
 * correct and the caller reports the event separately. */
static int tab_remove_as(uintptr_t key, size_t *outsize, unsigned char *outguarded) {
    int outcome = RM_UNTRACKED;
    lock();
    size_t i = slot(key);
    for (unsigned n = 0; n < TAB_CAP; n++) {
        unsigned char st = g_tab[i].state;
        if (st == ST_EMPTY) break;          /* never used: probe chain ends here */
        if (g_tab[i].key == key) {
            if (st == ST_DEAD) {
                outcome = RM_DOUBLE_FREE;
            } else {
                if (outsize) *outsize = g_tab[i].size;
                if (outguarded) *outguarded = g_tab[i].guarded;
                g_live_bytes -= (long)g_tab[i].size;
                g_live_blocks -= 1;
                g_tab[i].state = ST_DEAD;   /* key retained on purpose */
                outcome = RM_FREED;
            }
            break;
        }
        i = (i + 1) & TAB_MASK;
    }
    unlock();
    return outcome;
}

/* The form without the flag; tests/unit/runner/fixtures/leakcheck/table_probe.c calls it. */
__attribute__((unused))
static int tab_remove(uintptr_t key, size_t *outsize) { return tab_remove_as(key, outsize, NULL); }

/* Async-signal-safe stderr write: no malloc, no stdio buffering. */
static void emit(const char *s, size_t n) {
    ssize_t w = write(2, s, n);
    (void)w;
}

/* ---- real allocator resolution ------------------------------------------- */
#if defined(__APPLE__)
/* Under DYLD_INTERPOSE dyld does NOT redirect this image's own calls to the
 * interposed symbols, so we call the real allocators directly. */
static size_t apple_usable_size(void *p) { return malloc_size(p); }
static void init_reals(void) {
    real_malloc = malloc; real_calloc = calloc;
    real_realloc = realloc; real_free = free;
    real_usable_size = apple_usable_size;
    g_ready = 1;
}
#else
/* Linux LD_PRELOAD: resolve reals lazily. dlsym() may call calloc before the
 * reals are ready, so serve those few allocations from a static bootstrap
 * arena. */
static int g_initing;
static char g_boot[1 << 16];
static size_t g_boot_used;
static int in_boot(const void *p) {
    return (const char *)p >= g_boot && (const char *)p < g_boot + sizeof(g_boot);
}
static void *boot_alloc(size_t n) {
    size_t a = (n + 15u) & ~((size_t)15);
    if (g_boot_used + a > sizeof(g_boot)) return NULL;
    void *p = g_boot + g_boot_used;
    g_boot_used += a;
    return p;
}
static void init_reals(void) {
    if (g_ready || g_initing) return;
    g_initing = 1;
    real_malloc  = (void *(*)(size_t))       dlsym(RTLD_NEXT, "malloc");
    real_calloc  = (void *(*)(size_t, size_t))dlsym(RTLD_NEXT, "calloc");
    real_realloc = (void *(*)(void *, size_t))dlsym(RTLD_NEXT, "realloc");
    real_free    = (void  (*)(void *))        dlsym(RTLD_NEXT, "free");
    real_usable_size = (size_t (*)(void *))   dlsym(RTLD_NEXT, "malloc_usable_size");
    g_initing = 0;
    g_ready = real_malloc && real_calloc && real_realloc && real_free;
}
#endif

static int counted_caller(void *caller) {
    uintptr_t a = (uintptr_t)caller;
    return g_text_lo && a >= g_text_lo && a < g_text_hi;
}

/* What every allocation wrapper does with the pointer it is about to return: track it if
 * the program asked for it, and otherwise retire any tombstone the address still carries.
 * ONE place, so the two halves cannot drift -- the retire half was missing entirely and
 * the gate reported a double free that no code committed (#359). */
static void track_or_retire(void *p, size_t size, void *caller) {
    if (counted_caller(caller)) tab_insert((uintptr_t)p, size);
    else tab_retire((uintptr_t)p);
}

/* ---- the guard mode ------------------------------------------------------ */
/* The readable pages of a guard block of n bytes. A block of 0 bytes gets one page
 * and starts at the guard page, so every access to it faults. */
static size_t guard_data_len(size_t n) {
    return n ? (n + g_page - 1) / g_page * g_page : g_page;
}

/* NULL when the pages cannot be mapped; the caller then uses the allocator. */
static void *guard_map(size_t n) {
    if (n > SIZE_MAX - 2 * g_page) return NULL;
    if (g_guard_limit && atomic_load(&g_guard_live) >= g_guard_limit) return NULL;
    size_t data = guard_data_len(n);
    char *base = mmap(NULL, data + g_page, PROT_READ | PROT_WRITE,
                      MAP_PRIVATE | MAP_ANON, -1, 0);
    if (base == MAP_FAILED) return NULL;
    if (mprotect(base + data, g_page, PROT_NONE) != 0) {
        munmap(base, data + g_page);
        return NULL;
    }
    atomic_fetch_add(&g_guard_live, 1);
    return base + data - n;
}

static void guard_unmap(void *p, size_t n) {
    size_t data = guard_data_len(n);
    munmap((char *)p + n - data, data + g_page);
    atomic_fetch_sub(&g_guard_live, 1);
}

/* A new tracked block. mmap gives zeroed pages, so calloc needs nothing more. If the
 * pages cannot be mapped, the block is a tracked allocator block with no guard page.
 * If the side table is full, the block is an untracked allocator block. */
static void *guard_new(size_t n) {
    void *p = guard_map(n);
    if (p) {
        if (tab_insert_as((uintptr_t)p, n, 1)) return p;
        guard_unmap(p, n);
    }
    p = real_calloc(1, n);
    if (p && !tab_insert((uintptr_t)p, n)) tab_retire((uintptr_t)p);
    return p;
}

/* Give a tracked block back: unmap a guard block, free an allocator block. */
static void tracked_release(void *p, size_t n, unsigned char guarded) {
    if (guarded) guard_unmap(p, n);
    else real_free(p);
}

/* realloc in the guard mode. `rm` and `oldsize` are what tab_remove said about p. A
 * guard block is never given to the real allocator, and a block of a counted caller
 * becomes a guard block. */
static void *guard_realloc(void *p, size_t n, void *caller, int rm, size_t oldsize,
                           unsigned char guarded) {
    int counted = counted_caller(caller);
    if (rm == RM_UNTRACKED && p && (!counted || !real_usable_size)) {
        void *np = real_realloc(p, n);
        if (np) tab_retire((uintptr_t)np);
        return np;
    }
    size_t keep = 0;
    if (rm == RM_FREED) keep = oldsize;
    else if (rm == RM_UNTRACKED && p) keep = real_usable_size(p);
    void *np = counted ? guard_new(n) : real_malloc(n);
    if (!np) {
        if (rm == RM_FREED) tab_insert_as((uintptr_t)p, oldsize, guarded);
        return NULL;
    }
    if (!counted) tab_retire((uintptr_t)np);
    if (keep) memcpy(np, p, keep < n ? keep : n);
    if (rm == RM_FREED) tracked_release(p, oldsize, guarded);
    else if (rm == RM_UNTRACKED && p) real_free(p);
    return np;
}

__attribute__((constructor)) static void init_guard(void) {
    const char *v = getenv("SUSHI_LEAKCHECK_GUARD");
    long page = sysconf(_SC_PAGESIZE);
    g_page = page > 0 ? (size_t)page : 4096;
    g_guard = v && v[0] == '1' && v[1] == '\0';
    const char *limit = getenv("SUSHI_LEAKCHECK_GUARD_LIMIT");
    g_guard_limit = limit ? strtol(limit, NULL, 10) : 0;
}

/* ---- the main-executable text range, resolved once before main() --------- */
#if defined(__APPLE__)
__attribute__((constructor)) static void init_range(void) {
    /* With DYLD_INSERT_LIBRARIES the main executable is NOT image 0, so find the
     * one MH_EXECUTE image explicitly. */
    uint32_t count = _dyld_image_count();
    for (uint32_t i = 0; i < count; i++) {
        const struct mach_header *mh = _dyld_get_image_header(i);
        if (!mh || mh->filetype != MH_EXECUTE) continue;
        unsigned long sz = 0;
        uint8_t *text = getsegmentdata((const struct mach_header_64 *)mh, "__TEXT", &sz);
        if (text && sz) {
            g_text_lo = (uintptr_t)text;
            g_text_hi = g_text_lo + sz;
        }
        break;
    }
}
#else
static int phdr_cb(struct dl_phdr_info *info, size_t size, void *data) {
    (void)size; (void)data;
    if (info->dlpi_name && info->dlpi_name[0] != '\0') return 0; /* not main exe */
    for (int i = 0; i < info->dlpi_phnum; i++) {
        const ElfW(Phdr) *ph = &info->dlpi_phdr[i];
        if (ph->p_type == PT_LOAD && (ph->p_flags & PF_X)) {
            uintptr_t lo = (uintptr_t)info->dlpi_addr + ph->p_vaddr;
            uintptr_t hi = lo + ph->p_memsz;
            if (!g_text_lo || lo < g_text_lo) g_text_lo = lo;
            if (hi > g_text_hi) g_text_hi = hi;
        }
    }
    return 1; /* stop after the main program */
}
__attribute__((constructor)) static void init_range(void) {
    dl_iterate_phdr(phdr_cb, NULL);
}
#endif

/* ---- the interposed entry points ----------------------------------------- */
#if defined(__APPLE__)
#define WRAP(name) sushi_##name
#else
#define WRAP(name) name
#endif

void *WRAP(malloc)(size_t n) {
    void *caller = __builtin_return_address(0);
    if (!g_ready) {
        init_reals();
#if !defined(__APPLE__)
        if (!g_ready) return boot_alloc(n);
#endif
    }
    if (g_guard && counted_caller(caller)) return guard_new(n);
    void *p = real_malloc(n);
    if (p) track_or_retire(p, n, caller);
    return p;
}

void *WRAP(calloc)(size_t cnt, size_t sz) {
    void *caller = __builtin_return_address(0);
    if (!g_ready) {
        init_reals();
#if !defined(__APPLE__)
        if (!g_ready) {
            size_t n = cnt * sz;
            void *b = boot_alloc(n);
            if (b) memset(b, 0, n);
            return b;
        }
#endif
    }
    if (g_guard && counted_caller(caller)) {
        if (sz && cnt > SIZE_MAX / sz) { errno = ENOMEM; return NULL; }
        return guard_new(cnt * sz);
    }
    void *p = real_calloc(cnt, sz);
    if (p) track_or_retire(p, cnt * sz, caller);
    return p;
}

void *WRAP(realloc)(void *p, size_t n) {
    void *caller = __builtin_return_address(0);
    if (!g_ready) init_reals();
#if !defined(__APPLE__)
    if (in_boot(p)) {
        void *np = WRAP(malloc)(n);
        if (np && p) {
            size_t avail = (size_t)((g_boot + sizeof(g_boot)) - (char *)p);
            memcpy(np, p, n < avail ? n : avail);
        }
        return np;
    }
#endif
    size_t oldsize = 0;
    unsigned char guarded = 0;
    int rm = p ? tab_remove_as((uintptr_t)p, &oldsize, &guarded) : RM_UNTRACKED;
    if (rm == RM_DOUBLE_FREE) {
        /* realloc of an already-freed block: same defect class as a double free,
         * counted the same way. Nothing was debited, so the balance is unchanged. */
        lock();
        g_double_frees += 1;
        unlock();
        emit("SUSHI_LEAKCHECK: DOUBLE_FREE (realloc of freed block)\n", 54);
    }
    if (g_guard) return guard_realloc(p, n, caller, rm, oldsize, guarded);
    int had = (rm == RM_FREED);
    void *np = real_realloc(p, n);
    if (!np) {
        if (had) tab_insert((uintptr_t)p, oldsize); /* realloc failed; keep old */
        return NULL;
    }
    track_or_retire(np, n, caller);
    return np;
}

void WRAP(free)(void *p) {
    if (!p) return;
#if !defined(__APPLE__)
    if (in_boot(p)) return; /* bootstrap arena: never handed to the real free */
#endif
    if (!g_ready) init_reals();
    size_t size = 0;
    unsigned char guarded = 0;
    int rm = tab_remove_as((uintptr_t)p, &size, &guarded);
    if (rm == RM_FREED && guarded) {
        guard_unmap(p, size);
        return;
    }
    if (rm == RM_DOUBLE_FREE) {
        lock();
        g_double_frees += 1;
        unlock();
        emit("SUSHI_LEAKCHECK: DOUBLE_FREE\n", 29);
        /* Deliberately WITHHOLD the pointer from the real allocator. Handing it
         * over aborts the process, which kills the destructor before it can report
         * -- the runner then sees no report line and scores the run as a SKIP, so
         * the most severe defect the gate can encounter used to be the one it was
         * least able to report. Withholding costs one leaked block in an already
         * broken program and buys an attributable failure. */
        return;
    }
    real_free(p);
}

/* The usable size of a guard block is its requested size. */
#if defined(__APPLE__)
size_t sushi_malloc_size(const void *p) {
    size_t n;
    if (g_guard && p && tab_find_guarded((uintptr_t)p, &n)) return n;
    return malloc_size(p);
}
#else
size_t malloc_usable_size(void *p) {
    size_t n;
    if (!p || in_boot(p)) return 0;
    if (g_guard && tab_find_guarded((uintptr_t)p, &n)) return n;
    if (!g_ready) init_reals();
    return real_usable_size ? real_usable_size(p) : 0;
}
#endif

#if defined(__APPLE__)
#define DYLD_INTERPOSE(_repl, _orig)                                            \
    __attribute__((used)) static struct {                                      \
        const void *repl;                                                      \
        const void *orig;                                                      \
    } _interpose_##_orig __attribute__((section("__DATA,__interpose"))) = {     \
        (const void *)(uintptr_t)&_repl, (const void *)(uintptr_t)&_orig }
DYLD_INTERPOSE(sushi_malloc, malloc);
DYLD_INTERPOSE(sushi_calloc, calloc);
DYLD_INTERPOSE(sushi_realloc, realloc);
DYLD_INTERPOSE(sushi_free, free);
DYLD_INTERPOSE(sushi_malloc_size, malloc_size);
#endif

/* The per-process descriptor directory. Both names are absolute, so no allocation
 * and no getpid() formatting is needed on the exit path. */
#ifdef __APPLE__
#define SUSHI_FD_DIR "/dev/fd"
#else
#define SUSHI_FD_DIR "/proc/self/fd"
#endif

static long g_fds_at_start = -1;

/* Count the descriptors this process holds, excluding 0, 1, 2 and the directory
 * handle opened to do the counting. -1 means the directory could not be read, which
 * is reported rather than guessed at. */
static long count_open_fds(void) {
    DIR *dir = opendir(SUSHI_FD_DIR);
    if (dir == NULL) return -1;
    int dir_fd = dirfd(dir);
    long count = 0;
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        if (entry->d_name[0] < '0' || entry->d_name[0] > '9') continue;  /* . and .. */
        long fd = strtol(entry->d_name, NULL, 10);
        if (fd <= 2) continue;                 /* stdin, stdout, stderr */
        if (dir_fd >= 0 && fd == dir_fd) continue;
        count++;
    }
    closedir(dir);
    return count;
}

__attribute__((constructor)) static void note_starting_fds(void) {
    g_fds_at_start = count_open_fds();
}

__attribute__((destructor)) static void report(void) {
    lock();
    long bytes = g_live_bytes;
    long blocks = g_live_blocks;
    long doubles = g_double_frees;
    unlock();
    /* A negative balance means more was debited than credited -- an over-free the
     * double-free detector did not attribute (e.g. a free of an interior pointer,
     * or a tracked block whose insert lost the table race). It is reported, not
     * clamped away: clamping is what let over-freeing masquerade as a clean run.
     * `leaked` keeps its non-negative meaning so existing consumers are unaffected. */
    long over = 0;
    if (bytes < 0) { over = -bytes; bytes = 0; }
    if (blocks < 0) blocks = 0;
    /* -1 when either count failed, so the runner skips loudly instead of reading a
     * meaningless delta as a clean run. */
    long fds_now = count_open_fds();
    long fd_delta = (g_fds_at_start < 0 || fds_now < 0) ? -1 : fds_now - g_fds_at_start;
    char buf[200];
    int n = snprintf(buf, sizeof(buf),
                     "SUSHI_LEAKCHECK: leaked=%ld blocks=%ld double_frees=%ld "
                     "over_freed=%ld open_fds=%ld guard=%d\n",
                     bytes, blocks, doubles, over, fd_delta, g_guard);
    if (n > 0) emit(buf, (size_t)n); /* stderr; keep stdout pristine */
}
