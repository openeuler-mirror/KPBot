/* roi_classify_client.c — REFERENCE implementation of libroi_classify.so
 *
 * !!! This is the "self-write" fallback described in the skill's §5 Step 3–4. The
 * canonical, field-proven artefact is the prebuilt libroi_classify.so — copy
 * that binary whenever you can; only build this if it is unavailable.
 *
 * This source has NOT been compiled against a specific DynamoRIO release in
 * this skill. Before trusting it:
 *   - confirm the clean-call / drmgr note signatures match your DR version;
 *   - confirm the SIMD/FP register enum names (DR_REG_Q0.., DR_REG_S0..)
 *     exist for AArch64 in your dr_ir_opnd.h;
 *   - run the debug probe:  dr_app_running_under_dynamorio() in the app thread
 *     and a 10-line bb-count probe, to prove bb events fire before believing
 *     a non-empty dump.
 *
 * Semantics implemented (must match the reference binary):
 *   1. register drmgr_register_bb_app2app_event, scan ORIGINAL app instrs;
 *   2. marker  orr x4,x4,x4 -> insert h_set_roi(1);  orr x5,x5,x5 -> h_set_roi(0),
 *      the set_roi clean call goes BEFORE the marker instr;
 *   3. per-bb clean call h_bb(codes, n) counts five classes while ROI active:
 *        mem operand -> ld-st ; branch -> br ; SIMD reg -> asimd ;
 *        scalar FP reg -> scalar-fp ; else -> dp-gpr
 *      (precedence matches §5 Step 3–4);
 *   4. on h_set_roi 1->0, write one ROICLASS_END line to the dump path
 *      (third field of "-client_lib <so>;0;<dump>") and fflush;
 *   5. ROI state is PER-THREAD: only the marker thread counts; other threads
 *      keep in_roi=0 so their bbs are ignored.
 *
 * Register through DYNAMORIO_OPTIONS with -code_api present, e.g.:
 *   -code_api -client_lib /path/libroi_classify.so;0;/tmp/roiclass_dump.txt
 *
 * Build (see build_helpers.sh --client):
 *   gcc -shared -fPIC -O2 -DLINUX -DARM_64 -DUNIX \
 *       -I<DR>/ext/include -I<DR>/build/include \
 *       -o libroi_classify.so roi_classify_client.c
 */
#include "dr_api.h"
#include "drmgr.h"
#include <string.h>
#include <stdint.h>

#define CLS_LDST  0
#define CLS_BR    1
#define CLS_ASIMD 2
#define CLS_FP    3
#define CLS_GPR   4
#define NCLS      5

typedef struct {
    int      in_roi;
    uint64_t c[NCLS];
} roi_tls_t;

typedef struct codes_node {
    void              *ptr;
    size_t             size;
    struct codes_node *next;
} codes_node;

static int        tls_idx;
static void      *dump_mutex;
static void      *codes_mutex;
static file_t     dump_file;
static const char *dump_path = "/tmp/roiclass_dump.txt";
static codes_node *codes_head;

/* ---- classification (instrumentation time) ------------------------- */
static bool is_simd_reg(reg_id_t r)
{
    return r >= DR_REG_Q0 && r <= DR_REG_Q31;
}
static bool is_fp_scalar_reg(reg_id_t r)
{
    return (r >= DR_REG_S0 && r <= DR_REG_S31) ||
           (r >= DR_REG_D0 && r <= DR_REG_D31);
}

static int classify(instr_t *in)
{
    uint i, n;
    n = instr_num_dsts(in);
    for (i = 0; i < n; i++)
        if (opnd_is_memory_reference(instr_get_dst(in, i)))
            return CLS_LDST;
    n = instr_num_srcs(in);
    for (i = 0; i < n; i++)
        if (opnd_is_memory_reference(instr_get_src(in, i)))
            return CLS_LDST;

    if (instr_is_cbr(in) || instr_is_ubr(in) || instr_is_mbr(in) ||
        instr_is_call(in) || instr_is_return(in))
        return CLS_BR;

    n = instr_num_dsts(in);
    for (i = 0; i < n; i++) {
        opnd_t o = instr_get_dst(in, i);
        if (opnd_is_reg(o) && is_simd_reg(opnd_get_reg(o)))
            return CLS_ASIMD;
    }
    n = instr_num_srcs(in);
    for (i = 0; i < n; i++) {
        opnd_t o = instr_get_src(in, i);
        if (opnd_is_reg(o) && is_simd_reg(opnd_get_reg(o)))
            return CLS_ASIMD;
    }

    n = instr_num_dsts(in);
    for (i = 0; i < n; i++) {
        opnd_t o = instr_get_dst(in, i);
        if (opnd_is_reg(o) && is_fp_scalar_reg(opnd_get_reg(o)))
            return CLS_FP;
    }
    n = instr_num_srcs(in);
    for (i = 0; i < n; i++) {
        opnd_t o = instr_get_src(in, i);
        if (opnd_is_reg(o) && is_fp_scalar_reg(opnd_get_reg(o)))
            return CLS_FP;
    }
    return CLS_GPR;
}

/* marker:  orr x4,x4,x4 -> 1 ;  orr x5,x5,x5 -> 2 ;  else 0 */
static int marker_of(instr_t *in)
{
    opnd_t od, o;
    reg_id_t d, s1 = DR_REG_INVALID, s2 = DR_REG_INVALID;

    if (instr_get_opcode(in) != OP_orr || instr_num_dsts(in) < 1)
        return 0;
    od = instr_get_dst(in, 0);
    if (!opnd_is_reg(od))
        return 0;
    d = opnd_get_reg(od);
    if (instr_num_srcs(in) > 0) {
        o = instr_get_src(in, 0);
        if (opnd_is_reg(o)) s1 = opnd_get_reg(o);
    }
    if (instr_num_srcs(in) > 1) {
        o = instr_get_src(in, 1);
        if (opnd_is_reg(o)) s2 = opnd_get_reg(o);
    }
    if (d == DR_REG_X4 && s1 == DR_REG_X4 && s2 == DR_REG_X4)
        return 1;
    if (d == DR_REG_X5 && s1 == DR_REG_X5 && s2 == DR_REG_X5)
        return 2;
    return 0;
}

/* ---- runtime handlers (clean calls) -------------------------------- */
static void h_set_roi(int on)
{
    void      *dc = dr_get_current_drcontext();
    roi_tls_t *t  = drmgr_get_tls_field(dc, tls_idx);
    uint64_t   total;

    if (t == NULL)
        return;
    if (on) {
        t->in_roi = 1;
        memset(t->c, 0, sizeof(t->c));
        return;
    }
    if (!t->in_roi)
        return;
    t->in_roi = 0;
    total = t->c[CLS_LDST] + t->c[CLS_BR] + t->c[CLS_ASIMD] +
            t->c[CLS_FP] + t->c[CLS_GPR];
    dr_mutex_lock(dump_mutex);
    drfprintf(dump_file,
              "ROICLASS_END tid=%x ld-st=%llu br=%llu asimd=%llu "
              "scalar-fp=%llu dp-gpr=%llu total=%llu\n",
              dr_get_thread_id(dc),
              (unsigned long long)t->c[CLS_LDST],
              (unsigned long long)t->c[CLS_BR],
              (unsigned long long)t->c[CLS_ASIMD],
              (unsigned long long)t->c[CLS_FP],
              (unsigned long long)t->c[CLS_GPR],
              (unsigned long long)total);
    dr_flush_file(dump_file);
    dr_mutex_unlock(dump_mutex);
}

static void h_bb(int *codes, int n)
{
    void      *dc = dr_get_current_drcontext();
    roi_tls_t *t  = drmgr_get_tls_field(dc, tls_idx);
    int        i;

    if (t == NULL || !t->in_roi)
        return;
    for (i = 0; i < n; i++)
        if (codes[i] >= 0 && codes[i] < NCLS)
            t->c[codes[i]]++;
}

/* ---- instrumentation ---------------------------------------------- */
static dr_emit_flags_t ev_app2app(void *dc, void *tag, instrlist_t *bb,
                                  bool for_trace, bool translating,
                                  void *user_data)
{
    instr_t *in;
    for (in = instrlist_first(bb); in != instrlist_end(bb);
         in = instrlist_next(in)) {
        int m = marker_of(in);
        if (m != 0)
            drmgr_instr_set_note(dc, in, (void *)(intptr_t)m);
    }
    return DR_EMIT_DEFAULT;
}

static dr_emit_flags_t ev_instru2instru(void *dc, void *tag, instrlist_t *bb,
                                        bool for_trace, bool translating,
                                        void *user_data)
{
    instr_t    *in;
    int         n = 0, j = 0;
    int        *codes;
    codes_node *node;

    /* (2) set_roi clean calls, inserted before each marker instr */
    for (in = instrlist_first(bb); in != instrlist_end(bb);
         in = instrlist_next(in)) {
        void *note = drmgr_instr_get_note(dc, in);
        if (note != NULL) {
            int on = ((int)(intptr_t)note == 1) ? 1 : 0;
            drmgr_insert_clean_call(dc, bb, in, (void *)h_set_roi, false, 1,
                                    OPND_CREATE_INT32(on));
        }
    }

    /* (3) per-bb counting clean call at bb entry */
    for (in = instrlist_first(bb); in != instrlist_end(bb);
         in = instrlist_next(in))
        if (!instr_is_meta(in))
            n++;
    if (n == 0)
        return DR_EMIT_DEFAULT;

    codes = (int *)dr_global_alloc((size_t)n * sizeof(int));
    for (in = instrlist_first(bb); in != instrlist_end(bb);
         in = instrlist_next(in))
        if (!instr_is_meta(in))
            codes[j++] = classify(in);

    node = (codes_node *)dr_global_alloc(sizeof(*node));
    node->ptr  = codes;
    node->size = (size_t)n * sizeof(int);
    dr_mutex_lock(codes_mutex);
    node->next = codes_head;
    codes_head = node;
    dr_mutex_unlock(codes_mutex);

    drmgr_insert_clean_call(dc, bb, instrlist_first(bb), (void *)h_bb, false, 2,
                            OPND_CREATE_INTPTR(codes), OPND_CREATE_INT32(n));
    return DR_EMIT_DEFAULT;
}

/* ---- thread / lifecycle ------------------------------------------- */
static void ev_thread_init(void *dc)
{
    roi_tls_t *t = (roi_tls_t *)dr_thread_alloc(dc, sizeof(*t));
    memset(t, 0, sizeof(*t));
    drmgr_set_tls_field(dc, tls_idx, t);
}

static void ev_thread_exit(void *dc)
{
    roi_tls_t *t = drmgr_get_tls_field(dc, tls_idx);
    if (t != NULL)
        dr_thread_free(dc, t, sizeof(*t));
}

static void ev_exit(void)
{
    codes_node *p = codes_head;
    while (p != NULL) {
        codes_node *nx = p->next;
        dr_global_free(p->ptr, p->size);
        dr_global_free(p, sizeof(*p));
        p = nx;
    }
    if (dump_file != INVALID_FILE)
        dr_close_file(dump_file);
    if (dump_mutex != NULL)
        dr_mutex_destroy(dump_mutex);
    if (codes_mutex != NULL)
        dr_mutex_destroy(codes_mutex);
    drmgr_exit();
}

DR_EXPORT void dr_client_main(client_id_t id, int argc, const char *argv[])
{
    (void)id;
    if (argc > 1 && argv[1] != NULL && argv[1][0] != '\0')
        dump_path = argv[1]; /* "-client_lib <so>;0;<dump>" -> argv[1] */

    drmgr_init();
    tls_idx     = drmgr_register_tls_field();
    dump_mutex  = dr_mutex_create();
    codes_mutex = dr_mutex_create();
    dump_file   = dr_open_file(dump_path, DR_FILE_WRITE_APPEND);
    if (dump_file == INVALID_FILE)
        return;

    drmgr_register_thread_init_event(ev_thread_init);
    drmgr_register_thread_exit_event(ev_thread_exit);
    drmgr_register_bb_app2app_event(ev_app2app, NULL);
    drmgr_register_bb_instru2instru_event(ev_instru2instru, NULL);
    dr_register_exit_event(ev_exit);
}
