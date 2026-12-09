/* The guard mode of the interposer (#1399), one case for each argument. Every call to the
 * allocator comes from the main executable, so every block is a tracked block. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(__APPLE__)
#include <malloc/malloc.h>
#define USABLE_SIZE(p) malloc_size(p)
#else
#include <malloc.h>
#define USABLE_SIZE(p) malloc_usable_size(p)
#endif

static volatile char sink;

int main(int argc, char **argv) {
    const char *mode = argc > 1 ? argv[1] : "";
    if (strcmp(mode, "leak") == 0) {
        void *kept = malloc(13);
        void *gone = malloc(100);
        free(gone);
        printf("kept=%d\n", kept != NULL);
        return 0;
    }
    if (strcmp(mode, "double") == 0) {
        void *p = malloc(64);
        free(p);
        free(p);
        return 0;
    }
    if (strcmp(mode, "overwrite") == 0) {
        char *p = malloc(13);
        p[13] = 'x';
        free(p);
        return 0;
    }
    if (strcmp(mode, "overread") == 0) {
        char *p = malloc(13);
        sink = p[13];
        free(p);
        return 0;
    }
    if (strcmp(mode, "inbounds") == 0) {
        char *p = malloc(13);
        memset(p, 'a', 13);
        sink = p[12];
        free(p);
        p = malloc(0);
        free(p);
        return 0;
    }
    if (strcmp(mode, "realloc") == 0) {
        char *p = malloc(5);
        memcpy(p, "abcde", 5);
        p = realloc(p, 40000);
        int grown = p != NULL && memcmp(p, "abcde", 5) == 0;
        p[39999] = 'z';
        p = realloc(p, 3);
        int shrunk = p != NULL && memcmp(p, "abc", 3) == 0;
        free(p);
        printf("grown=%d shrunk=%d\n", grown, shrunk);
        return 0;
    }
    if (strcmp(mode, "calloc") == 0) {
        unsigned char *z = calloc(7, 3);
        int zeroed = 1;
        for (int i = 0; i < 21; i++) zeroed &= z[i] == 0;
        free(z);
        volatile size_t half = SIZE_MAX / 2;
        void *huge = calloc(half, 4);
        printf("zeroed=%d overflow_null=%d\n", zeroed, huge == NULL);
        return 0;
    }
    if (strcmp(mode, "many") == 0) {
        long count = argc > 2 ? strtol(argv[2], NULL, 10) : 0;
        char **blocks = calloc((size_t)count, sizeof(char *));
        long got = 0;
        for (long i = 0; i < count; i++) {
            blocks[i] = malloc(24);
            if (blocks[i]) { memset(blocks[i], 'a', 24); got++; }
        }
        sink = blocks[count - 1][24];
        for (long i = 0; i < count - 1; i++) free(blocks[i]);
        free(blocks);
        printf("got=%ld of %ld\n", got, count);
        return 0;
    }
    if (strcmp(mode, "size") == 0) {
        void *p = malloc(13);
        printf("size=%zu\n", (size_t)USABLE_SIZE(p));
        free(p);
        return 0;
    }
    return 2;
}
