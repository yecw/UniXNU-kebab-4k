/*
 * Kebab bring-up stubs.
 *
 * The UniXNU XNU patches reference device probe entry points that only exist
 * when the matching native driver archive is linked.  The kebab kernel does not
 * build those drivers yet, so this archive provides weak no-op definitions.
 * Weak symbols let a real driver override them later.
 */
#define KSTUB __attribute__((weak))

KSTUB void native_adreno_firmware_probe(void) {}
KSTUB void native_constants_probe(void) {}
KSTUB void native_legacy_display_late_probe(void) {}
KSTUB void native_legacy_display_probe(void) {}
KSTUB void native_mobile_display_provider_probe(void) {}
KSTUB void native_mobile_graphics_client_probe(void) {}
KSTUB void native_offline_gpu_publish(void) {}
KSTUB void native_verified_root_probe(void) {}

KSTUB void native_owner_root_accepted_checkpoint(int a, int b) { (void)a; (void)b; }
KSTUB void native_owner_root_checkpoint(int a, int b, int c) { (void)a; (void)b; (void)c; }
KSTUB int  native_owner_publish_boot_manifest(int a, const char *b, int c, const char *d)
{ (void)a; (void)b; (void)c; (void)d; return 0; }
/* native_verified_block_root_authorized: provided by drivers/KebabBlockStorage */
KSTUB int  native_ram_block_volume_seed(const char *a, int *b, char *c, unsigned long d,
                                        unsigned long *e, unsigned long *f, unsigned char *g)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; return 0; }

/* Referenced through __attribute__((weak_import)) by the GPU addon mount patch;
 * a static kernel link still needs a definition when no provider is present. */
KSTUB int  native_ram_block_gpu_addon(const unsigned char **a, unsigned long long *b)
{ (void)a; (void)b; return 0; }

/* NativeRamBlock declares these weak_import; a static kernel link still needs
 * definitions. A zero store mode / no GPT keeps the Data disk volatile, which
 * is what this port wants until a persistent window exists. */
KSTUB int  native_ufs_store_mode(void) { return 0; }
KSTUB int  native_ufs_store_gpt_check(void) { return 0; }
KSTUB int  native_ufs_store_open(unsigned long long a, unsigned long long *b, const char **c)
{ (void)a; (void)b; (void)c; return -1; }
KSTUB int  native_ufs_store_read(unsigned long long a, unsigned int b, void *c)
{ (void)a; (void)b; (void)c; return -1; }
KSTUB int  native_ufs_store_write(unsigned long long a, unsigned int b, const void *c)
{ (void)a; (void)b; (void)c; return -1; }
KSTUB int  native_ufs_store_write_cached(unsigned long long a, unsigned int b, const void *c)
{ (void)a; (void)b; (void)c; return -1; }
KSTUB int  native_ufs_store_sync(void) { return -1; }

/* LegacyDisplayProbe's late probe calls the HID/keystore/touch/cpufreq/GPU-power
 * probes unconditionally; this board has none of those kits yet, so the display
 * path links against weak no-ops that the real kits can override later. */
__attribute__((weak)) void native_hid_input_probe(void) {}
__attribute__((weak)) void native_keystore_probe(void) {}
__attribute__((weak)) void native_touch_probe(void) {}
__attribute__((weak)) void sheng_cpufreq_probe(void) {}
__attribute__((weak)) void sheng_gpu_power_probe(void) {}

/* GPU/DPU providers the display kit imports. This board has no Adreno or UFS
 * DPU kit yet, so the display links against no-ops; the real kits override
 * these weak definitions when they arrive. */
__attribute__((weak)) int native_adreno_fences(unsigned int *a, unsigned int *b)
{ (void)a; (void)b; return 0; }
__attribute__((weak)) int native_adreno_fences_detail(unsigned int *a, unsigned int *b, unsigned int *c)
{ (void)a; (void)b; (void)c; return 0; }
__attribute__((weak)) unsigned int native_ufs_dpu_map(unsigned int slot, const unsigned long long *pages, unsigned int count)
{ (void)slot; (void)pages; (void)count; return 0; }
__attribute__((weak)) volatile unsigned int native_ufs_dpu_state;
__attribute__((weak)) void native_legacy_vsync_observed(unsigned int event, unsigned int hz)
{ (void)event; (void)hz; }
__attribute__((weak)) int native_gpu_trace_enabled(void) { return 0; }
__attribute__((weak)) void native_gpu_trace_record(void) {}

/* The legacy display probe drives the boot-progress scanout helpers. This board
 * runs without the progress component, so they are weak no-ops. */
__attribute__((weak)) void boot_progress_cancel_scanout(void) {}
__attribute__((weak)) void boot_progress_prepare_scanout(void) {}
__attribute__((weak)) void boot_progress_pulse_anchor(void) {}
__attribute__((weak)) void boot_progress_stage(const char *stage) { (void)stage; }

/* KDP-over-USB lives in a patch this board does not carry yet. */
__attribute__((weak)) _Bool kdp_serial_panic_reenter(void) { return 0; }

/*
 * Temporary, phase-1 stubs for the A650 driver's publish path: the GOP handoff
 * lives in NvGOPPresenter (built with the reference's legacy-display archive)
 * and the boot-log export in the reference's BootLog.c, neither of which this
 * board builds yet. The read-only probe (pipa-gpu=1) never reaches them; the
 * publish modes do, so replace these with the real providers before phase 3. */
__attribute__((weak)) int boot_log_export_put(unsigned int generation, unsigned int total,
    unsigned int offset, const void *data, unsigned int size)
{ (void)generation; (void)total; (void)offset; (void)data; (void)size; return 0; }
__attribute__((weak)) int native_gop_handoff_call(unsigned int op, void *task,
    const void *in, unsigned long inSize, void *out, unsigned long outSize)
{ (void)op; (void)task; (void)in; (void)inSize; (void)out; (void)outSize; return 0xE00002C7; }

/* Phase-1 temporary: the rest of the A650 publish/submit path's providers. The GOP
 * presenter would supply the scanout memory, the board probe the DCVS table, and the
 * kernel patch the pmap walk; the read-only probe touches none of them. */
struct IOMemoryDescriptor;
__attribute__((weak)) struct IOMemoryDescriptor *native_gop_handoff_memory(void) { return 0; }
__attribute__((weak)) volatile unsigned int native_gpu_dcvs[15];
__attribute__((weak)) unsigned int native_pmap_user_mappings(unsigned int page, void **pmap,
    unsigned long long *va, char *name)
{ (void)page; (void)pmap; (void)va; (void)name; return 0; }
