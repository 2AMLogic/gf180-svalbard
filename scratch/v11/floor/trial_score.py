"""Score transient screening runs. No silicon or release pass is inferred."""
from pathlib import Path
import gzip, hashlib, json, sys, tempfile
import numpy as np
from ring_trial import here, sha
from restart import build
from gaps import summarize
from clock_check import analyze, clocks
if not __debug__:raise RuntimeError('requires assertions')

def pauses(edges,end):
    intervals=np.diff(edges)
    # Classify only complete periods with both neighbours. Endpoint
    # silence and runs of slow cycles retain independent measurements.
    isolated=np.flatnonzero(intervals[1:-1]>2*np.maximum(intervals[:-2],intervals[2:]))+1
    return dict(over5ns=int(sum(intervals>5)),
                abrupt_after_ns=edges[isolated].tolist(),
                abrupt_periods_ns=intervals[isolated].tolist(),
                tail_ns=float(end-edges[-1]) if len(edges) else None)

def score(a,m):
    assert np.isfinite(a).all()
    t=a[:,0]*1e9-m['enable_ns']
    assert t[0]<(-60 if m['variant']=='restart' else -100) and abs(t[-1]-m['stop_ns'])<.0001 and np.all(np.diff(t)>0)
    x=dict(zip(m['columns'],a[:,1:].T,strict=True))
    # Include an interpolated end point when there is no breakpoint at 320 ns.
    def cut(v):return np.r_[v[t<320],np.interp(320,t,v)]
    report=analyze(cut(t),{k:cut(v) for k,v in x.items()})
    r=dict(initial=report,full=summarize(t,x),rows=len(t))
    dt=np.diff(t)[t[1:]>=20]*1000
    r.update(max_step_ps=float(max(dt)),steps_above_4p1ps=int(sum(dt>4.1)))
    active=t>=20
    for name in ('registered_hold','reset','bias_cap','floor_supply_A','floor_mid','floor_reset','floor_gate',*[f'o{i}' for i in range(8)]):
        if name in x:
            v=x[name]
            r[name]=dict(before=float(np.interp(-1,t,v)),minimum=float(min(v[active])),
                         maximum=float(max(v[active])),end=float(v[-1]))
    for name,target in clocks.items():
        rail='rx' if name in ('pll_cdr.PH0','prescale_hf.CK_IN','pll_cdr.FBCK') else 'vdd'
        z=x[name]-.5*x[rail]
        j=np.flatnonzero((z[:-1]<=0)&(z[1:]>0))
        edges=t[j]-z[j]*np.diff(t)[j]/np.diff(z)[j]
        edges=edges[edges>=0]
        late=edges[edges>=m['stop_ns']-100]
        intervals=np.diff(np.r_[edges,t[-1]])
        r[name]=dict(target_MHz=target,rises_ns=edges.tolist(),
                     MHz_last100=float(1000/np.mean(np.diff(late))) if len(late)>1 else None,
                     max_gap_including_tail_ns=float(max(intervals)) if len(edges) else None,
                     observed_after_first_ns=float(t[-1]-edges[0]) if len(edges) else 0.)
        if target==640:r[name].update(pauses(edges,t[-1]))
    for name in ('clockmux.HF','pll_cdr.FBCK'):
        edges=np.array(r[name]['rises_ns'])
        r[name]['ph0_counts_last100']=np.diff(np.searchsorted(r['pll_cdr.PH0']['rises_ns'],edges[edges>=m['stop_ns']-100])).tolist()
    for wtag,lo,hi in [('window_540_640',540,640),('window_860_960',860,960)]:
        if m['stop_ns']>hi:
            w={}
            ph0_e=np.array(r['pll_cdr.PH0']['rises_ns'])
            for name in clocks:
                e=np.array(r[name]['rises_ns'])
                ew=e[(e>=lo)&(e<=hi)]
                entry={f'MHz_{lo}_{hi}':float(1000/np.mean(np.diff(ew))) if len(ew)>1 else None}
                if name in ('clockmux.HF','pll_cdr.FBCK'):
                    entry[f'ph0_counts_{lo}_{hi}']=np.diff(np.searchsorted(ph0_e,ew)).tolist()
                w[name]=entry
            r[wtag]=w
    return r

def dedup_ascii_ties(a):
    assert np.isfinite(a).all() and np.all(np.diff(a[:,0])>=0)
    ties=np.flatnonzero(np.diff(a[:,0])==0)
    if not ties.size:return a,0
    # ngspice wrdata prints %.13e timestamps (~0.1 fs LSB at t=2.25 ms);
    # sub-0.05 fs PWL breakpoint microsteps round to identical ASCII timestamps.
    assert float(np.max(np.abs(a[ties+1,1:]-a[ties,1:])))<1e-5
    return a[np.r_[np.diff(a[:,0])>0,True]],int(ties.size)

def measure(a,m):
    a,ties_dropped=dedup_ascii_ties(a)
    if m['variant']!='restart':
        r=score(a,m)
        if ties_dropped:r['ascii_time_ties_dropped']=ties_dropped
        return r
    t=a[:,0]*1e9-m['enable_ns']
    assert m['accelerated'] and m['off_after_ns']==500 and m['restart_after_ns']==600
    assert np.isfinite(a).all() and np.all(np.diff(t)>0)
    control=a[:,1+m['columns'].index('ens')]
    vmin=3.45 if m['corner']=='ss' else 3.25
    assert np.max(control[(t>501)&(t<599)])<.05 and np.min(control[(t>1)&(t<499)])>vmin
    assert np.min(control[t>601])>vmin
    result={}
    for k,start,end in [('first',0,500),('second',600,m['stop_ns'])]:
        local=dict(m,enable_ns=m['enable_ns']+start,stop_ns=end-start)
        part=a[(t>start-70)&(t<end-.00001)]
        boundary=np.array([np.interp(end,t,v) for v in a.T])
        result[k]=score(np.vstack((part,boundary)),local)
    result['off_ranges']={}
    for k in ('pll_cdr.EN','pll_cdr.HOLD','pll_cdr.PH0','registered_hold','reset','floor_gate','pll_cdr.ATB_VCTRL'):
        v=a[(t>=560)&(t<=599),1+m['columns'].index(k)]
        result['off_ranges'][k]=[float(min(v)),float(max(v))]
    result['max_step_off_ps']=float(max(np.diff(t[(t>=499)&(t<=621)]))*1000)
    if ties_dropped:result['ascii_time_ties_dropped']=ties_dropped
    assert abs(t[-1]-m['stop_ns'])<.0001
    return result

def check(d,archive=False):
    m=json.loads((d/'inputs.json').read_text())
    with tempfile.TemporaryDirectory() as td:
        fresh=Path(td)/'sim'
        build(fresh,m['corner'],m['variant'],m['stop_ns'])
        for p in fresh.iterdir():
            if archive or p.name in ('inputs.json','tb.cir'):assert sha(p)==sha(d/p.name),p
        if archive:
            log=(d/'tb.cir.log').read_text()
            assert (d/'sim.exit').read_text().strip()=='0' and 'ngspice-46 done' in log
            assert all(k not in log.lower() for k in ('aborted','error:', 'no such vector','timestep too small'))
        digest=hashlib.sha256()
        def rows():
            files=[d/'tran.txt'] if archive else sorted(d.glob('trace-*.gz'))
            for f in files:
                with (open if archive else gzip.open)(f,'rb') as h:
                    for row in h:
                        digest.update(row)
                        yield row
        r=measure(np.loadtxt(rows()),m)
        r['trace_sha256']=digest.hexdigest()
        if archive:
            target=here/'records'/('rf-{variant}-{corner}-{stop_ns}'.format(**m))
            target.mkdir(parents=True,exist_ok=True)
            for name in ('inputs.json','tb.cir'):(target/name).write_bytes((d/name).read_bytes())
            (target/'result.json').write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
        else:assert r==json.loads((d/'result.json').read_text())
        if m['variant']=='restart':
            print(d.name,r['off_ranges'],r['first']['full'],r['second']['full'])
            return
        print(d.name,r['steps_above_4p1ps'],r['initial']['screen_failures'])
        for k in clocks:print(k,{n:v for n,v in r[k].items() if n!='rises_ns'})
if __name__=='__main__':check(Path(sys.argv[-1]),sys.argv[1]=='--archive')
