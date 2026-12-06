/* SPDX-License-Identifier: MIT */
/* KEBAB-only retained splash snapshot. No hardware configuration writes.
 * Caller runs in the existing normal-thread capture context. No competing
 * display power/mode writer exists in this kernel; mappings are retained and
 * readonly through the last read, then released in reverse acquisition order. */
#include <IOKit/IOMemoryDescriptor.h>
#include "KebabDisplayObservation.c"
#include "KebabSmmuObservation.h"
struct KebabNativeDisplaySnapshot {
    uint32_t magic,schema,bytes,flags;
    uint32_t dpu_result,smmu_result,gcc_ahb,reads,attempts,failed_region;
    uint32_t failed_offset_low,failed_offset_high,gop_low,gop_high;
    KebabDisplayObservation dpu;
    KebabSmmuObservation smmu;
};
static_assert(sizeof(KebabNativeDisplaySnapshot)==496,"fixed readonly snapshot schema1");
struct KebabNativeDisplayMaps {
    IOMemoryDescriptor *memory[5];IOMemoryMap *map[5];uintptr_t address[5];
};
static bool kebab_display_map(KebabNativeDisplayMaps *m,unsigned i,uint64_t base,uint64_t size)
{
    m->memory[i]=IOMemoryDescriptor::withPhysicalAddress(base,size,kIODirectionIn);
    if(!m->memory[i])return false;
    m->map[i]=m->memory[i]->map(kIOMapAnywhere|kIOMapInhibitCache|kIOMapReadOnly);
    if(!m->map[i])return false;
    m->address[i]=m->map[i]->getVirtualAddress();
    return m->address[i] && m->map[i]->getLength()>=size;
}
static uint32_t kebab_display_load(uintptr_t base,size_t offset)
{ return *(volatile const uint32_t *)(base+offset); }
static int kebab_display_native_read(void *cookie,unsigned region,size_t offset,uint32_t *out)
{
    KebabNativeDisplayMaps *m=(KebabNativeDisplayMaps *)cookie;
    if(region>1 || !out || !m->address[region+1])return -1;
    uint32_t gcc=kebab_display_load(m->address[0],0xb00c);
    if(!(gcc&1) || (gcc&0x80000000u))return -1;
    *out=kebab_display_load(m->address[region+1],offset);return 0;
}
static int kebab_smmu_native_read(void *cookie,size_t offset,uint32_t *out)
{
    KebabNativeDisplayMaps *m=(KebabNativeDisplayMaps *)cookie;
    uint32_t gcc=kebab_display_load(m->address[0],0xb00c);
    if(!(gcc&1) || (gcc&0x80000000u))return -1;
    uint32_t gdsc=kebab_display_load(m->address[1],0x3000);
    if(!(gdsc&0x80000000u) || (gdsc&1) ||
       (kebab_display_load(m->address[1],0x2080)&0x80000000u) ||
       (kebab_display_load(m->address[1],0x200c)&0x80000000u))return -1;
    if(!out || (offset&3) || offset>0x100000-4 || !m->address[3])return -1;
    *out=kebab_display_load(m->address[3],offset);return 0;
}
/* Successful return means immutable snapshot bytes exist. Per-subsystem
 * result and flags retain hardware failures; neither bit means ownership,
 * a DMA mapping, hardware IRQ delivery or completed scanout. */
static int kebab_native_display_snapshot(uint64_t framebuffer,KebabNativeDisplaySnapshot *out)
{
    static volatile uint32_t busy=0;
    if(!out)return 22;
    if(!__sync_bool_compare_and_swap(&busy,0,1))return 16;
    memset(out,0,sizeof *out);out->magic=0x3153484b;out->schema=1;out->bytes=sizeof *out;
    out->gop_low=(uint32_t)framebuffer;out->gop_high=(uint32_t)(framebuffer>>32);
    out->dpu_result=KebabDisplayReadIoError;out->smmu_result=95;
    KebabNativeDisplayMaps m={};KebabDisplayReadResult r={};
    if(!kebab_display_map(&m,0,0x00100000,0x10000))goto done;
    out->gcc_ahb=kebab_display_load(m.address[0],0xb00c);
    if(!(out->gcc_ahb&1) || (out->gcc_ahb&0x80000000u)) {out->dpu_result=KebabDisplayReadPowerUnavailable;goto done;}
    if(!kebab_display_map(&m,1,0x0af00000,0x4000) || !kebab_display_map(&m,2,0x0ae00000,0x70000))goto done;
    {
        KebabDisplayReadIo io={&m,{0x4000,0x70000},kebab_display_native_read};
        out->dpu_result=KebabDisplayObserve(&io,&out->dpu,&r);
    }
    if(!out->dpu_result)out->flags|=1;
    if(!out->dpu_result && out->dpu.mdss_version==0x60000000u && out->dpu.mdp_version==0x60000000u) {
        out->smmu_result=2;
        if(kebab_display_map(&m,3,0x15000000,0x100000)) {
            KebabSmmuReadIo io={&m,0x100000,kebab_smmu_native_read};
            out->smmu_result=KebabSmmuObserve(&io,&out->smmu);
            if(!out->smmu_result)out->flags|=2;
        }
    }
done:
    out->reads=r.reads;out->attempts=r.attempts;out->failed_region=r.failed_region;
    out->failed_offset_low=(uint32_t)r.failed_offset;out->failed_offset_high=(uint32_t)((uint64_t)r.failed_offset>>32);
    for(unsigned n=4;n;n--) {
        unsigned i=n-1;
        if(m.map[i])m.map[i]->release();
        if(m.memory[i])m.memory[i]->release();
    }
    __sync_lock_release(&busy);return 0;
}

#include "KebabThermalObservation.h"
struct KebabNativeThermalSnapshot {
    uint32_t magic,schema,bytes,flags,result[2],reserved[2];
    KebabThermalObservation controller[2];
};
static_assert(sizeof(KebabNativeThermalSnapshot)==320,"fixed TSENS24xx schema1");
struct KebabNativeThermalRead { KebabNativeDisplayMaps *maps;unsigned first; };
static int kebab_thermal_native_read(void *cookie,unsigned region,size_t offset,uint32_t *out)
{
    KebabNativeThermalRead *r=(KebabNativeThermalRead *)cookie;
    if(region>1 || !out || !r->maps->address[r->first+region])return -1;
    *out=kebab_display_load(r->maps->address[r->first+region],offset);return 0;
}
static int kebab_native_thermal_snapshot(KebabNativeThermalSnapshot *out)
{
    if(!out)return 22;
    memset(out,0,sizeof *out);out->magic=0x314e5354;out->schema=1;out->bytes=sizeof *out;
    KebabNativeDisplayMaps m={};
    static const uint64_t control[]={0x0c222000,0x0c223000},tm[]={0x0c263000,0x0c265000};
    for(unsigned i=0;i<2;i++) {
        out->result[i]=KebabThermalIoError;
        if(!kebab_display_map(&m,2*i,control[i],8) || !kebab_display_map(&m,2*i+1,tm[i],0x1ff))continue;
        KebabNativeThermalRead read={&m,2*i};
        KebabThermalReadIo io={&read,{8,0x1ff},kebab_thermal_native_read};
        out->result[i]=KebabThermalObserve(&io,&out->controller[i]);
        if(!out->result[i])out->flags|=1u<<i;
    }
    for(unsigned n=4;n;n--) {
        unsigned i=n-1;if(m.map[i])m.map[i]->release();if(m.memory[i])m.memory[i]->release();
    }
    return 0;
}
