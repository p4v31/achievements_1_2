"""Run functional and cycle-timing tests on the actual assembled firmware."""
import argparse
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser()
parser.add_argument('--sim',required=True)
parser.add_argument('--hex',required=True)
parser.add_argument('--output',required=True)
args=parser.parse_args()
out=Path(args.output);out.mkdir(parents=True,exist_ok=True)
cases=[]
state=(16384,24576,4,4)
def add(command,ok=True,updated=None):
    global state
    if updated is not None:state=updated
    cases.append((command,'!OK' if ok else '!ERR',state))
add('?')
add('T1 2000',updated=(8192,24576,4,4))
add('T2 4000',updated=(8192,16384,4,4))
add('T1 2100',False)           # gcd too small despite ample average bandwidth
add('T1 2001',False)           # not representable on the timing grid
add('T1 0000',False)
add('T2 8000',False)
add('S1 hello',updated=(8192,16384,5,4))
add('S1 1234567890123456',updated=(8192,16384,16,4))
add('S2 1234567890123456',False)
add('P 3000 6000',updated=(12288,24576,16,4))
add('S2 abcdefghijklmnop',updated=(12288,24576,16,16))
add('T1 2F00',False)
add('S1 ',updated=(12288,24576,0,16))
add('S2 ',updated=(12288,24576,0,0))
add('P 0A00 0A00',updated=(2560,2560,0,0))
add('S1 ping',False)
add('P 1200 1200',updated=(4608,4608,0,0))
add('S1 ping',updated=(4608,4608,4,0))
add('S2 pong',updated=(4608,4608,4,4))
add('R')
add('?')
add('P 1100 1100',False)
add('P 1200 1300',False)
add('P 7F00 7F00',updated=(32512,32512,4,4))
add('S1 1234567890123456',updated=(32512,32512,16,4))
add('S2 abcdefghijklmnop',updated=(32512,32512,16,16))
add('P 2A00 2A00',updated=(10752,10752,16,16))
add('P 2900 2900',False)
add('T1 7F00',False)
add('X',False)
add('T1 GGGG',False)
add('P 3000,6000',False)
add('S1 !OK',False)
add('S1 '+'a'*40,False)
add('?',True)
add('S1 ping',updated=(10752,10752,4,16))
add('S2 pong',updated=(10752,10752,4,4))
add('P 1200 1200',updated=(4608,4608,4,4))
add('R')
add('?')

spacing=200000;start=80000;events=[]
for i,(command,_,__) in enumerate(cases):
    # 320 cycles/byte leaves room for simavr's RX model. Physical RX stress
    # at maximum wire rate requires a board; this is not claimed as tested.
    events.extend((start+i*spacing+j*320,b) for j,b in enumerate((command+'\n').encode()))
schedule=out/'rx.csv'
schedule.write_text(''.join(f'{at},{byte}\n' for at,byte in events))
trace=out/'trace.csv'
with trace.open('w') as stream:
    subprocess.run([args.sim,args.hex,str(start+len(cases)*spacing),str(schedule)],
                   stdout=stream,check=True)
lines=[];states=[];uart=[];buffer=bytearray();line_start=0
for row in trace.read_text().splitlines():
    parts=row.split(',')
    if parts[0]=='UART':
        t,byte,kind,pos,bank,delay=map(int,parts[1:])
        uart.append((t,byte,kind,pos,bank,delay))
        if not buffer:line_start=t
        buffer.append(byte)
        if byte==10:
            lines.append((line_start,bytes(buffer).decode('ascii')))
            buffer.clear()
    elif parts[0]=='STATE':states.append(tuple(map(int,parts[1:])))
    elif parts[0]=='END':end=tuple(map(int,parts[1:]))

assert end[1]==0,('Counter stopped',end)
assert end[2]==0,('UDR written without UDRE',end)
assert end[3]<256,('ISR overruns a character slot',end)
assert end[5]==0,('Timing fail-safe fired',end)
results=[]
for i,(command,reply,expected) in enumerate(cases):
    lo=start+i*spacing;hi=lo+spacing
    replies=[line.strip() for t,line in lines if lo<=t<hi and line.startswith('!')]
    assert replies==[reply],(i,command,replies,reply)
    observed=[s for s in states if hi-20000<=s[0]<hi][-1]
    assert observed[1:5]==expected,(command,observed,expected)
    assert observed[6:]==(0,0),(command,'pending/fault',observed)
    results.append({'command':command,'reply':reply,'state':expected})
allowed={'ping\r\n','pong\r\n','hello\r\n','1234567890123456\r\n',
         'abcdefghijklmnop\r\n','\r\n','!OK \r\n','!ERR\r\n'}
assert all(line in allowed for _,line in lines),'Corrupt/interleaved message'
assert all(any(line==payload for _,line in lines) for payload in allowed)
assert uart
assert end[6]==len(uart),('UDRE probe coverage',end[6],len(uart))
# Actual UDR writes, not merely compare pins: all writes stay on one 256-cycle grid.
phases={row[0]%256 for row in uart}
assert len(phases)==1,('UDR phase jitter',phases)
delays=[row[5] for row in uart]
assert all(abs(delay-64)<=4 for delay in delays),('Compare->UDR error',min(delays),max(delays))
for before,after in zip(uart,uart[1:]):
    if after[3]>0:
        assert after[0]-before[0]==256,('Character slot drift',before,after)
stable={}
last_window=start+(len(cases)-1)*spacing+50000
for channel in (1,2):
    starts=[t for t,byte,kind,pos,bank,delay in uart if t>last_window and kind==channel and pos==0]
    periods=[b-a for a,b in zip(starts,starts[1:])]
    assert periods and set(periods)=={4608},(channel,periods)
    stable[str(channel)]={'target':4608,'minimum':min(periods),'maximum':max(periods)}

summary={
    'passed':True,'commands_tested':len(cases),'complete_lines':len(lines),
    'uart_writes':len(uart),'udr_grid_jitter_cycles':0,
    'compare_to_udr_cycles':{'minimum':min(delays),'maximum':max(delays),'target':64,'tolerance':4},
    'minimum_ping_pong_period_sum':9216,'stable_minimum_periods':stable,
    'udr_ready_checks':end[6],'timer_stop_observations':end[1],'udre_violations':end[2],
    'max_isr_cycles':end[3],'compare_interrupts':end[4],'timing_fault':end[5],
    'hardware_tested':False,'timing_observation':'UDR writes in simavr, not physical TX pin',
    'rx_byte_spacing_cycles':320,'cases':results,
}
(out/'test_results.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False))
print(json.dumps({k:v for k,v in summary.items() if k!='cases'},indent=2))
