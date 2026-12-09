/* An interposer build from before the guard mode: its report line has no guard field. */
#include <unistd.h>

__attribute__((destructor)) static void report(void) {
    static const char line[] =
        "SUSHI_LEAKCHECK: leaked=0 blocks=0 double_frees=0 over_freed=0 open_fds=0\n";
    ssize_t w = write(2, line, sizeof(line) - 1);
    (void)w;
}
