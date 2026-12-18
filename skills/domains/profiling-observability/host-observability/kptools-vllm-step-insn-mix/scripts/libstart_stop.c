/* my_start_stop.c — 20-line self-written replacement for libstart_stop.so
 *
 * Build:
 *   gcc -shared -fPIC -O2 -o libstart_stop.so libstart_stop.c
 *
 * The dr_app_* symbols are exported by libdynamorio.so.  This helper has two
 * viable resolution paths: (a) build_helpers.sh links libdynamorio when DR_ROOT
 * is set (DT_NEEDED), or (b) it is built without the link and dr_capture_hook.py
 * preloads libdynamorio.so with RTLD_GLOBAL before dlopen.  Note: merely adding
 * <DR>/build/lib64/release to LD_LIBRARY_PATH is NOT enough for an unlinked
 * helper -- unresolved symbols of a dlopen'd object are resolved only in the
 * global scope (main program + its deps + RTLD_GLOBAL libs), so the preload is
 * required in path (b).  The marker instructions are
 * what the roi_classify client scans for in the instruction stream:
 *   orr x4, x4, x4  -> 0xAA040084  (ROI start)
 *   orr x5, x5, x5  -> 0xAA0500A5  (ROI end)
 * Verify the encoding with:  objdump -d libstart_stop.so | grep aa04
 */
#include <stdint.h>

extern int dr_app_setup(void);
extern void dr_app_start(void);
extern void dr_app_stop_and_cleanup(void);

int  set_dynamorio(void)       { return dr_app_setup(); }
void start_dynamorio(void)     { dr_app_start(); }
void stop_clean_dynamorio(void){ dr_app_stop_and_cleanup(); }

void roi_mark_start(void) {
    __asm__ volatile("orr x4, x4, x4" ::: "memory");  /* 0xAA040084 */
}
void roi_mark_end(void) {
    __asm__ volatile("orr x5, x5, x5" ::: "memory");  /* 0xAA0500A5 */
}
