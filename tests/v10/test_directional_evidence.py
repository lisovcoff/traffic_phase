"""Regression cases for separate and shared through indications."""
from itertools import permutations
import pytest
from app.core.v10.automatic_physical import infer_physical_signal_plan

def case(legs='NSEW', order=(0, 1, 2), cycles=3, weak=False, shared=False):
    a,b,c,d=legs
    rates={a+b:[.36,.01,.01], b+a:[.04,.39,.01], c+d:[.01,.01,.28],
           d+c:[.01,.01,.33], a+c:[.09,.01,.01], d+a:[.19,.01,.01],
           a+d:[.14,.02,.01]}
    if weak: rates[a+b][0]=.07
    if shared: rates[a+b][1]=.23
    names=['A','B','C']
    ix=[order.index(i) for i in range(3)]
    rows=[dict(stream='->'.join(k),event_probability_by_phase={
        names[i]:v[j] for i,j in enumerate(order)}) for k,v in rates.items()]
    seg=[[120*i+x,120*i+y,ix[j]] for i in range(cycles)
         for j,(x,y) in enumerate([(0,33),(33,65),(65,120)])]
    s=dict(phase_names=names,phase_count=3,period_s=120,
        baseline_duration_targets_s={names[ix[j]]:v for j,v in enumerate([33,32,55])},
        raw_hsmm_segments=seg,baseline_segments=seg[:3],stream_activity_by_phase=rows)
    p=infer_physical_signal_plan({'schedule':s})
    return p,{row['source_phase']:row['green_movements'] for row in p['phases']},names[ix[1]]

@pytest.mark.parametrize('legs',['NSEW','SNEW','EWNS','WENS'])
@pytest.mark.parametrize('order',list(permutations(range(3))))
def test_keep_separate_despite_turns(legs,order):
    p,signals,phase=case(legs,order)
    a,b=legs[:2]
    assert p['inference']['separate_through_evidence']
    assert f'{a}->{b}' not in signals[phase]
    assert f'{b}->{a}' in signals[phase]

def test_no_suppression_with_shared_support():
    p,signals,phase=case(shared=True)
    assert {'N->S','S->N'}<=set(signals[phase])
    assert not p['inference']['separate_through_evidence']

def test_short_record_does_not_override_existing_prior():
    p,signals,phase=case(cycles=1)
    assert {'N->S','S->N'}<=set(signals[phase])
    assert not p['inference']['separate_through_evidence']

def test_sparse_stream_cannot_establish_split():
    p,_,_=case(weak=True)
    assert not p['inference']['separate_through_evidence']
