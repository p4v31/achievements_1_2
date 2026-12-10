; ATmega8, 8 MHz, USART 500000 baud, 8N1.
; Two logical periodic timers; channel B has a deliberate phase shift.
; A 256-cycle character slot leaves time for worst-case ISR bookkeeping.
; The main loop never disables interrupts or accesses Timer1's TEMP latch.
; ISR latency is removed by a TCNT1L-indexed NOP delay line.
; Timed UDR writes target TCNT1L=0x80 with <=4-cycle error; their cadence
; is independent of the main code. TX-pin validation requires hardware.
.include "m8def.inc"
.equ F_CPU = 8000000
.equ TIMER1_INTERVAL = 0x4000
.equ TIMER2_INTERVAL = 0x6000
.if (TIMER1_INTERVAL & 255) != 0
 .error "TIMER1_INTERVAL must be a multiple of 256"
.endif
.if (TIMER2_INTERVAL & 255) != 0
 .error "TIMER2_INTERVAL must be a multiple of 256"
.endif
.if TIMER1_INTERVAL < 256 || TIMER1_INTERVAL > 32512
 .error "TIMER1_INTERVAL outside 0x0100..0x7F00"
.endif
.if TIMER2_INTERVAL < 256 || TIMER2_INTERVAL > 32512
 .error "TIMER2_INTERVAL outside 0x0100..0x7F00"
.endif
.equ REPLY_SLOTS = 6
.equ MAX_PERIOD_SLOTS = 127
.equ P1 = 0
.equ P2 = 1
.equ L1 = 2
.equ L2 = 3
.equ GCD = 4
.equ STR1 = 8
.equ STR2 = 28
.def next_byte = r2
.def send_flag = r3
.def due_a = r4
.def due_b = r5
.def due_c = r6
.def event_time = r7
.def remaining = r8
.def position = r9
.def kind = r10
.def active_bank = r11
; r0, r12..r15 are exclusively ISR context storage.
.dseg
.org 0x60
pending: .byte 1             ; 0 none, 1 reply only, 2 publish staged configuration
cmd_len: .byte 1
cmd_bad: .byte 1
cmd_ready: .byte 1
timing_fault: .byte 1
.org 0x100
bank0: .byte 64
bank1: .byte 64
reply: .byte 6
.org 0x200
command: .byte 32
.cseg
.org 0
 rjmp reset
.org OC1Aaddr
 rjmp irq_slot
.org INT_VECTORS_SIZE

reset:
 cli
 ldi r16,high(RAMEND)
 out SPH,r16
 ldi r16,low(RAMEND)
 out SPL,r16
 clr r1
 ldi XL,0x60
 clr XH
 ldi r16,5
clear_state:
 st X+,r1
 dec r16
 brne clear_state
 ldi XL,low(bank0)
 ldi XH,high(bank0)
 ldi r16,134
clear_banks:
 st X+,r1
 dec r16
 brne clear_banks
 ldi r16,(1<<DDB0)|(1<<DDB1)
 out DDRB,r16
 out PORTB,r1
 clr active_bank
 ldi r16,high(TIMER1_INTERVAL)
 sts bank0+P1,r16
 ldi r16,high(TIMER2_INTERVAL)
 sts bank0+P2,r16
 ldi r16,6
 sts bank0+L1,r16
 sts bank0+L2,r16
 ldi r18,high(TIMER1_INTERVAL)
 ldi r19,high(TIMER2_INTERVAL)
 rcall compute_gcd
 cpi r18,18
 brsh defaults_valid
 sbi PORTB,PB0
invalid_defaults:
 rjmp invalid_defaults
defaults_valid:
 sts bank0+GCD,r18
 ldi ZL,low(TIMER1_STR*2)
 ldi ZH,high(TIMER1_STR*2)
 ldi XL,low(bank0+STR1)
 ldi XH,high(bank0+STR1)
 ldi r20,6
 rcall flash_bytes
 ldi ZL,low(TIMER2_STR*2)
 ldi ZH,high(TIMER2_STR*2)
 ldi XL,low(bank0+STR2)
 ldi XH,high(bank0+STR2)
 ldi r20,6
 rcall flash_bytes

 ldi r16,(1<<DDB0)|(1<<DDB1)
 out DDRB,r16
 out PORTB,r1
 ldi r16,(1<<U2X)
 out UCSRA,r16
 ldi r16,(1<<URSEL)|(1<<UCSZ1)|(1<<UCSZ0)
 out UCSRC,r16
 ldi r16,(1<<RXEN)|(1<<TXEN)
 out UCSRB,r16             ; no RX or UDRE ISR can delay the timing ISR
 out UBRRH,r1
 ldi r16,1
 out UBRRL,r16             ; write last: format/baud also correct in simavr

 out TCCR1B,r1
 out TCNT1H,r1
 out TCNT1L,r1
 ldi r16,(1<<COM1A0)
 out TCCR1A,r16            ; OC1A exposes every scheduler compare for measurement
 ldi r16,2
 mov event_time,r16
 rcall initialize_deadlines
 rcall select_next
 rcall arm_compare
 ldi r16,(1<<OCF1A)
 out TIFR,r16
 ldi r16,(1<<OCIE1A)
 out TIMSK,r16
 ldi r16,(1<<CS10)
 out TCCR1B,r16
 sei
main:
 rcall receive_one
 lds r16,cmd_ready
 tst r16
 breq main
 sts cmd_ready,r1
 rcall execute
 sts cmd_len,r1
 sts cmd_bad,r1
 rjmp main

; Exclusive Timer1 ISR. Capture the low counter and enter the NOP line at
; that index. The table contains 114 one-cycle NOP words.
; More elapsed cycles mean fewer NOPs. The first OUT is therefore
; independent of interrupt-entry/main-instruction latency, rather than merely
; testing the timing of a hardware compare pin.
irq_slot:
 in r0,SREG
 mov r15,r16
 in r16,TCNT1L
 mov r12,ZL
 mov r13,ZH
 cpi r16,115
 brlo captured_on_time
 rjmp late_slot
captured_on_time:
 ldi ZL,low(delay_line)
 ldi ZH,high(delay_line)
 add ZL,r16
 adc ZH,r1
 ijmp
delay_line:
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
 .dw 0,0
slot_output:
 sbrs send_flag,0
 rjmp slot_body
 out UDR,next_byte
slot_body:
 push r17
 push r18
 push r19
 dec remaining
 breq finish_line
 inc position
 inc event_time
 rcall cache_byte
 rjmp slot_arm
finish_line:
 ldi ZH,high(bank0)
 mov ZL,active_bank
 mov r16,kind
 cpi r16,1
 brne finish_b
 ldd r16,Z+P1
 add due_a,r16
 rjmp choose_event
finish_b:
 cpi r16,2
 brne finish_control
 ldd r16,Z+P2
 add due_b,r16
 rjmp choose_event
finish_control:
 ; A control window selected while no reply was ready must not consume a
 ; command that arrived after that selection.
 sbrs send_flag,0
 rjmp advance_control
 lds r16,pending
 mov r14,r16
 cpi r16,2
 brne clear_pending
 mov r16,active_bank
 ldi r17,64
 eor r16,r17
 mov active_bank,r16
 ; Rephase at a new common epoch without stopping/resetting the counter.
 ldi r16,2
 add event_time,r16
 rcall initialize_deadlines
clear_pending:
 sts pending,r1
 ; initialize_deadlines already set due_c for a newly published bank.
 mov r16,r14
 cpi r16,2
 breq choose_event
advance_control:
 ldi ZH,high(bank0)
 mov ZL,active_bank
 ldd r16,Z+GCD
 add due_c,r16
choose_event:
 rcall select_next
slot_arm:
 rcall arm_compare
 pop r19
 pop r18
 pop r17
 mov ZL,r12
 mov ZH,r13
 mov r16,r15
 out SREG,r0
 reti
late_slot:
 ; This is a fail-safe for a violated service-time bound, not a valid setting.
 ; The hardware counter keeps running even in this fault state.
 sbi PORTB,PB0
 ldi r16,1
 sts timing_fault,r16
 out TIMSK,r1
 mov ZL,r12
 mov ZH,r13
 mov r16,r15
 out SREG,r0
 reti

; r7 = epoch (256-cycle units). This routine runs only at reset or on commit.
initialize_deadlines:
 ldi ZH,high(bank0)
 mov ZL,active_bank
 ldd r16,Z+P1
 mov due_a,event_time
 add due_a,r16
 ldd r16,Z+P2
 mov due_b,event_time
 add due_b,r16
 ldd r16,Z+L1
 add due_b,r16
 mov due_c,event_time
 add due_c,r16
 ldd r16,Z+L2
 add due_c,r16
 ret

; Select the next of three first-character deadlines by unsigned distance
; from the current event, including 16-bit hardware counter wraparound.
select_next:
 mov r16,due_a
 sub r16,event_time
 ldi r19,1
 mov r17,due_b
 sub r17,event_time
 cp r17,r16
 brsh compare_control
 mov r16,r17
 ldi r19,2
compare_control:
 mov r17,due_c
 sub r17,event_time
 cp r17,r16
 brsh event_selected
 mov r16,r17
 ldi r19,3
event_selected:
 add event_time,r16
 mov kind,r19
 clr position
 ldi r16,1
 mov send_flag,r16
 ldi ZH,high(bank0)
 mov ZL,active_bank
 cpi r19,1
 brne select_b
 ldd remaining,Z+L1
 rjmp cache_byte
select_b:
 cpi r19,2
 brne select_control
 ldd remaining,Z+L2
 rjmp cache_byte
select_control:
 ldi r16,REPLY_SLOTS
 mov remaining,r16
 lds r16,pending
 tst r16
 brne cache_byte
 clr send_flag
 ldi r16,1
 mov remaining,r16
 ret
cache_byte:
 mov r16,kind
 ldi ZH,high(bank0)
 cpi r16,3
 brne cache_timer
 ldi ZL,low(reply)
 rjmp cache_at
cache_timer:
 mov ZL,active_bank
 cpi r16,1
 brne cache_b
 subi ZL,-STR1
 rjmp cache_at
cache_b:
 subi ZL,-STR2
cache_at:
 add ZL,position
 ld next_byte,Z
 ret
arm_compare:
 out OCR1AH,event_time
 ldi r16,0x40              ; early wake; delay line sends at low counter 0x80
 out OCR1AL,r16
 ret

; Main-loop receiver. One outstanding command, printable ASCII, LF/CRLF.
; Heavy validation runs only after the complete command has arrived.
receive_one:
 lds r16,pending
 tst r16
 brne receive_done
 sbis UCSRA,RXC
 ret
 in r18,UCSRA
 in r16,UDR
 andi r18,(1<<FE)|(1<<DOR)|(1<<PE)
 breq received
 ldi r18,1
 sts cmd_bad,r18
received:
 cpi r16,10
 breq line_end
 cpi r16,13
 breq receive_done
 cpi r16,32
 brlo bad_input
 cpi r16,127
 brsh bad_input
 lds r17,cmd_len
 cpi r17,31
 brsh bad_input
 ldi ZL,low(command)
 ldi ZH,high(command)
 add ZL,r17
 adc ZH,r1
 st Z,r16
 inc r17
 sts cmd_len,r17
 ret
bad_input:
 ldi r18,1
 sts cmd_bad,r18
 ret
line_end:
 ldi r18,1
 sts cmd_ready,r18
receive_done:
 ret

; Main owns the inactive bank until publishing pending=2. The ISR changes the
; active pointer atomically only in a control window after the whole ACK.
execute:
 lds r16,cmd_bad
 tst r16
 breq copy_candidate
 rjmp fail
copy_candidate:
 mov ZL,active_bank
 ldi ZH,high(bank0)
 mov r23,active_bank
 ldi r16,64
 eor r23,r16
 mov XL,r23
 ldi XH,high(bank0)
 ldi r20,64
copy_bank:
 ld r16,Z+
 st X+,r16
 dec r20
 brne copy_bank
 lds r21,cmd_len
 cpi r21,1
 brne multi_command
 lds r16,command
 cpi r16,'R'
 brne check_health
 rjmp publish
check_health:
 cpi r16,'?'
 breq health_reply
 rjmp fail
health_reply:
 ldi r22,1
 rjmp ok_reply
multi_command:
 lds r20,command
 cpi r20,'P'
 breq pair_command
 cpi r21,3
 brlo fail_jump
 lds r22,command+1
 cpi r22,'1'
 breq channel_ok
 cpi r22,'2'
 brne fail_jump
channel_ok:
 lds r16,command+2
 cpi r16,' '
 brne fail_jump
 cpi r20,'T'
 breq period_command
 cpi r20,'S'
 breq string_command_jump
fail_jump:
 rjmp fail
string_command_jump:
 rjmp string_command
pair_command:
 cpi r21,11
 brne fail_jump
 lds r16,command+1
 cpi r16,' '
 brne fail_jump
 lds r16,command+6
 cpi r16,' '
 brne fail_jump
 ldi ZL,low(command+2)
 ldi ZH,high(command+2)
 rcall parse_period
 brcs fail_jump
 mov XL,r23
 ldi XH,high(bank0)
 st X+,r25
 ldi ZL,low(command+7)
 ldi ZH,high(command+7)
 rcall parse_period
 brcs fail_jump
 st X,r25
 rjmp validate
period_command:
 cpi r21,7
 brne fail_jump
 ldi ZL,low(command+3)
 ldi ZH,high(command+3)
 rcall parse_period
 brcs fail_jump
 mov ZL,r23
 ldi ZH,high(bank0)
 cpi r22,'1'
 breq store_period
 inc ZL
store_period:
 st Z,r25
 rjmp validate
string_command:
 mov r20,r21
 subi r20,3
 cpi r20,17
 brsh fail_jump
 tst r20
 breq prefix_ok
 lds r16,command+3
 cpi r16,'!'
 breq fail_jump
prefix_ok:
 mov ZL,r23
 ldi ZH,high(bank0)
 mov r16,r20
 subi r16,-2
 cpi r22,'1'
 brne candidate_string2
 std Z+L1,r16
 subi ZL,-STR1
 rjmp write_string
candidate_string2:
 std Z+L2,r16
 subi ZL,-STR2
write_string:
 ldi XL,low(command+3)
 ldi XH,high(command+3)
 tst r20
 breq write_crlf
copy_string:
 ld r16,X+
 st Z+,r16
 dec r20
 brne copy_string
write_crlf:
 ldi r16,13
 st Z+,r16
 ldi r16,10
 st Z,r16
validate:
 mov ZL,r23
 ldi ZH,high(bank0)
 ldd r18,Z+P1
 ldd r19,Z+P2
 ; Exact non-overlap test for fixed-phase periodic slot streams:
 ; g=gcd(P1,P2); phase_B=L1; control phase=L1+L2; g>=L1+L2+6.
 rcall compute_gcd
gcd_ready:
 ldd r20,Z+L1
 ldd r16,Z+L2
 add r20,r16
 subi r20,-REPLY_SLOTS
 cp r18,r20
 brlo fail
 std Z+GCD,r18
publish:
 ldi r22,2
ok_reply:
 ldi ZL,low(ok*2)
 ldi ZH,high(ok*2)
 rjmp prepare_reply
fail:
 ldi r22,1
 ldi ZL,low(error*2)
 ldi ZH,high(error*2)
prepare_reply:
 ldi XL,low(reply)
 ldi XH,high(reply)
 ldi r20,REPLY_SLOTS
 rcall flash_bytes
 sts pending,r22           ; atomic publication; no CLI and no timer stop
 ret

compute_gcd:
 cp r18,r19
 breq gcd_done
 brlo reduce_b
 sub r18,r19
 rjmp compute_gcd
reduce_b:
 sub r19,r18
 rjmp compute_gcd
gcd_done:
 ret

; Four hex digits -> r25:r24. Only HH00, 01<=HH<=7F is representable.
parse_period:
 clr r24
 clr r25
 ldi r21,4
hex_loop:
 ld r16,Z+
 rcall hex_digit
 brcs period_invalid
 lsl r24
 rol r25
 lsl r24
 rol r25
 lsl r24
 rol r25
 lsl r24
 rol r25
 or r24,r16
 dec r21
 brne hex_loop
 tst r24
 brne period_invalid
 tst r25
 breq period_invalid
 cpi r25,MAX_PERIOD_SLOTS+1
 brsh period_invalid
 clc
 ret
period_invalid:
 sec
 ret
hex_digit:
 cpi r16,'0'
 brlo digit_invalid
 cpi r16,'9'+1
 brlo digit_decimal
 andi r16,0xDF
 cpi r16,'A'
 brlo digit_invalid
 cpi r16,'F'+1
 brsh digit_invalid
 subi r16,'A'-10
 clc
 ret
digit_decimal:
 subi r16,'0'
 clc
 ret
digit_invalid:
 sec
 ret
flash_bytes:
 lpm r16,Z+
 st X+,r16
 dec r20
 brne flash_bytes
 ret
TIMER1_STR: .db "ping",13,10
TIMER2_STR: .db "pong",13,10
ok: .db "!OK ",13,10
error: .db "!ERR",13,10
