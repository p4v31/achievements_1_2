/* Execute the actual assembled ATmega8 firmware in pinned upstream simavr.
 * UART rows are UDR writes, NOT observations of the physical TX pin.
 * The harness also checks UDRE before every write, interrupt duration and
 * continuous operation of the hardware counter.
 * Usage: sim_test timers.hex cycles [rx_schedule.csv]
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include "sim_avr.h"
#include "sim_hex.h"
#include "sim_elf.h"
#include "sim_io.h"
#include "avr_uart.h"
#include "avr_ioport.h"

static avr_t *cpu;
static unsigned long long last_compare;
static unsigned pin_seen;
static uint32_t pin_value;

static void uart_out(struct avr_irq_t *irq, uint32_t value, void *param) {
    printf("UART,%llu,%u,%u,%u,%u,%lld\n",
        (unsigned long long)cpu->cycle, value & 255,
        cpu->data[10], cpu->data[9], cpu->data[11],
        (long long)(cpu->cycle-last_compare));
}

static void pin(struct avr_irq_t *irq, uint32_t value, void *param) {
    value &= 1;
    if (!pin_seen || value != pin_value) {
        pin_seen=1; pin_value=value; last_compare=cpu->cycle;
        printf("COMPARE,%llu,%u\n", (unsigned long long)cpu->cycle, value);
    }
}

int main(int argc, char **argv) {
    if (argc<3) return 2;
    elf_firmware_t fw={0};
    sim_setup_firmware(argv[1], 0, &fw, "sim_test");
    cpu=avr_make_mcu_by_name("atmega8");
    if (!cpu || avr_init(cpu)) return 3;
    cpu->frequency=8000000; cpu->log=0;
    avr_load_firmware(cpu, &fw);
    uint32_t flags=0;
    avr_ioctl(cpu, AVR_IOCTL_UART_SET_FLAGS('0'), &flags);
    avr_irq_register_notify(
        avr_io_getirq(cpu,AVR_IOCTL_UART_GETIRQ('0'),UART_IRQ_OUTPUT),uart_out,NULL);
    avr_irq_register_notify(
        avr_io_getirq(cpu,AVR_IOCTL_IOPORT_GETIRQ('B'),IOPORT_IRQ_PIN1),pin,NULL);
    avr_irq_t *rx=avr_io_getirq(cpu,AVR_IOCTL_UART_GETIRQ('0'),UART_IRQ_INPUT);
    FILE *input=argc>3 ? fopen(argv[3],"r") : NULL;
    if (argc>3 && !input) return 5;
    unsigned long long at=~0ULL; unsigned byte=0;
    if (input && fscanf(input,"%llu,%u",&at,&byte)!=2) at=~0ULL;
    unsigned long long stop=strtoull(argv[2],NULL,10), snapshot=10000;
    unsigned long long irq_start=0, max_irq=0;
    unsigned timer_started=0, stops=0, udre_errors=0, irq_count=0, udr_probes=0;
    while (cpu->cycle<stop) {
        if (cpu->cycle>=at) {
            avr_raise_irq(rx,byte);
            printf("RX,%llu,%u\n",(unsigned long long)cpu->cycle,byte);
            if (fscanf(input,"%llu,%u",&at,&byte)!=2) at=~0ULL;
        }
        if (cpu->pc==0x0c) { irq_start=cpu->cycle; irq_count++; }
        uint16_t op=cpu->flash[cpu->pc] | ((uint16_t)cpu->flash[cpu->pc+1]<<8);
        if (op==0xb82c) {
            udr_probes++;
            if (!(cpu->data[0x2b] & (1<<5))) udre_errors++;
        }
        int state=avr_run(cpu);
        if (state==cpu_Done || state==cpu_Crashed) return 4;
        if (irq_start && cpu->sreg[S_I]) {
            unsigned long long elapsed=cpu->cycle-irq_start;
            if (elapsed>max_irq) max_irq=elapsed;
            irq_start=0;
        }
        if (cpu->data[0x4e]&7) timer_started=1;
        else if (timer_started) stops++;
        if (cpu->cycle>=snapshot) {
            unsigned bank=0x100+cpu->data[11];
            printf("STATE,%llu,%u,%u,%u,%u,%u,%u,%u\n",
                (unsigned long long)cpu->cycle,
                cpu->data[bank]*256,cpu->data[bank+1]*256,
                cpu->data[bank+2]-2,cpu->data[bank+3]-2,
                cpu->data[bank+4],cpu->data[0x60],cpu->data[0x64]);
            snapshot+=10000;
        }
    }
    printf("END,%llu,%u,%u,%llu,%u,%u,%u\n",
        (unsigned long long)cpu->cycle,stops,udre_errors,max_irq,irq_count,cpu->data[0x64],udr_probes);
    if(input) fclose(input);
    avr_terminate(cpu);
    return 0;
}
