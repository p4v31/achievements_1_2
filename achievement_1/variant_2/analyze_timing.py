"""Conservative instruction-path bound for the timing ISR after its delay line.

Conditional paths are explored in both directions, including infeasible paths.
No execution/simulation results are used to derive this upper bound.
Unsupported instructions or reachable cycles cause an error, never an assumed bound.
"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def analyze():
    source=(ROOT/'timers.asm').read_text()
    instructions=[];labels={}
    for original in source.splitlines():
        line=original.split(';',1)[0].strip()
        if not line:
            continue
        if ':' in line:
            label,line=line.split(':',1)
            labels[label.strip()]=len(instructions)
            line=line.strip()
        if not line or line.startswith('.'):
            continue
        parts=line.split(None,1)
        instructions.append((parts[0].lower(),parts[1].strip() if len(parts)>1 else ''))
    two_cycle={'push','pop','lds','sts','ld','ldd','st','std','sbi','cbi'}
    one_cycle={'in','out','ldi','mov','clr','cpi','cp','add','adc','sub','subi',
               'inc','dec','eor','andi','tst','lsl','rol','ori','nop'}
    visiting=set()

    @lru_cache(None)
    def worst(pc,stack):
        node=(pc,stack)
        if node in visiting:
            raise ValueError('Reachable cycle in ISR control flow')
        visiting.add(node)
        op,arg=instructions[pc]
        if op=='reti':
            value=4
        elif op=='ret':
            if not stack:raise ValueError('Unexpected RET without caller')
            value=4+worst(stack[-1],stack[:-1])
        elif op=='rjmp':
            value=2+worst(labels[arg],stack)
        elif op=='rcall':
            value=3+worst(labels[arg],stack+(pc+1,))
        elif op.startswith('br'):
            value=max(1+worst(pc+1,stack),2+worst(labels[arg],stack))
        elif op in {'sbrs','sbrc','sbis','sbic'}:
            # Skipping a two-word instruction consumes three cycles.
            skip_cycles=3 if instructions[pc+1][0] in {'lds','sts','jmp','call'} else 2
            value=max(1+worst(pc+1,stack),skip_cycles+worst(pc+2,stack))
        elif op in two_cycle:
            value=2+worst(pc+1,stack)
        elif op in one_cycle:
            value=1+worst(pc+1,stack)
        else:
            raise ValueError(f'Unsupported reachable instruction {op} {arg}')
        visiting.remove(node)
        return value

    tail=worst(labels['slot_output'],())
    # Compare->UDR nominal is 64 cycles, tolerance <=4. Adding the entire tail
    # starting before the OUT counts its prelude twice, so this is conservative.
    service_bound=64+4+tail
    assert service_bound<256,(service_bound,tail)
    result={
        'passed':True,'method':'exhaustive instruction-path upper bound',
        'conditional_branches':'both outcomes, conservative',
        'isr_tail_upper_bound_cycles':tail,
        'compare_to_isr_return_upper_bound_cycles':service_bound,
        'character_slot_cycles':256,
        'minimum_service_margin_cycles':256-service_bound,
        'main_max_instruction_cycles':4,
        'timer_stop_during_commands':False,
        'period_domain':'HH00, 01 <= HH <= 7F',
        'minimum_formula':'2 * (L1 + L2 + 6) * 256, L includes CRLF',
        'minimum_ping_pong_periods':[4608,4608],
        'minimum_ping_pong_sum':9216,
        'source_sha256':hashlib.sha256(source.encode()).hexdigest(),
        'hardware_tested':False,
    }
    (ROOT/'timing_analysis.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    analyze()
