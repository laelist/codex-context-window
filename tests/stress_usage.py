"""Exercise both response orders for 4 starting states and 9 × 9 network outcomes.
Use only local synthetic identities and a temporary database. Run as a standalone script.
a/b = workspace, + = allowance, ! = restricted, ? = scope verified without quota,
X = identity conflict, T = timeout, S = signed out.
"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import costs as c
from itertools import product
from tempfile import TemporaryDirectory
from unittest.mock import patch
from threading import Thread, Event
import collections
def response(k):
    if k=='X':return dict(c.snapshot(None,{}),ambiguous=True)
    if k=='T':return c.snapshot(None,{})
    if k=='S':return dict(c.snapshot(None,{}),signed_out=True)
    letter,tag=k
    blank=tag=="?"
    state=c.snapshot("prolite",{} if blank else {"rateLimits":{"primary":{"usedPercent":100 if tag=="!" else 30,"windowDurationMins":10080,"resetsAt":c.time()+34560}}})
    return dict(state,scope=letter*64,blocked=tag=="!")
with TemporaryDirectory() as tmp,patch.object(c,"cache_file",return_value=Path(tmp)/"test.sqlite3"):
    errors=collections.Counter()
    count=0
    for start in ("a+","a!","b!",None):
        for first,second in product(("a+","a!","a?","b+","b!","b?","X","T","S"),repeat=2):
            for reverse in (True,False):
                count+=1
                c.cache_identity=lambda:str(count)
                prior=c.refresh_snapshot(lambda:response(start),None) if start else None
                begun=Event()
                go=Event()
                results=[]
                def one():
                    begun.set()
                    go.wait(6)
                    return response(first)
                t=Thread(target=lambda:results.append(c.refresh_snapshot(one,prior)))
                t.start()
                assert begun.wait(3)
                def two():
                    if not reverse:
                        go.set();t.join(6)
                    return response(second)
                b=c.refresh_snapshot(two,prior)
                go.set();t.join(6)
                assert not t.is_alive() and results
                if b.get("cache_error") or results[0].get("cache_error"):errors[(start,first,second,reverse,"write failed")]+=1
                final=c.read_cache()
                if final and final["windows"]:
                    last=first if second=="T" else second
                    if last=="T":last=start
                    if not last or last in ("S","X") or final["scope"]!=last[0]*64 or (last.endswith("!") and not final["blocked"]):
                        errors[(start,first,second,reverse,'untrusted')]+=1
                for call,out in [(first,results[0]),(second,b)]:
                    if len(call)==2 and out.get("windows") and out.get("scope")!=call[0]*64:errors[(start,first,second,reverse,'different')]+=1
                if second.endswith("!") and not (final and final["blocked"]):errors[(start,first,second,reverse,'late restriction')]+=1
    print("Cases",count,"violations",sum(errors.values()),list(errors)[:12])
    assert not errors
