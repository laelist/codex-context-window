"""Offline regressions for the context-window widget. Run with python -B tests/test_usage.py."""
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import costs as c

A, B = c.ASTRA, "gpt-6.2-astra"
META = dict(slug=A, context_window=272000, max_context_window=872000,
            effective_context_window_percent=95)
PRICES = {key: {"credits": [200, 10, 1000], "included_factor": factor}
          for key, factor in ((A, 3), (B, 1))}
HOUR = 3600


class UsageTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.now = 1800000000
        self.login = "A"
        for target, replacement in (
            ("codex_home", lambda: Path(root.name)),
            ("cache_identity", lambda: self.login),
            ("time", lambda: self.now),
        ):
            guard = patch.object(c, target, replacement)
            guard.start()
            self.addCleanup(guard.stop)

    def usage(self, left=85, samples=True):
        data = c.snapshot("prolite", {"rateLimits": {"primary": {
            "usedPercent": 100 - left, "windowDurationMins": 10080, "resetsAt": self.now + 360000,
        }}})
        data["profiles"] = c.usage_profiles([(i,A,258400,129200,129100,115510,100)
                                             for i in range(25)]) if samples else {}
        data["blocked"] = left == 0
        return data

    def calibrated(self):
        state=self.usage(65)
        state.update(scope="a"*64,history=dict(model=A,n=25,inp=3000000,cache=2950000,
                     out=22000,price=Decimal(62),span=5))
        return state

    def training(self,levels,age=60,windows=None,per=25,now=None):
        rows=[]
        state=self.usage(100-max(levels),False)
        state["scope"]="a"*64
        reset=state["windows"][0][2]
        for level in levels:
            for _ in range(per):
                k=len(rows)
                w=windows[level%len(windows)] if windows else 258400
                inp=100000+(k%10)*500
                rows.append(((now or self.now)-age+k/100,state["scope"],state["plan"],"codex",k,A,
                             w,inp+500,inp,inp//2,500,{"primary":{"window_minutes":10080,
                             "resets_at":reset,"used_percent":level}}))
        return state,rows

    def test_refresh_uses_real_training_time_and_expires(self):
        data,rows=self.training(range(12),23*HOUR)
        c.use_events(data,None,rows)
        self.assertEqual(data["history_at"],rows[-26][0])
        prior=c.refresh_snapshot(lambda:data,None)
        self.assertEqual(c.read_cache()["history_at"],rows[-26][0])
        self.now+=2*HOUR
        data2=dict(data,at=self.now,history=None)
        c.use_events(data2,prior,rows)
        self.assertIsNone(data2["history"])
        self.assertFalse(c.refresh_snapshot(lambda:data2,prior)["history"])
        self.assertFalse(c.read_cache()["history"])

    def test_repeated_percentages_only_train_the_latest_run(self):
        data,rows=self.training(list(range(8))*2,per=85)
        c.use_events(data,None,rows[::-1])
        expected=dict(data)
        c.use_events(expected,None,rows[len(rows)//2:])
        self.assertEqual(data["history"]["n"],510)
        self.assertEqual(data["history"],expected["history"])
        self.assertEqual(data["history_at"],expected["history_at"])
        self.assertEqual(data["profiles"][A,258400]["n"],len(rows))

    def test_brief_interleaving_and_sustained_one_point_drop(self):
        data,rows=self.training(range(8),age=900)
        reference=dict(data)
        c.use_events(reference,None,rows)
        # A request in another conversation can finish a few seconds later.
        late=list(rows)
        late[148:152]=rows[150:152]+rows[148:150]
        late=[(rows[i][0],*e[1:]) for i,e in enumerate(late)]
        c.use_events(data,None,late)
        self.assertEqual(data["history"]["n"],reference["history"]["n"])
        self.assertEqual(data["history"]["price"],reference["history"]["price"])
        # A sustained rollback really does start a new segment.
        for levels in (list(range(8))+[6,7], list(range(7))+[7]+[6]*6+[7]):
            d,r=self.training(levels,per=5)
            c.use_events(d,None,r)
            self.assertIsNone(d["history"])
        d,r=self.training(range(8),age=900)
        r[175:177]=[r[176],r[175]]
        r[176]=(r[175][0]+125,*r[176][1:4],999,*r[149][5:])
        r[177:]=[(x[0]+150,*x[1:]) for x in r[177:]]
        c.use_events(d,None,r)
        self.assertIsNone(d["history"])

    def test_dense_boundary_late_readings_require_prompt_recovery(self):
        # One delayed reply can arrive well after the first ten requests in a
        # parallel session. It still belongs to the last fully observed band.
        state,events=self.training(range(5),per=100,age=900)
        def scenario(positions,delay=0,attributed=True):
            rows=list(events)
            for i,offset in enumerate(positions):
                idx=400+offset
                row=list(rows[idx])
                if attributed:row[4]=(i%4,idx)
                row[11]={"primary":dict(row[11]["primary"],used_percent=3)}
                rows[idx]=tuple(row)
            if delay:
                boundary=401+positions[-1]
                rows[boundary:]=[(r[0]+delay,*r[1:]) for r in rows[boundary:]]
            return c.history(dict(state),rows)
        result=scenario([9,24,41])
        self.assertIsNotNone(result)
        self.assertEqual((result["n"],result["span"]),(303,3))
        self.assertIsNone(scenario([20,21,22,23,24,25]))
        self.assertIsNone(scenario([12,16,20,24,28]))
        self.assertIsNone(scenario([41],delay=120))
        self.assertIsNone(scenario([99]))
        self.assertIsNone(scenario([41],attributed=False))

    def test_parallel_reads_must_be_first_for_each_conversation(self):
        state,events=self.training(range(7),per=150,age=7200)
        def replay(repeated=False,advanced=False,late=False):
            rows=[]
            offsets=[1,5,6,7,9,21,44]
            for i,e in enumerate(events):
                row=list(e)
                row[0]=self.now-1800+i
                pos=i-900
                source=i%10 if pos<0 else 0
                if advanced and pos==11:source=7
                if pos in offsets:
                    source=offsets.index(pos)+1
                    if repeated and pos==44:source=6
                    row[11]={"primary":dict(e[11]["primary"],used_percent=5)}
                if late and pos>=44:row[0]+=65
                row[4]=(source,i)
                rows.append(tuple(row))
            return c.history(dict(state),rows)
        result=replay()
        self.assertIsNotNone(result)
        self.assertEqual((result["span"],result["n"]),(5,757))
        self.assertIsNone(replay(repeated=True))
        self.assertIsNone(replay(advanced=True))
        self.assertIsNone(replay(late=True))

    def test_prior_week_reset_jitter_does_not_split_the_baseline(self):
        previous,events=self.training(range(9),per=40,age=7200)
        state=dict(previous,windows=[("每周",99,self.now+c.WEEK_SECONDS-60)])
        def result(offset):
            sample=[]
            for i,e in enumerate(events):
                if i%2:
                    w=e[11]["primary"]
                    e=(*e[:11],{"primary":dict(w,resets_at=w["resets_at"]+offset)})
                sample.append(e)
            trial=dict(state)
            c.use_events(trial,None,sample)
            return c.quota_reference(trial)["history"]
        normal=result(0)
        self.assertEqual((normal["span"],normal["n"]),(7,280))
        for delta in (-1,1):
            self.assertEqual(result(delta),normal)
        for delta in (-2,2):
            self.assertEqual(result(delta)["n"],140)

    def test_refresh_keeps_only_the_same_week_with_one_second_jitter(self):
        previous,events=self.training(range(9),per=50,age=7200)
        previous.update(identity=self.login)
        c.use_events(previous,None,events)
        reset=previous["windows"][0][2]
        for delta in (-1,1,2,3600):
            fresh=dict(self.usage(92,False),scope=previous["scope"],windows=[("每周",92,reset+delta)])
            data=c.merge_limits(fresh,previous,self.login)
            self.assertEqual(data["windows"],fresh["windows"])
            self.assertEqual(bool(data["history"]),abs(delta)==1)
        fresh.update(windows=[("每周",99,reset+1)])
        self.assertFalse(c.merge_limits(fresh,previous,self.login)["history"])

    def test_cost_deviation_is_converted_to_request_deviation(self):
        h=self.calibrated()["history"]
        records=[(i,1,A,258400,100000 if i<100 else 60000,0,0) for i in range(200)]
        c.backtest_windows(records,h,PRICES,"prolite")
        # Spending 60% per call buys 1/0.6 times as many calls.
        self.assertEqual(h["checks"][0][-1],6667)

    def test_older_calibration_is_not_replayed_on_upgrade(self):
        import json,sqlite3
        c.refresh_snapshot(self.calibrated,None)
        with sqlite3.connect(c.cache_file()) as db:
            row=json.loads(db.execute("SELECT body FROM summary WHERE id=1").fetchone()[0])
            row.pop("calibration_revision",None)
            db.execute("UPDATE summary SET body=? WHERE id=1",(json.dumps(row),))
        db.close()
        cached=c.read_cache()
        self.assertTrue(cached["windows"] and cached["profiles"])
        self.assertIsNone(cached["history"])

    def test_backfill_after_regression_cannot_bridge_a_gap(self):
        for levels in ([0,1,2,7,8,9,3,4,5,6,9],list(range(10))+[6,7,8,9,4]):
            data,rows=self.training(levels)
            c.use_events(data,None,rows)
            self.assertFalse(data["history"])
            self.assertTrue(data.get("calibration_gap"))

    def test_quota_regression_cannot_reuse_later_calibration(self):
        data,rows=self.training(range(10))
        c.use_events(data,None,rows)
        prior=c.refresh_snapshot(lambda:data,None)
        for left in (98,95):
            incoming=dict(self.usage(left,False),scope=prior["scope"])
            c.use_events(incoming,prior,rows if left==95 else [])
            self.assertFalse(c.merge_limits(incoming,prior,self.login)["history"])

    def test_one_dense_percentage_requires_independent_support_after_one_missing_level(self):
        data,rows=self.training(list(range(30,41))+[42,43,44],per=126)
        c.use_events(data,None,rows)
        h=data["history"]
        self.assertTrue(h)
        self.assertEqual((h["n"],h["span"],h["end_level"]),(126,1,44))
        self.assertEqual(h["inp"],sum(r[8] for r in rows[-252:-126]))
        self.assertEqual(data["history_at"],rows[-127][0])
        self.assertIn("低可信",c.details(data))
        reports={}
        result,legend=c.overview({A:META},PRICES,data,tasks=reports)
        self.assertNotEqual(result[A][1],"—")
        self.assertIn("低可信",legend)
        self.assertEqual(reports[A]["request"]["confidence"],"低")
        c.refresh_snapshot(lambda:data,None)
        self.assertEqual(c.read_cache()["history"]["n"],126)
        for levels,per in (([42,43,44],126),(list(range(30,41))+[42,43,44],35),
                           (list(range(30,41))+[43,44,45],126),(list(range(30,41))+[39,40,41],126),
                           (list(range(30,41))+[42,43],126)):
            candidate,log=self.training(levels,per=per)
            c.use_events(candidate,None,log)
            self.assertFalse(candidate.get("history"),(levels,per))
        # Reject incompatible rates, expired support, missing previous ownership, or an unseen last level.
        for mode in ("price","stale","account","ahead","reset"):
            data,rows=self.training(list(range(30,41))+[42,43,44],per=126)
            if mode=="ahead":data["windows"]=[("每周",55,data["windows"][0][2])]
            for k,row in enumerate(rows):
                if row[11]["primary"]["used_percent"]>40:break
                v=list(row)
                if mode=="account":v[1]="b"*64
                if mode=="price":v[10]*=100
                if mode=="stale":v[0]-=25*HOUR
                if mode=="reset":v[11]["primary"]["resets_at"]+=10
                rows[k]=tuple(v)
            c.use_events(data,None,rows)
            self.assertFalse(data["history"],mode)
            self.assertIn("校准",c.details(data))

    def test_new_reference_changes_ratios_only(self):
        models={k:dict(META,slug=k) for k in (A,B,"gpt-6.2-sol","gpt-6.1-terra")}
        prices=c.load_prices()
        state=self.calibrated()
        self.assertEqual(c.BASE_MODEL,A)
        with patch.object(c,"BASE_MODEL",B):
            old=c.overview(models,prices,state)[0]
        new=c.overview(models,prices,state)[0]
        self.assertEqual([r[0] for r in new.values()],["1.00×","0.33×","1.33×","2.67×"])
        for key in new:self.assertEqual(old[key][1:],new[key][1:])
        self.assertEqual(c.compare_models(models,A,prices,False,["50","20","1","1","","0","0"],state,["",""])[0][B][0],"0.33×")
        self.assertEqual(c.overview({B:models[B]},prices,state)[0][B][0],"0.33×")

    def test_gap_rejects_old_run_and_stale_cache(self):
        data,rows=self.training(list(range(9))+[15,16,17])
        old=dict(data,windows=[("每周",92,data["windows"][0][2])])
        c.use_events(old,None,rows[:225])
        prior=c.refresh_snapshot(lambda:old,None)
        self.assertTrue(prior["history"])
        c.use_events(data,prior,rows)
        fresh=c.refresh_snapshot(lambda:data,prior)
        self.assertFalse(fresh["history"])
        self.assertIn("校准",c.details(fresh))
        self.assertEqual(c.overview({A:META},PRICES,fresh)[0][A][1],"—")
        self.assertNotEqual(c.budget(META,PRICES,False,["50","0","2","1","","0","0"],fresh,["1",""])[0][0][3],"—")

    def test_short_run_never_joins_older_bands(self):
        data,rows=self.training(list(range(9))+[15,16,17,18])
        c.use_events(data,None,rows)
        self.assertEqual((data["history"]["span"],data["history"]["n"]),(2,50))
        self.assertEqual(data["history_at"],rows[-26][0])
        self.assertIn("短样本",c.details(data))

    def test_recent_weighting_preserves_actual_sample_totals(self):
        rows=[(i,A,258400,10000 if i<100 else 100000,9500 if i<100 else 99500,1000,500)
              for i in range(200)]
        p=c.usage_profiles(rows)[A,258400]
        self.assertEqual((p["n"],p["inp"],p["out"]),(200,10900000,100000))
        self.assertGreater(float(p["occupancy"]),100*55000/258400)
        self.assertGreater(float(c.mean_task({"sample":p})[0]),54.5)
        self.assertEqual(p,c.cached_sample(p))

    def test_no_cross_window_or_cross_model_correction(self):
        data,rows=self.training(range(12),per=80)
        c.use_events(data,None,rows)
        result=c.refresh_snapshot(lambda:data,None)
        for state in (result,c.read_cache()):
            stats=c.forecast_stats(state,META,272000)
            self.assertGreaterEqual(stats["checks"],4)
            self.assertEqual(c.forecast_stats(state,META,800000)["checks"],0)
            self.assertEqual(c.forecast_stats(state,dict(META,slug=B),272000)["checks"],0)
            c.select_profile(state,META,800000)
            self.assertIn("跨档",state["sample_label"])
            f=c.typical_task(state)+["1","","0","0"]
            r,note=c.budget(META,PRICES,False,f,state,["",""],window=800000)
            self.assertIn("跨档",note)
            self.assertIn("参考范围",note)
            self.assertEqual(r[2][3],c.overview({A:META},PRICES,state,800000)[0][A][1]+" 次")
            self.assertNotIn("参考范围",c.budget(META,PRICES,False,f,state,["1",""],window=800000)[1])

    def test_later_bands_cannot_train_earlier_window_validation(self):
        h=self.calibrated()["history"]
        records=[(level*20+i,level,A,258400 if level<4 else 475000,
                  100000 if level<4 else 300000,0,500)
                 for level in range(7) for i in range(20)]
        c.backtest_windows(records,h,PRICES,"prolite")
        self.assertEqual(h["checks"][0][3],10000)

    def test_last_batches_must_confirm_the_training_direction(self):
        h=self.calibrated()["history"]
        batches=[50000,65000,80000,95000,110000,125000,65000,50000]
        records=[(i,1,A,258400,batches[i//100],0,500) for i in range(800)]
        c.backtest_windows(records,h,PRICES,"prolite")
        self.assertEqual(h["checks"][0][2:4],[7,10000])

    def test_per_window_backtesting_applies_only_to_auto_estimates(self):
        data,rows=self.training(range(12),per=85)
        rows=[(*e[:7],e[7]+i*100,e[8]+i*100,e[9]+i*50,*e[10:]) for i,e in enumerate(rows)]
        c.use_events(data,None,rows)
        result=c.refresh_snapshot(lambda:data,None)
        self.assertEqual(result["history"],c.read_cache()["history"])
        stats=c.forecast_stats(result,META,272000)
        self.assertGreater(stats["checks"],3)
        self.assertGreater(stats["factor"],10000)
        self.assertLessEqual(stats["factor"],11500)
        self.assertEqual(c.forecast_stats(result,META,500000)["factor"],10000)
        c.select_profile(result,META,272000)
        f=c.typical_task(result)+["1","","0","0"]
        manual=c.budget(META,PRICES,False,f,result,["1",""])[0]
        self.assertEqual(manual[0][-1],"89 次")
        auto=c.budget(META,PRICES,False,f,result,["",""])[0]
        self.assertEqual(auto[0][-1],c.overview({A:META},PRICES,result)[0][A][1]+" 次")

    def test_equivalent_edits_keep_source_and_non_neutral_correction(self):
        state,rows=self.training(range(12),per=85)
        rows=[(*e[:7],e[7]+i*100,e[8]+i*100,e[9]+i*50,*e[10:]) for i,e in enumerate(rows)]
        c.use_events(state,None,rows)
        c.select_profile(state,META,272000)
        self.assertGreater(c.forecast_factor(state,META,272000),1)
        f=c.typical_task(state)+["1","","0","0"]
        self.assertEqual(f[2],"0.500")
        trial=c.TrialInputs()
        trial.edit(2,"0.5")
        changed=f[:]
        changed[2]=trial.values(state,META,272000)[2]
        self.assertEqual(c.source_text(state,False,changed),c.source_text(state,False,f))
        self.assertEqual(c.budget(META,PRICES,False,changed,state,["",""]),
                         c.budget(META,PRICES,False,f,state,["",""]))
        self.assertEqual(trial.edits,{2:"0.5"})
        changed[2]="0.501"
        self.assertIn("自定义",c.source_text(state,False,changed))

    def test_trial_for_500k_default_has_one_row_per_size(self):
        state=self.calibrated()
        meta=dict(META,context_window=500000)
        c.select_profile(state,meta,272000)
        fields=c.typical_task(state)+["1","500","0","0"]
        rows,_=c.budget(meta,PRICES,False,fields,state,["",""])
        self.assertEqual([r[0] for r in rows],["默认 500K","272K","800K"])
        expected=c.overview({A:meta},PRICES,state,272000)[0][A][1]
        self.assertEqual(rows[1][-1],expected+" 次")
        fields[4]="640"
        for api in (False,True):
            values,_=c.estimate(meta,PRICES,api,False,fields,window=350000)
            self.assertEqual([v[0] for v in values],["默认 500K","272K","800K","640K","350K"])
        self.assertEqual(c.trial_sizes(meta,640000,640000).count(640000),1)

    def test_no_silent_cap_on_selected_window(self):
        state=self.calibrated()
        models={A:dict(META,max_context_window=272000),B:dict(META,slug=B)}
        for sz in (500000,800000,333000):
            info={}
            table,_=c.overview(models,PRICES,state,sz,sources=info)
            self.assertEqual(table[A][1:],("—","—","超上限"))
            self.assertIn("272K",info[A][1])
            self.assertNotEqual(table[B][1],"—")
            rows,_=c.budget(models[A],PRICES,False,["10","90","1","1","","0","0"],state,["",""],window=sz)
            self.assertIn((str(sz//1000)+"K","超上限","—","—"),rows)
        self.assertNotEqual(c.overview(models,PRICES,state,272000)[0][A][1],"—")

    def test_main_pool_independent_of_other_pools(self):
        main=dict(limitId="codex",primary=dict(usedPercent=35,windowDurationMins=10080))
        review=dict(limitId="review",primary=dict(usedPercent=100),spendControlReached=True)
        pools={"codex":main,"review":review}
        for top in (main,review,{}):
            state=c.snapshot("prolite",dict(rateLimits=top,rateLimitsByLimitId=pools,ordinaryUsageAllowed=True))
            self.assertFalse(state["blocked"])
            self.assertEqual(state["windows"][0][1],65)
            self.assertIn("其他额度",state["extra"])
        self.assertFalse(c.snapshot("plus",{"rateLimits":review,"rateLimitsByLimitId":{"review":review}})["windows"])
        self.assertTrue(c.snapshot("plus",{"ordinaryUsageAllowed":False,"rateLimitsByLimitId":pools})["blocked"])
        for extra in ({"spendControlReached":True},{"rateLimitReachedType":"rate_limit_reached"},
                      {"individualLimit":{"remainingPercent":0}}):
            self.assertTrue(c.snapshot("plus",{"rateLimitsByLimitId":dict(pools,codex=dict(main,**extra))})["blocked"])
        self.assertFalse(c.snapshot("plus",{"rateLimits":dict(main,individualLimit={"remainingPercent":80})})["blocked"])

    def test_partial_profiles_do_not_erase_calibration(self):
        prev=c.refresh_snapshot(self.calibrated,None)
        original=self.now
        for hours in (1,23,24):
            self.now=original+hours*HOUR
            incoming=self.usage(60-hours)
            incoming.update(scope="a"*64,windows=[("每周",60-hours,original+360000)],
                            profiles=c.usage_profiles([(i,A,258400,77520,77420,65000,100) for i in range(20)]))
            prev=c.refresh_snapshot(lambda:incoming,c.previous_limits(prev))
            for state in (prev,c.read_cache()):
                self.assertEqual(state["profiles"][A,258400]["occupancy"],"30.00")
                self.assertEqual(state["windows"][0][1],60-hours)
                self.assertEqual(bool(state["history"]),hours<24)
                if hours<24:
                    self.assertEqual(state["history_at"],original)
                    self.assertIn("沿用",c.details(state))
                    self.assertNotEqual(c.overview({A:META},PRICES,state)[0][A][1],"—")

    def test_calibration_is_bound_to_window_account_and_plan(self):
        prior=c.refresh_snapshot(self.calibrated,None)
        self.now+=60
        for change in (dict(plan="plus"),dict(scope="b"*64),dict(blocked=True),
                       dict(windows=[("每周",50,self.now+4000)]),
                       dict(windows=[("每日",50,prior["windows"][0][2])])):
            fresh=dict(self.usage(),scope="a"*64,windows=prior["windows"])
            fresh.update(change)
            self.assertFalse(c.merge_limits(fresh,prior,self.login)["history"])
        self.assertEqual(c.merge_limits(self.calibrated(),prior,self.login)["history_at"],self.now)

    def test_quota_and_task_reference_after_pro_upgrade(self):
        prices=PRICES
        previous,events=self.training(range(83,94),age=7200)
        old_reset=previous["windows"][0][2]
        current_reset=self.now+7*86400-60
        current=dict(self.usage(99,False),plan="pro",scope=previous["scope"],
                     windows=[("每周",99,current_reset)])
        log=c.UsageLog()
        log.extend(events)
        for i in range(8):
            start=self.now-7200+i*200
            turn="previous-"+str(i)
            active=log.begin(current["scope"],"user",{"turn_id":turn},start)
            log.record(active,previous["plan"],A,258400,"high",100000,95000,1800)
            log.finish(active,{"type":"task_complete","turn_id":turn},start+(120 if i<4 else 760))
        c.use_events(previous,None,log)
        self.assertIsNotNone(previous.get("history"))
        c.use_events(current,None,log)
        self.assertIsNone(current.get("history"))
        first_report={}
        table,_=c.overview({A:META},prices,current,tasks=first_report)
        self.assertNotEqual(table[A][1],"—")
        self.assertNotEqual(first_report[A]["values"][0],"—")
        self.assertFalse(current.get("tasks"))
        self.assertEqual(len(current["prior_tasks"]),8)
        cost=c.quota_per_point(current,prices)
        self.assertEqual(cost,2*c.quota_per_point(previous,prices))
        pool,_=c.allowance_pool(META,prices,current,("",""),False,[])
        self.assertEqual(pool,99*cost)
        reports={}
        rows,legend=c.overview({A:META,B:dict(META,slug=B)},prices,current,tasks=reports)
        self.assertIn("套餐换算",legend)
        self.assertIn("Pro 100",c.details(current))
        for model in (A,B):
            report=reports[model]
            self.assertNotEqual(rows[model][1],"—")
            self.assertEqual(report["counts"],(8,4,4))
            self.assertTrue(report["task_plan_reference"])
            self.assertEqual(report["request"]["confidence"],"低")
            self.assertTrue(all(entry["confidence"]=="低" for entry in report["detail"][:3]))
        c.select_profile(current,META,272000)
        self.assertIn("套餐",c.profile_info(current,A)[1])
        self.assertEqual(c.auto_pct(current,prices,A,Decimal(3)),c.display_decimal(1/cost))
        cached=c.refresh_snapshot(lambda:current,None)
        saved=c.read_cache()
        self.assertEqual(c.quota_per_point(saved,prices),cost)
        self.assertEqual(saved["prior_tasks"],current["prior_tasks"])
        self.assertEqual(saved["prior_profiles"],current["prior_profiles"])
        for key,fields in (
            ("different login",{"scope":"b"*64}),
            ("not verified",{"unverified":True}),
            ("more than one period",{"windows":[("每周",99,current_reset),("5 小时",98,self.now+3600)]}),
            ("unknown plan",{"plan":"unknown"}),
            ("new weekly reset",{"windows":[("每周",99,current_reset+100)]}),
        ):
            with self.subTest(key=key):
                other=dict(current,**fields)
                c.use_events(other,None,[] if key=="new weekly reset" else log)
                self.assertIsNone(c.quota_per_point(other,prices))
        # Same-tier reset needs no multiplier, and a verified fit takes priority.
        same=dict(current,plan=previous["plan"])
        c.use_events(same,None,log)
        self.assertEqual(c.quota_per_point(same,prices),cost/2)
        # A copied fit still belongs to the former cycle and cannot take
        # priority. A fit measured against the new reset can.
        measured=dict(previous["history"],price=previous["history"]["price"]*3)
        self.assertEqual(c.quota_per_point(dict(current,history=measured),prices),cost)
        actual=dict(current,windows=[("每周",7,current_reset)],
                    history=dict(measured,cycle_reset=current_reset))
        self.assertEqual(c.quota_per_point(actual,prices),cost*3/2)
        self.assertIsNone(c.pro_week_reset(dict(current,windows=[("每周",0,current_reset)])))
        self.assertTrue(old_reset<current_reset)

    def upgraded_week(self):
        old,events=self.training(range(83,94),age=7200)
        fresh=dict(self.usage(99,False),scope=old["scope"],plan="pro",
                   windows=[("每周",99,self.now+c.WEEK_SECONDS-60)])
        first=dict(fresh)
        c.use_events(first,None,events)
        return c.refresh_snapshot(lambda:first,None),fresh,events

    def test_local_first_and_offline_keep_a_valid_weekly_reference(self):
        from threading import Event
        prior,fresh,events=self.upgraded_week()
        expected=c.quota_per_point(prior,PRICES)
        self.assertIsNotNone(expected)
        self.now+=300
        seen=[]
        signal=Event()
        def delayed():
            signal.wait(2)
            return c.snapshot(None,{})
        def preview(value):
            seen.append(value)
            signal.set()
        with patch.object(c,"usage_events",return_value=events),patch.object(c,"read_quota",delayed):
            failed=c.refresh_snapshot(c.fetch_limits,prior,preview)
        self.assertTrue(failed["failed"])
        self.assertTrue(seen and seen[0]["pending"])
        for state in [*seen,failed,c.read_cache()]:
            self.assertEqual(state["at"],prior["at"])
            self.assertEqual(c.quota_per_point(state,PRICES),expected)
            self.assertEqual(c.quota_reference(state)["at"],c.quota_reference(prior)["at"])
        self.now+=60
        with patch.object(c,"usage_events",return_value=events),patch.object(c,"read_quota",return_value=dict(fresh,at=self.now)):
            live=c.refresh_snapshot(c.fetch_limits,failed)
        self.assertFalse(live.get("failed"))
        self.assertEqual(c.quota_per_point(live,PRICES),expected)
        for fields in (dict(plan="prolite"),dict(scope="b"*64),dict(signed_out=True),dict(unverified=True)):
            offline=dict(c.snapshot(None,{}),samples_scanned=True,**fields)
            self.assertIsNone(c.quota_reference(c.merge_limits(offline,live,self.login)))
        self.now+=c.CACHE_TTL
        self.assertIsNone(c.quota_reference(c.merge_limits(c.snapshot(None,{}),live,self.login)))

    def test_locked_new_index_cannot_fall_back_to_an_old_empty_one(self):
        import sqlite3,os
        prior,fresh,_=self.upgraded_week()
        for i in (4,5):
            path=c.codex_home()/f"state_{i}.sqlite"
            db=sqlite3.connect(path)
            self.addCleanup(db.close)
            db.execute("CREATE TABLE threads(rollout_path,model,creator_account_id,creator_user_id,updated_at)")
            db.commit()
            os.utime(path,(self.now+i,self.now+i))
        db.execute("BEGIN EXCLUSIVE")
        with patch.object(c,"read_quota",return_value=fresh):
            live=c.refresh_snapshot(c.fetch_limits,prior)
        db.rollback()
        self.assertTrue(live.get("old_samples"))
        self.assertEqual(c.quota_per_point(c.read_cache(),PRICES),c.quota_per_point(prior,PRICES))

    def test_locked_usage_index_is_not_a_successful_empty_scan(self):
        import sqlite3
        prior,fresh,_=self.upgraded_week()
        db=sqlite3.connect(c.codex_home()/"state_5.sqlite")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE threads(rollout_path,model,creator_account_id,creator_user_id,updated_at)")
        db.commit()
        db.execute("BEGIN EXCLUSIVE")
        self.now+=100
        with patch.object(c,"read_quota",side_effect=lambda:dict(fresh,at=self.now)):
            locked=c.refresh_snapshot(c.fetch_limits,prior)
            self.assertTrue(locked.get("old_samples"))
            for state in (locked,c.read_cache()):
                self.assertEqual(state["samples_at"],prior["samples_at"])
                self.assertEqual(state["prior_profiles"],prior["prior_profiles"])
                self.assertEqual(c.quota_per_point(state,PRICES),c.quota_per_point(prior,PRICES))
            db.rollback()
            self.now+=100
            cleared=c.refresh_snapshot(c.fetch_limits,locked)
        for state in (cleared,c.read_cache()):
            self.assertFalse(c._has_samples(state))
            self.assertIsNone(c.quota_reference(state))

    def test_display_tier_keeps_snapshot_and_plan_calibration_separate(self):
        for key,name in (("prolite","Pro 100"),("pro","Pro 200"),("promax","Pro 500"),
                         ("pro_lite","Pro 100"),("pro-max","Pro 500"),("plus","Plus"),
                         ("team","Business"),("self_serve_business_prolite","Business Premium")):
            state=dict(self.usage(),plan=key)
            self.assertIn(name,c.details(state))
            self.assertIn(name,c.summary(state))
            self.assertEqual(state["plan"],key)
            self.assertEqual(c.included(PRICES,A,state),3)
            self.assertEqual(sum(row[0] for row in c.plan_guide(key,A)),1)
        for key in ("new-plan","enterprise","business","self_serve_business_usage_based","edu"):
            self.assertEqual(c.included(PRICES,A,{"plan":key}),1)
        self.assertIn("上次套餐",c.details(dict(self.usage(),cached=True)))
        for flag in ("unverified","changed_login","ambiguous","local_only","signed_out"):
            self.assertNotIn("Pro 100",c.details(dict(self.usage(),**{flag:True})))
        self.assertFalse(any(row[0] for row in c.plan_guide("new-plan",A)))

    def test_local_messages_are_model_specific_and_never_applied_to_pro(self):
        for slug,span in ((A,"18–150"),(B,"6–50"),("gpt-6.2-sol","17–180"),("future","暂无")):
            rows=c.plan_guide("prolite",slug)
            for active,name,period,note,speed in rows:
                if name in ("Plus","Business 标准"):
                    self.assertIn(span,note)
                    self.assertIn("5 小时",period)
                if name.startswith("Pro "):
                    self.assertEqual(period,"每周")
                    self.assertNotIn(span,note)
                    self.assertEqual(active,name=="Pro 100")

    def test_plan_multipliers_and_ultrafast_are_independent_of_model_multipliers(self):
        for key,tier,amount,access in (("pro100","Pro 100","10× Plus","无"),
                ("pro","Pro 200","20× Plus","6.2 Sol"),("pro-max","Pro 500","50× Plus","4 款")):
            for model in (A,B,"gpt-6.2-sol","future"):
                active=[r for r in c.plan_guide(key,model) if r[0]]
                self.assertEqual(active,[(True,tier,"每周",amount,access)])
        self.assertEqual(c.BASE_MODEL,A)
        self.assertNotIn(A,c.ULTRAFAST)
        self.assertIn("不支持 Ultrafast",c.speed_message("promax",A))
        self.assertIn("Fast",c.speed_message("prolite",A))
        self.assertIn("未包含",c.speed_message("prolite","gpt-6.2-sol"))
        self.assertIn("仅",c.speed_message("pro",B))
        self.assertIn("6×",c.speed_message("pro","gpt-6.2-sol"))
        self.assertIn("8×",c.speed_message("promax","gpt-6-astra"))
        self.assertNotIn("可用",c.speed_message("promax","future-model"))
        self.assertNotIn("可用",c.speed_message("unknown","gpt-6.2-sol"))
        state=self.calibrated()
        before=c.overview({A:META},PRICES,state)[0]
        with patch.dict(c.PRO_USAGE,prolite=99):
            self.assertIn("99× Plus",str(c.plan_guide("prolite",A)))
            self.assertEqual(before,c.overview({A:META},PRICES,state)[0])
        self.assertIn("已用 35%",c.plan_summary(state))

    def test_ultrafast_credit_change_does_not_change_included_usage(self):
        from datetime import datetime,timezone
        edge=datetime(2027,3,1,8,tzinfo=timezone.utc).timestamp()
        with patch.object(c,"time",return_value=edge-1):
            rows,note=c.ultrafast_guide()
            self.assertIn("3×",note)
            self.assertIn("2027",note)
            self.assertEqual([r[2:] for r in rows],[("6×","3×*"),("6×","3×*"),("8×","6×"),("8×","6×")])
            self.assertEqual([r[1] for r in rows],["200 / 500","500","500","500"])
        with patch.object(c,"time",return_value=edge):
            rows,note=c.ultrafast_guide()
            self.assertNotIn("3×",note)
            self.assertEqual([r[2:] for r in rows],[("6×","6×"),("6×","6×"),("8×","6×"),("8×","6×")])

    def test_personal_guide_weekly_estimates_do_not_leak_between_plans_or_periods(self):
        data=self.calibrated()
        data["windows"]=[("每周",56,self.now+86400)]
        row=("1.00×","56","10M","默认")
        report=dict(values=("5","5","5"),request=dict(capacity=c.Fraction(567,10)),
                    detail=[dict(capacity=c.Fraction(28,5))])
        def guide(s,r=report):return c.plan_summary(s,row,r,272000)
        self.assertIn("整周约 101 次请求 或 10 轮任务",guide(data))
        self.assertIn("剩余约 56 次请求 或 5 轮任务",guide(data))
        self.assertNotIn("整周",guide(data,dict(report,manual=True)))
        self.assertIn("低可信",guide(data,dict(report,short_calibration=1)))
        self.assertIn("缓存",guide(dict(data,cached=True)))
        self.assertIn("已用 44%",guide(data))
        self.assertIn("剩余 56%",guide(data))
        self.assertNotIn("56%",str(c.plan_guide("pro",A)))
        for bad in ("unverified","changed_login","local_only","ambiguous","signed_out","blocked"):
            self.assertNotIn("56",guide(dict(data,**{bad:True})))
        both=dict(data,windows=data["windows"]+[("5 小时",15,self.now+50)])
        self.assertNotIn("整周",guide(both))
        self.assertIn("5 小时剩余 15%",guide(both))
        self.assertIn("0 次",guide(dict(data,windows=[("每周",0,self.now+400)])))
        self.now+=86400
        self.assertNotIn("56",guide(data))

    def test_conflict_invalidates_previous_and_disk(self):
        import switch_window as sw
        prior=c.refresh_snapshot(self.calibrated,None)
        self.now+=3
        with patch.object(sw,"configure",side_effect=sw.AccountConflict()),patch.object(c,"usage_events",return_value=[]):
            out=c.refresh_snapshot(c.fetch_limits,prior)
        self.assertIn("账号",c.meter(out))
        self.assertFalse(out["windows"] or out["profiles"] or out["history"])
        self.assertIsNone(c.read_cache())
        self.assertFalse((c.previous_limits(prior) or {}).get("windows"))
        self.now+=60
        self.assertFalse(c.refresh_snapshot(lambda:c.snapshot(None,{}),out).get("windows"))

    def test_unattributed_success_cannot_borrow_a_calibration(self):
        import switch_window as sw
        prior=c.refresh_snapshot(self.calibrated,None)
        self.now+=2
        payload={"rateLimits":{"primary":{"windowDurationMins":10080,"usedPercent":45,
                 "resetsAt":prior["windows"][0][2]}},"_scope":None}
        with patch.object(sw,"configure",return_value=("prolite",payload)),patch.object(c,"usage_events",return_value=[]):
            out=c.refresh_snapshot(c.fetch_limits,prior)
        self.assertFalse(out.get("profiles") or out.get("scope") or out.get("history"))
        self.assertFalse((c.read_cache() or {}).get("windows"))
        self.assertIn("核验",c.details(out))
        direct=c.merge_limits(c.snapshot("prolite",payload),prior,self.login)
        self.assertFalse(direct.get("profiles") or direct.get("history"))

    def test_late_response_cannot_replace_new_restriction(self):
        prior=c.refresh_snapshot(self.calibrated,None)
        self.now+=1
        def delayed():
            self.now+=5
            c.refresh_snapshot(lambda:dict(self.usage(0),scope=prior["scope"]),prior)
            self.now+=1
            return self.calibrated()
        late=c.refresh_snapshot(delayed,prior)
        self.assertTrue(c.read_cache()["blocked"])
        self.assertTrue(late["blocked"])

    def test_late_response_after_signout(self):
        prior=c.refresh_snapshot(self.calibrated,None)
        self.now+=1
        def delayed():
            self.now+=3
            c.refresh_snapshot(lambda:dict(c.snapshot(None,{}),signed_out=True),prior)
            self.now+=1
            return self.calibrated()
        late=c.refresh_snapshot(delayed,prior)
        self.assertIsNone(c.read_cache())
        self.assertFalse(late.get("windows") or late.get("profiles"))

    def test_sparse_bucket_does_not_clear_restrictions(self):
        exhausted=dict(usedPercent=100,windowDurationMins=300,resetsAt=self.now+600)
        weekly=dict(usedPercent=35,windowDurationMins=10080,resetsAt=self.now+36000)
        old={"limitId":"codex","individualLimit":{"remainingPercent":0,"limit":"50"},"primary":weekly}
        for missing in (None,{},{"remainingPercent":None}):
            current={"limitId":"codex","individualLimit":missing,"primary":weekly}
            self.assertTrue(c.snapshot("plus",dict(rateLimits=old,rateLimitsByLimitId={"codex":current}))["blocked"])
        old=dict(limitId="codex",primary=exhausted,secondary=weekly)
        current=dict(primary=None,secondary=weekly)
        result=c.snapshot("plus",dict(rateLimits=old,rateLimitsByLimitId={"codex":current}))
        self.assertIn(("5 小时",0,self.now+600),result["windows"])
        self.assertEqual(len(result["windows"]),2)

    def test_exact_counts_for_manual_and_automatic_calibration(self):
        state=self.calibrated()
        state["profiles"]=c.usage_profiles([(i,A,258400,129200,127200,0,2000) for i in range(30)])
        f=["50","0","2","1","","0","0"]
        anchor=c.calibration_price(META,PRICES,False,f)
        for baseline,expected in (("1","65"),("0.1","650"),("0.01","6,500"),("0.001","65,000")):
            r=[baseline,""]
            table=c.overview({A:META},PRICES,state,None,{A:r},{A:anchor})[0]
            trial=c.budget(META,PRICES,False,f,state,r,anchor)[0]
            self.assertEqual(table[A][1],expected)
            self.assertEqual(trial[0][-1],expected+" 次")
        state["history"].update(price=anchor*5,span=5)
        self.assertEqual(c.overview({A:META},PRICES,state)[0][A][1],"65")
        self.assertEqual(c.budget(META,PRICES,False,f,state,["",""])[0][0][-1],"65 次")

    def test_low_occupancy_keeps_larger_windows(self):
        state=self.calibrated()
        state["profiles"]=c.usage_profiles([(i,A,760000,7600,4600,4100,3000) for i in range(25)])
        c.select_profile(state,META,800000)
        fields=c.typical_task(state)+["1","","0","0"]
        table=c.overview({A:META},PRICES,state,800000)[0]
        rows,note=c.budget(META,PRICES,False,fields,state,["",""],window=800000)
        self.assertEqual(rows[0][1],"占用不足")
        self.assertIn("默认",note)
        self.assertEqual(rows[2][-1],table[A][1]+" 次")
        self.assertEqual(rows[2][1],"—")
        for mode in (True,False):
            rows,_=c.estimate(META,PRICES,mode,False,fields,window=800000)
            self.assertEqual(rows[2][1],"4,600")
            self.assertEqual(rows[2][3],"—")
        fields[2]="300"
        rows,_=c.budget(META,PRICES,True,["5",*fields[1:]],state,["",""],window=800000)
        self.assertEqual(rows[0][1],"输出超限")
        self.assertNotEqual(rows[2][3],"—")

    def test_zero_cycles_and_source_labels(self):
        state=self.calibrated()
        state["windows"].insert(0,("5 小时",0,self.now+3600))
        fields=["50","0","2","1","","0","0"]
        for readings in (["1","1"],["",""]):
            rows,note=c.budget(META,PRICES,False,fields,state,readings)
            self.assertEqual(rows[0][-1],"0 次")
            self.assertIn("5 小时",note)
        self.assertEqual(c.overview({A:META},PRICES,state)[0][A][1],"0")
        c.select_profile(state,META,272000)
        for flag,label in (("old_samples","上次样本"),("local_only","本机记录")):
            local=dict(state,**{flag:True})
            self.assertIn(label,c.profile_info(local,A)[1])
            self.assertIn(label,c.source_text(local,False,c.typical_task(local)))

    def test_later_timeout_never_outvotes_verified_response(self):
        for kind in ("blocked","conflict","signout"):
            self.now+=10
            prior=c.refresh_snapshot(self.calibrated,None)
            self.now+=1
            def delayed():
                self.now+=1
                offline=c.refresh_snapshot(lambda:1/0,prior)
                self.assertTrue(offline.get("failed"))
                self.assertEqual(offline["request_ns"],prior["request_ns"])
                self.now+=1
                if kind=="blocked":return dict(self.usage(0),scope=prior["scope"])
                if kind=="signout":return dict(c.snapshot(None,{}),signed_out=True)
                return dict(c.snapshot(None,{}),ambiguous=True)
            final=c.refresh_snapshot(delayed,prior)
            if kind=="blocked":
                self.assertTrue(final["blocked"])
                self.assertTrue(c.read_cache()["blocked"])
            else:
                self.assertFalse(final["windows"])
                self.assertIsNone(c.read_cache())

    def test_simultaneous_weekly_resets_preserve_exhaustion(self):
        reset=self.now+360000
        for delta in (-2,-1,0,1,2):
            for minutes in (300,10080):
                empty=dict(usedPercent=100,windowDurationMins=minutes,resetsAt=reset)
                full=dict(empty,usedPercent=1,resetsAt=reset+delta)
                for legacy,keyed in ((empty,full),(full,empty)):
                    state=c.snapshot("pro",dict(rateLimits={"primary":legacy},
                                     rateLimitsByLimitId={"codex":{"primary":keyed}}))
                    same=delta==0 or (minutes==10080 and abs(delta)==1)
                    expected=0 if same else 100-keyed["usedPercent"]
                    self.assertEqual(state["windows"][0][1:],(expected,keyed["resetsAt"]),
                                     (minutes,legacy,keyed))
        # An independent later observation may explicitly release the block.
        scope="a"*64
        prior=dict(c.snapshot("pro",{"rateLimits":{"primary":empty}}),scope=scope,identity=self.login)
        fresh=dict(c.snapshot("pro",{"rateLimits":{"primary":dict(empty,usedPercent=1)}}),scope=scope)
        self.assertEqual(c.merge_limits(fresh,prior,self.login)["windows"][0][1],99)

    def test_period_merge_never_splices_usage_across_reset(self):
        a={"usedPercent":100,"windowDurationMins":10080,"resetsAt":self.now-1}
        b=dict(a,usedPercent=2,resetsAt=self.now+86400)
        for old,new in ((a,b),(b,a)):
            state=c.snapshot("plus",dict(rateLimits={"primary":old},rateLimitsByLimitId={"codex":{"primary":new}}))
            self.assertEqual(state["windows"],[("每周",98,self.now+86400)])
        partial=dict(b)
        partial.pop("usedPercent")
        state=c.snapshot("plus",dict(rateLimits={"primary":dict(a,usedPercent=75)},
                               rateLimitsByLimitId={"codex":{"primary":partial}}))
        self.assertFalse(state["windows"])
        state=c.snapshot("plus",dict(rateLimits={"primary":dict(a,usedPercent=75,resetsAt=self.now+50)},
                               rateLimitsByLimitId={"codex":{"primary":partial}}))
        self.assertNotIn(("每周",25,b["resetsAt"]),state["windows"])

    def test_exhausted_window_survives_slot_change_and_sparse_refresh(self):
        short=dict(usedPercent=100,windowDurationMins=300,resetsAt=self.now+600)
        weekly=dict(usedPercent=9,windowDurationMins=10080,resetsAt=self.now+360000)
        def read(old,main):
            result=c.snapshot("prolite",dict(rateLimits=old,rateLimitsByLimitId={"codex":main}))
            return dict(result,scope="a"*64)
        for old in (dict(primary=short),dict(primary=short,secondary=weekly)):
            both=read(old,dict(primary=weekly))
            self.assertCountEqual(both["windows"],[("5 小时",0,self.now+600),("每周",91,self.now+360000)])
        prior=c.refresh_snapshot(lambda:read(dict(primary=short,secondary=weekly),{}),None)
        _,events=self.training(range(10))
        def sparse():
            x=read({},dict(primary=weekly))
            c.use_events(x,prior,events)
            return x
        follow=c.refresh_snapshot(sparse,prior)
        for result in (follow,c.read_cache()):
            self.assertEqual(c.overview({A:META},PRICES,result)[0][A][1],"0")
            self.assertFalse(result.get("history"))
        cleared=read({},dict(primary=dict(short,usedPercent=20),secondary=weekly))
        self.assertEqual(c.merge_limits(cleared,follow,self.login)["windows"][0][1],80)
        self.now+=601
        self.assertEqual(len(c.refresh_snapshot(sparse,follow)["windows"]),1)
        self.assertEqual(len(read(dict(primary=short),dict(primary=weekly))["windows"]),1)

    def test_concurrent_sparse_and_full_reads_protect_both_orders(self):
        from threading import Thread,Event
        for full_returns_first in (True,False):
            self.login+="0"
            data,events=self.training(range(10))
            short=("5 小时",0,self.now+600)
            def week():
                x=dict(data)
                c.use_events(x,None,events)
                return x
            a=c.refresh_snapshot(week,None)
            b=c.previous_limits(a)
            ready,go=Event(),Event()
            def read_full():
                ready.set()
                go.wait(5)
                return dict(data,windows=[short,*data["windows"]])
            saved=[]
            th=Thread(target=lambda:saved.append(c.refresh_snapshot(read_full,a)))
            th.start()
            self.assertTrue(ready.wait(3))
            def read_week():
                if full_returns_first:
                    go.set()
                    th.join(5)
                return week()
            try:
                latest=c.refresh_snapshot(read_week,b)
            finally:
                go.set()
                th.join(5)
            self.assertFalse(th.is_alive())
            for state in (saved[0],c.previous_limits(latest),c.read_cache()):
                self.assertIn(short,state["windows"])
                self.assertFalse(state.get("history"))
                self.assertEqual(c.overview({A:META},PRICES,state)[0][A][1],"0")
            # An explicit new reading of the missing period releases the hold.
            live=dict(data,windows=[("5 小时",60,short[2]),*data["windows"]])
            self.assertNotIn(short,c.refresh_snapshot(lambda:live,c.read_cache())["windows"])

    def test_reset_only_releases_the_exhaustion_that_expired(self):
        initial=self.usage(left=10)
        week=("每周",0,self.now+30000)
        initial.update(scope="a"*64,windows=[("5 小时",91,self.now+5),week])
        live=c.refresh_snapshot(lambda:initial,None)
        self.now+=6
        for prior in (c.previous_limits(live),c.read_cache()):
            self.assertEqual(prior["windows"],[week])
        incoming=dict(self.usage(),scope=live["scope"],windows=[("5 小时",98,self.now+18000)])
        state=c.refresh_snapshot(lambda:incoming,live)
        self.assertIn(week,state["windows"])
        self.assertEqual(c.overview({A:META},PRICES,state)[0][A][1],"0")
        self.now+=30000
        self.assertFalse(c.read_cache()["windows"])

    def test_progress_does_not_publish_superseded_balances(self):
        for kind in ("a","b","logout"):
            self.login+="z"
            prior=c.refresh_snapshot(self.calibrated,None)
            updates=[]
            def race(previous,publish):
                fresh=(dict(c.snapshot(None,{}),signed_out=True) if kind=="logout"
                       else dict(self.usage(0),scope=kind*64))
                c.refresh_snapshot(lambda:fresh,None)
                publish(dict(c.snapshot(None,{}),scope=prior["scope"],profiles=prior["profiles"]))
                return self.calibrated()
            with patch.object(c,"fetch_limits",race):
                final=c.refresh_snapshot(race,prior,updates.append)
            self.assertFalse(updates)
            self.assertTrue(final.get("changed_login") or final["blocked"])

    def test_preview_rechecks_a_tied_cache_with_an_exhausted_period(self):
        prior=c.refresh_snapshot(self.calibrated,None)
        updates=[]
        short=("5 小时",0,self.now+900)
        def race(previous,publish):
            older=dict(previous,request_ns=previous["request_ns"]-1,windows=[short],history=None)
            c.save_cache(older)
            revised=c.read_cache()
            self.assertIn(short,revised["windows"])
            self.assertFalse(c.supersedes(revised,previous) or c.supersedes(previous,revised))
            publish(dict(self.calibrated(),scanning=True))
            return self.calibrated()
        with patch.object(c,"fetch_limits",race):
            final=c.refresh_snapshot(race,prior,updates.append)
        self.assertIn(short,final["windows"])
        self.assertFalse(updates)

    def test_tenth_of_percent_is_one_complete_request(self):
        data=c.snapshot("prolite",{"rateLimits":{"primary":{"usedPercent":99.9}}})
        rows,_=c.budget(META,PRICES,False,["50","0","2","1","","0","0"],data,["0.1",""])
        self.assertEqual(rows[0][-1],"1 次")

    def test_recurring_mixed_price_round_trip(self):
        points=[(i*20+j,i,A if j%2 else B,126200,0,3000) for i in range(24,36) for j in range(20)]
        state=self.calibrated()
        state["history"]=c.fit(points,35,PRICES,"prolite")
        state["profiles"]=c.usage_profiles([(i,A,258400,129200,126200,0,3000) for i in range(20)])
        current=c.refresh_snapshot(lambda:state,None)
        for snapshot in (current,c.read_cache()):
            self.assertEqual(c.overview({A:META},PRICES,snapshot)[0][A][1],"2,600")
            self.assertEqual(c.budget(META,PRICES,False,["50","0","3","1","","0","0"],snapshot,["",""])[0][0][-1],"2,600 次")

    def test_fixed_output_reduction_can_enable_large_window(self):
        rows,note=c.budget(META,PRICES,True,["1","0","800","1","","0","50"],self.calibrated(),["",""])
        self.assertEqual(rows[0][1],"输出超限")
        self.assertNotEqual(rows[1][3],"—")

    def test_process_lock_serializes_competing_writes(self):
        import subprocess
        import time
        root=c.codex_home()
        prior=c.refresh_snapshot(self.calibrated,None)
        script="""
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import costs as c
root=Path(sys.argv[2])
c.codex_home=lambda:root
c.time=lambda:1800000001
c.cache_identity=lambda:"A"
def fetch():
    x=c.snapshot("prolite",{"rateLimits":{"primary":{"usedPercent":100}}})
    return dict(x,blocked=True,scope="a"*64)
(root/"ready").touch()
out=c.refresh_snapshot(fetch,c.read_cache())
assert out["blocked"]
"""
        with c.cache_transaction(c.cache_file()):
            child=subprocess.Popen([sys.executable,"-S","-B","-c",script,str(Path(c.__file__).parent),str(root)])
            self.addCleanup(child.wait,5)
            until=time.monotonic()+5
            while not (root/"ready").exists() and time.monotonic()<until:time.sleep(.01)
            self.assertTrue((root/"ready").exists())
            time.sleep(.15)
            self.assertIsNone(child.poll())
            self.assertFalse(c.read_cache()["blocked"])
        self.assertEqual(child.wait(timeout=5),0)
        self.now+=2
        c.save_cache(prior)
        self.assertTrue(c.read_cache()["blocked"])

    def test_concurrent_cold_start_never_adopts_another_workspace(self):
        from threading import Thread,Event
        for later_first in (False,True):
            self.login+="z"
            arrived=Event()
            release=Event()
            output=[]
            def slow():
                arrived.set()
                release.wait(5)
                return self.calibrated()
            thread=Thread(target=lambda:output.append(c.refresh_snapshot(slow,None)))
            thread.start()
            self.assertTrue(arrived.wait(3))
            def timeout():
                if not later_first:
                    release.set()
                    thread.join(5)
                return dict(c.snapshot("prolite",{}),scope="b"*64)
            try:
                b=c.refresh_snapshot(timeout,None)
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(b.get("scope"),"b"*64)
            self.assertFalse(b["windows"] or b.get("history") or b["profiles"])
            self.assertFalse((c.read_cache() or {}).get("windows"))
            self.assertEqual(c.read_cache(include_empty=True).get("scope"),"b"*64)
            if later_first:self.assertFalse(output[0]["windows"])

    def test_concurrent_other_account_never_published_to_older_request(self):
        def delayed():
            c.refresh_snapshot(lambda:dict(self.usage(40),scope="b"*64),None)
            return self.calibrated()
        result=c.refresh_snapshot(delayed,None)
        self.assertFalse(result["windows"])
        self.assertEqual(c.read_cache()["scope"],"b"*64)
        self.assertEqual(c.read_cache()["windows"][0][1],40)

    def test_memory_does_not_import_different_workspace_from_disk(self):
        first=c.refresh_snapshot(self.calibrated,None)
        self.now+=1
        second=c.refresh_snapshot(lambda:dict(self.usage(45),scope="b"*64),None)
        self.assertEqual(c.previous_limits(None)["scope"],second["scope"])
        self.assertIsNone(c.previous_limits(first))

    def test_identity_order_survives_late_verified_restriction(self):
        initial=c.refresh_snapshot(self.calibrated,None)
        def slow():
            def other():
                c.refresh_snapshot(lambda:dict(c.snapshot("prolite",{}),scope=initial["scope"]),initial)
                return dict(self.usage(59),scope="b"*64)
            c.refresh_snapshot(other,None)
            return dict(self.usage(0),scope=initial["scope"])
        result=c.refresh_snapshot(slow,initial)
        self.assertTrue(result["blocked"])
        self.assertTrue(c.read_cache()["blocked"])

    def test_two_windows_switch_to_same_workspace_only_one_gets_limits(self):
        from threading import Thread,Event
        for failure_first in (True,False):
            self.login+="q"
            prior=c.refresh_snapshot(self.calibrated,None)
            arrived=Event()
            release=Event()
            output=[]
            def restricted():
                arrived.set()
                release.wait(5)
                return dict(self.usage(0),scope="b"*64)
            thread=Thread(target=lambda:output.append(c.refresh_snapshot(restricted,prior)))
            thread.start()
            self.assertTrue(arrived.wait(3))
            def timeout():
                if not failure_first:
                    release.set()
                    thread.join(5)
                return dict(c.snapshot("prolite",{}),scope="b"*64)
            try:b=c.refresh_snapshot(timeout,prior)
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(b["scope"],"b"*64)
            self.assertTrue(c.read_cache()["blocked"])
            self.assertTrue(output[0]["blocked"])
            if not failure_first:self.assertTrue(b["blocked"])

    def test_switch_during_query(self):
        calls = []
        def fetch():
            calls.append(self.login)
            if self.login == "A":
                self.login = "B"
                return self.usage(87)
            return self.usage(26)
        value = c.refresh_snapshot(fetch, None)
        self.assertEqual(calls, ["A", "B"])
        self.assertEqual(value["identity"], "B")
        self.assertEqual(c.read_cache()["windows"][0][1], 26)
        self.login = "A"
        self.assertIsNone(c.read_cache())
        self.assertFalse(c.current_identity(value))

    def test_repeated_switch_never_publishes(self):
        def unstable():
            self.login += "x"
            return self.usage()
        result = c.refresh_snapshot(unstable, None)
        self.assertTrue(result["changed_login"])
        self.assertEqual(result["windows"], [])
        # Ordering metadata exists, but an unstable login must publish no snapshot.
        self.assertIsNone(c.read_cache(include_empty=True))

    def test_restriction_wins_over_old_samples(self):
        c.refresh_snapshot(self.usage, None)
        self.now += 40
        result = c.refresh_snapshot(lambda:self.usage(0,False), c.read_cache())
        self.assertTrue(result["old_samples"])
        self.assertTrue(c.read_cache()["blocked"])
        self.assertEqual(c.read_cache()["windows"][0][1], 0)
        offline = c.refresh_snapshot(lambda:1/0, c.read_cache())
        self.assertTrue(offline["blocked"])
        self.assertTrue(offline["failed"])
        self.assertNotIn("85%", c.meter(offline))

    def test_no_sliding_extension_of_samples(self):
        value = c.refresh_snapshot(self.usage, None)
        start = self.now
        for hours in (20,23,24,40,60,80):
            self.now = start + hours * HOUR
            value = c.refresh_snapshot(lambda:self.usage(66,False), c.previous_limits(value))
            if hours < 24:
                self.assertEqual(value["samples_at"], start)
            self.assertEqual(bool(value["profiles"]), hours < 24)
            self.assertEqual(bool(c.read_cache()["profiles"]), hours < 24)
            self.assertEqual(c.read_cache()["windows"][0][1], 66)

    def test_mixed_model_calibration(self):
        data = [(i*20+j,i,A,1000,900,10) for i in range(12) for j in range(20)]
        data[100] = (100,5,B,1000,900,10)
        h = c.fit(data,11,PRICES,"prolite")
        self.assertEqual((h["model"], h["n"], h["span"]), ("mixed",200,10))
        unit = Decimal("0.039")
        self.assertEqual(h["price"],199*unit/3 + unit)
        state = dict(self.usage(),history=h)
        self.assertEqual(c.auto_pct(state,PRICES,A,unit)*3,c.auto_pct(state,PRICES,B,unit))
        self.assertNotEqual(c.overview({A:META},PRICES,state)[0][A][1],"—")
        data[100] = (100,5,"unpriced-model",1000,900,10)
        self.assertIsNone(c.fit(data,11,PRICES,"prolite"))

    def test_clipped_default_rejects_manual_calibration(self):
        state=self.calibrated()
        fields=["400","0","1","1","","0","0"]
        self.assertEqual(c.calibration_price(META,PRICES,True,fields),0)
        for anchor in (None,Decimal(0)):
            rows,note=c.budget(META,PRICES,True,fields,state,["1",""],anchor)
            self.assertEqual(rows[0][1],"容量不足")
            self.assertEqual(rows[1][1:],("—","—","—"))
            self.assertIn("重新校准",note)
            pool,_=c.allowance_pool(META,PRICES,state,["1",""],True,fields,anchor)
            self.assertIsNone(pool)
        rows,_=c.estimate(META,PRICES,False,True,fields)
        self.assertEqual([r[-1] for r in rows],["—"]*3)

    def test_clipping_does_not_disable_independent_estimates(self):
        fields=["400","0","1","1","","0","0"]
        state=self.calibrated()
        for readings,anchor in ((["",""],None),(["1",""],Decimal("81"))):
            rows,note=c.budget(META,PRICES,True,fields,state,readings,anchor)
            self.assertEqual(rows[1][1],"—")
            self.assertTrue(rows[1][-1].endswith(" 次"))
            self.assertEqual(rows[1][-1],rows[2][-1])
            self.assertNotIn("默认档单次",note)
        self.assertEqual(rows[1][-1],"65 次")

    def test_default_capacity_boundary(self):
        for fixed_input,expected in (("257.400",Decimal("52.48")),("257.401",Decimal(0))):
            fields=[fixed_input,"0","1","1","","0","0"]
            self.assertEqual(c.calibration_price(META,PRICES,True,fields),expected)

    def test_discounted_note_matches_default_and_batch(self):
        for n in ("1","7"):
            for si,so in (("50","50"),("25","0"),("0","75"),("0","0")):
                fields=["20","50","1",n,"",si,so]
                rows,note=c.budget(META,PRICES,False,fields,self.calibrated(),["",""])
                self.assertIn(rows[0][2],note)
                self.assertIn("单次" if n=="1" else "本批",note)
                self.assertIn("默认档",note)

    def test_discounted_default_that_fits_after_savings(self):
        fields=["400","0","1","1","","50","0"]
        rows,note=c.budget(META,PRICES,True,fields,self.calibrated(),["",""])
        self.assertEqual(rows[0][1],"—")
        self.assertTrue(rows[0][-1].endswith(" 次"))
        self.assertIn(rows[0][2],note)
        self.assertEqual(c.calibration_price(META,PRICES,True,fields),0)

    def test_anchor_and_overview(self):
        state = self.usage(50)
        fields = ["80","90","2","1","","0","0"]
        anchor = c.calibration_price(META, PRICES, False, fields)
        readings = ["1",""]
        left = c.overview({A:META},PRICES,state,None,{A:readings},{A:anchor})
        self.assertEqual(c.budget(META,PRICES,False,fields,state,readings,anchor)[0][0][-1],"50 次")
        fields[:3] = ["40","90","1"]
        self.assertEqual(c.budget(META,PRICES,False,fields,state,readings,anchor)[0][0][-1],"100 次")
        self.assertEqual(left,c.overview({A:META},PRICES,state,None,{A:readings},{A:anchor}))

    def test_adaptive_sample_period_with_future_models_and_effort(self):
        future="future-model"
        def prof(days):
            rows=[(self.now-d*86400-i,future,258400,25840,25740,21000,100,"high",40)
                  for i,d in enumerate(days)]
            return c.usage_profiles(rows,asof=self.now)
        for days,expected,period in (([1]*20+[12]*50+[90]*30,20,7),
                  ([1]*19+[8]+[40]*20,20,30),([1]*19+[10]*32+[70],51,30),
                  ([1]*18+[8]+[60]*2,21,0),([40]*3000,1500,0)):
            profiles=prof(days)
            for key in ((future,258400),(future,None),(future,258400,"high")):
                self.assertEqual((profiles[key]["n"],profiles[key]["period"]),(expected,period))
        state=self.calibrated()
        state["profiles"]=prof([1]*2+[12]*25+[50]*99)
        meta=dict(META,slug=future)
        c.select_profile(state,meta,272000)
        self.assertIn("30 天",c.sample_period(state))
        self.assertIn("30",c.profile_info(state,future)[0])
        c.save_cache(state)
        cached=c.read_cache()
        self.assertEqual(cached["profiles"],state["profiles"])
        c.select_profile(cached,meta,272000,"high")
        self.assertIn("30 天",c.source_text(cached,False,c.typical_task(cached)+["1","","0","0"]))
        self.assertEqual(c.forecast_stats(cached,meta,272000)["confidence"],"低")
        state["profiles"]=prof([1]+[41]*25)
        c.select_profile(state,meta,272000)
        self.assertIn("历史",c.sample_period(state))
        self.assertEqual(c.profile_info(state,future)[0],"历史")

    @unittest.skipUnless(sys.platform=="win32","Windows extended rollout paths")
    def test_windows_path_aliases_keep_the_latest_calibration(self):
        import json,sqlite3
        from datetime import datetime,timezone
        from switch_window import account_scope
        home=c.codex_home()
        folder=home/"sessions"
        folder.mkdir()
        state,rows=self.training(range(81,90))
        state["scope"]=account_scope("test","me")
        db=sqlite3.connect(home/"state_5.sqlite")
        try:
            db.execute("CREATE TABLE threads(id,rollout_path,model,creator_account_id,creator_user_id,updated_at)")
            for name,events in (("early",rows[:-50]),("latest",rows[-50:])):
                path=folder/f"rollout-{name}.jsonl"
                data=[dict(type="session_meta",payload=dict(id=name,creator_account_id="test",creator_user_id="me"))]
                for ts,_,_,_,key,_,w,_,a,b,out,limits in events:
                    info=dict(model_context_window=w,total_token_usage=dict(total_tokens=key+1),
                              last_token_usage=dict(input_tokens=a,cached_input_tokens=b,output_tokens=out))
                    stamp=datetime.fromtimestamp(ts,timezone.utc).isoformat()
                    data.append(dict(type="event_msg",timestamp=stamp,payload=dict(type="token_count",
                                     info=info,rate_limits=dict(limits,plan_type="prolite",limit_id="codex"))))
                path.write_text("".join(json.dumps(e)+"\n" for e in data),encoding="utf8")
                aliases=[str(path)] if name=="early" else ["\\\\?\\"+str(path),str(path)]
                for i,alias in enumerate(aliases):
                    # The recent counter must work alone. Its ordinary alias must not double count.
                    db.execute("INSERT INTO threads VALUES(?,?,?,?,?,?)",(name,alias,A,"test","me",self.now-i))
                    db.commit()
                    if name=="latest":
                        log=c.usage_events()
                        self.assertEqual(len(log),len(rows))
                        self.assertFalse(log.extra_samples)
                        c.use_events(state,None,log)
                        self.assertEqual(state["history"]["end_level"],89)
                        self.assertEqual(state["history"]["n"],175)
                        self.assertNotEqual(c.overview({A:META},PRICES,state)[0][A][1],"—")
        finally:db.close()

    @unittest.skipUnless(sys.platform=="win32","Windows extended home paths")
    def test_windows_extended_home_reads_quota_and_cache(self):
        import json,sqlite3
        from datetime import datetime,timezone
        home=c.codex_home()/"test #1"
        folder=home/"sessions"
        folder.mkdir(parents=True)
        path=folder/"rollout-active.jsonl"
        record=dict(type="event_msg",timestamp=datetime.fromtimestamp(self.now-1,timezone.utc).isoformat(),
                    payload=dict(type="token_count",info=dict(model_context_window=258400,
                        total_token_usage=dict(total_tokens=100),last_token_usage=dict(input_tokens=90,output_tokens=10)),
                        rate_limits=dict(limit_id="codex",plan_type="prolite")))
        path.write_text(json.dumps(record)+"\n",encoding="utf8")
        db=sqlite3.connect(home/"state_5.sqlite")
        try:
            db.execute("CREATE TABLE threads(rollout_path,model,creator_account_id,creator_user_id,updated_at)")
            db.execute("INSERT INTO threads VALUES(?,?,?,?,?)",(str(path),A,"test","me",self.now))
            db.commit()
        finally:db.close()
        with patch.object(c,"codex_home",return_value=Path("\\\\?\\"+str(home))):
            with self.subTest("usage"):
                self.assertEqual(len(c.usage_events()),1)
            with self.subTest("cache"):
                current=c.refresh_snapshot(self.calibrated,None)
                cached=c.read_cache()
                self.assertIsNotNone(cached)
                self.assertEqual(cached["windows"],current["windows"])
                self.assertEqual(cached["history"],current["history"])

    def test_calibration_warning_uses_one_reason(self):
        state,rows=self.training(range(81,90))
        c.use_events(state,None,rows[:-50])
        reports={}
        row=c.overview({A:META},PRICES,state,tasks=reports)[0][A]
        self.assertEqual(row[1],"—")
        self.assertTrue(state.get("calibration_gap"))
        for message in (reports[A]["note"],c.details(state),c.plan_summary(state,row,reports[A])):
            self.assertIn("连续额度样本不足",message)

    def test_rotated_rollouts_history_is_not_quota_or_another_account(self):
        import sqlite3,json
        from datetime import datetime,timezone
        from switch_window import account_scope
        home=c.codex_home()
        folder=home/"sessions"
        folder.mkdir()
        tid="ab123456-1234-1234-1234-123456789abc"
        db=sqlite3.connect(home/"state_5.sqlite")
        db.execute("CREATE TABLE threads(id,rollout_path,model,creator_account_id,creator_user_id,updated_at)")
        def add_file(name,counters,days=1,owner="me",origin=tid,plan="prolite",product="codex",slug=B):
            path=folder/f"rollout-{name}-{tid}.jsonl"
            data=[dict(type="session_meta",payload=dict(id=origin,creator_account_id="acct",creator_user_id=owner)),
                  dict(type="turn_context",payload=dict(model=slug,effort="high"))]
            for i in counters:
                stamp=datetime.fromtimestamp(self.now-days*86400+i,timezone.utc).isoformat()
                data.append(dict(type="event_msg",timestamp=stamp,payload=dict(type="token_count",
                  info=dict(model_context_window=258400,total_token_usage=dict(total_tokens=i*20000),
                  last_token_usage=dict(input_tokens=19900,cached_input_tokens=19500,output_tokens=100)),
                  rate_limits=dict(limit_id=product,plan_type=plan,
                         primary=dict(window_minutes=10080,resets_at=self.now+360000,used_percent=i//5)))))
            path.write_text("".join(json.dumps(x)+"\n" for x in data),encoding="utf8")
            return path
        active=add_file("current",[62])
        db.execute("INSERT INTO threads VALUES(?,?,?,?,?,?)",(tid,str(active),B,"acct","me",self.now))
        db.commit()
        db.close()
        old=add_file("split",range(1,63))
        add_file("overlapping-copy",range(1,32))
        add_file("wrong-user",range(101,150),owner="other")
        add_file("wrong-id",range(151,200),origin="another")
        add_file("wrong-plan",range(201,250),plan="plus")
        add_file("wrong-product",range(251,300),product="review")
        add_file("future",range(300,340),days=-10)
        previous=add_file("preceding",range(400,430),days=16,slug="new-model")
        previous.rename(previous.with_name(previous.stem+"-12345678-1234-1234-1234-123456789abc.jsonl"))
        (folder/"rollout-unreadable.jsonl").write_text("{}",encoding="utf8")
        add_file("older",range(500,560),days=63,slug="old-model")
        add_file("extra",range(600,670),days=35)
        state=self.usage()
        state["scope"]=account_scope("acct","me")
        log=c.usage_events()
        self.assertFalse(log.incomplete)
        self.assertEqual(len(log),1)
        self.assertIsNone(c.history(state,log))
        self.assertEqual(state["profiles"][B,258400]["n"],62)
        self.assertEqual(state["profiles"][B,None,"high"]["n"],62)
        self.assertEqual(state["profiles"][B,None,"high"]["week_n"],62)
        self.assertEqual(state["profiles"][B,None]["period"],7)
        self.assertEqual(state["profiles"]["new-model",None]["period"],30)
        self.assertEqual(state["profiles"]["old-model",None]["period"],0)
        self.assertEqual(state["profiles"]["old-model",None]["n"],60)
        self.assertFalse(state["tasks"])
        other=dict(state,scope=account_scope("acct","other"))
        c.history(other,log)
        self.assertFalse(other["profiles"])
        # Re-evaluate the rolling cutoff, including from an unchanged file.
        self.now+=7*86400
        c.history(state,c.usage_events())
        self.assertEqual(state["profiles"][B,None]["period"],30)

    def test_own_samples_before_borrowing(self):
        m = dict(META,slug=B)
        for n,tag in ((0,"参考"),(1,"参考"),(19,"参考"),(20,"实测")):
            state = self.usage()
            state["profiles"].update(c.usage_profiles([(i,B,258400,25840,25740,21000,100) for i in range(n)]))
            sources = {}
            c.overview({A:META,B:m},PRICES,state,sources=sources)
            self.assertEqual(sources[B][0],tag)
            c.select_profile(state,m,272000)
            self.assertEqual(c.typical_task(state)[0],"10.00" if n>=20 else "50.00")
            self.assertIn(str(n if n>=20 else 25), sources[B][1])

    def test_same_model_history_survives_pro_change_without_borrowing_balance(self):
        current,live=self.training(range(9),per=50)
        current["plan"]="pro"
        log=c.UsageLog()
        log.extend((*r[:2],"pro",*r[3:]) for r in live)
        saved=c.history(dict(current),log)
        meta=dict(META,slug=B)
        for age,count in ((12,27),(48,60)):
            for i in range(count):
                row=(self.now-age*86400+i,current["scope"],"prolite",(age,i),B,
                     258400,25840,25740,21000,100,"high",20)
                log.extra_samples.extend([row,row,(*row[:1],"b"*64,*row[2:4],A,*row[5:]),
                                          (*row[:2],"plus",(age+2,i),B,*row[5:])])
        c.use_events(current,None,log)
        self.assertEqual(current["history"],saved)
        self.assertFalse(current.get("prior_tasks"))
        c.select_profile(current,meta,272000,"high")
        sample=c.reference(current)
        self.assertEqual((sample["model"],sample["n"],sample["period"]),(B,27,30))
        self.assertTrue(sample["prior_plan"])
        self.assertEqual(c.typical_task(current)[0],"10.00")
        current.update(identity=self.login)
        c.save_cache(current)
        cached=c.read_cache()
        c.select_profile(cached,meta,272000,"high")
        self.assertEqual(c.reference(cached),sample)
        self.assertFalse(cached.get("quota_reference"))
        for overrides in ({"unverified":True},{"scope":"c"*64},{"plan":"plus"},{"local_only":True}):
            denied=dict(current,**overrides)
            c.history(denied,log)
            self.assertFalse(denied["prior_profiles"])
        # Older same-model calls come before a recent cross-model sample,
        # but never displace enough current-tier observations.
        older=c.UsageLog()
        older.extra_samples=[r for r in log.extra_samples if self.now-r[0]>30*86400]
        c.use_events(current,None,older)
        c.select_profile(current,meta,272000)
        self.assertEqual((c.reference(current)["n"],c.reference(current)["period"]),(60,0))
        older.extra_samples.extend((self.now-60+i,current["scope"],"pro",(91,i),B,
                                    258400,129200,129100,120000,100,"high",20) for i in range(25))
        c.use_events(current,None,older)
        c.select_profile(current,meta,272000)
        self.assertFalse(c.reference(current).get("prior_plan"))
        self.assertEqual(c.reference(current)["n"],25)

    def test_sample_evidence_visible_without_a_calibrated_balance(self):
        current=self.completed_sample()
        current.update(history=None,windows=[("每周",99,self.now+3600)])
        reports={}
        table,_=c.overview({A:META},PRICES,current,tasks=reports)
        self.assertEqual(table[A][1:3],("—","—"))
        report=reports[A]
        self.assertEqual(c.task_cells(report,table[A][1]),["—"]*4)
        captions=c.task_captions(report)
        self.assertIn("25",captions[0])
        self.assertIn("6",captions[1])
        self.assertIn("3",captions[2])
        self.assertIn("3",captions[3])
        rows=c.forecast_panel(report,"—")[1]
        self.assertEqual([r[1] for r in rows[1:]],["25","6","3","3","3","3"])
        self.assertTrue(all(r[2:5]==("—","—","—") for r in rows[1:]))
        for flag in ("unverified","ambiguous","signed_out","local_only","changed_login"):
            c.overview({A:META},PRICES,dict(current,**{flag:True}),tasks=reports)
            self.assertNotIn("25",c.task_captions(reports[A])[0])
            self.assertEqual(reports[A].get("counts"),(0,0,0))

    def test_early_week_explains_when_forecasts_can_start(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.language())
        current=dict(self.completed_sample(),history=None,windows=[("每周",99,self.now+3600)])
        for lang in ("zh","en"):
            i18n.set_language(lang)
            reports={}
            row=c.overview({A:META},PRICES,current,tasks=reports)[0][A]
            report=reports[A]
            title,_,note=c.forecast_panel(report,row[1])
            self.assertIn("1%",report["note"])
            self.assertIn("3%",report["note"])
            self.assertIn("自动" if lang=="zh" else "automatic",title.lower())
            self.assertIn("40",note)
            manual=c.overview({A:META},PRICES,current,calibrations={A:("0.5","")},tasks=reports)[0][A]
            self.assertNotIn("3%",reports[A]["note"])
            self.assertEqual(manual[1],"198")
            if lang=="en":
                self.assertTrue(all(not any("一"<=ch<="鿿" for ch in text)
                                    for text in (title,note,report["note"])))

    def test_previous_effort_uses_the_matching_tier_mean(self):
        state=self.calibrated()
        state["prior_profiles"]=c.usage_profiles([(self.now-500+i,B,258400,20500,20000,10000,500,"high",200)
                                                  for i in range(40)],asof=self.now)
        meta=dict(META,slug=B)
        c.select_profile(state,meta,272000,"high")
        self.assertTrue(c.reference(state)["prior_plan"])
        self.assertIn("high",c.effort_options(meta,state))
        self.assertIn("原套餐",c.profile_info(state,B)[0])
        self.assertIn("相近",c.effort_summary(state,PRICES)[1])
        self.assertNotIn("high",c.effort_options(meta,dict(state,unverified=True)))
        self.assertNotIn("high",c.effort_options(meta,dict(state,samples_at=self.now-c.CACHE_TTL)))

    def test_calibration_never_walks_into_another_cycle(self):
        state,rows=self.training(range(8),per=40)
        c.use_events(state,None,rows)
        initial=c.refresh_snapshot(lambda:state,None)
        reset=initial["windows"][0][2]
        fresh=dict(self.usage(93,False),scope=initial["scope"],windows=[("每周",93,reset+1)])
        step=c.merge_limits(fresh,initial,self.login)
        self.assertTrue(c.calibration_valid(step))
        next_week=dict(fresh,windows=[("每周",93,reset+2)])
        self.assertFalse(c.merge_limits(next_week,step,self.login)["history"])
        self.assertFalse(c.calibration_valid(dict(step,windows=next_week["windows"])))
        self.assertFalse(c.quota_per_point(dict(step,windows=next_week["windows"]),PRICES))

    def test_effort_fallback_has_one_range_across_every_view(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.language())
        state=self.completed_sample()
        state["profiles"]=c.usage_profiles([(self.now-250+i,A,258400,129200,129100,115510,100,"high",20)
                                           for i in range(150)],asof=self.now)
        state["history"].update(checks=[[A,258400,5,10000,10]],diagnostics=[[A,258400,1,0]])
        for lang in ("zh","en"):
            i18n.set_language(lang)
            for effort in ("medium","high",None):
                reports,sources={},{}
                rows,_=c.overview({A:META},PRICES,state,sources=sources,efforts={A:effort},tasks=reports)
                report=reports[A]
                c.select_profile(state,META,272000,effort)
                fields=c.typical_task(state)+["1","","0","0"]
                _,note=c.budget(META,PRICES,False,fields,state,("",""))
                _,bounds,explanation=c.forecast_panel(report,rows[A][1])
                low,high=bounds[1][2],bounds[1][4]
                self.assertNotIn("—",(low,high))
                for text in (note,sources[A][1]):
                    self.assertIn(low+"–"+high,text)
                    self.assertIn(bounds[1][6],text)
                fallback=effort=="medium"
                self.assertEqual(bool(report.get("request_effort_reference")),fallback)
                self.assertEqual(report["request"]["confidence"],"低" if effort else "中")
                self.assertEqual(("参考" if lang=="zh" else "ref") in c.task_captions(report)[0].lower(),fallback)
                for text in (c.plan_summary(state,rows[A],report,272000,effort),explanation):
                    self.assertEqual(("综合强度" if lang=="zh" else "mixed effort") in text.lower(),fallback)

    def test_plan_distinguishes_only_tasks_using_a_prior_tier(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.language())
        state=self.completed_sample()
        state["prior_tasks"]=state.pop("tasks")
        for lang in ("zh","en"):
            i18n.set_language(lang)
            for with_calls in (True,False):
                sample=state if with_calls else dict(state,profiles={})
                reports={}
                rows,_=c.overview({A:META},PRICES,sample,tasks=reports)
                self.assertTrue(reports[A]["task_plan_reference"])
                self.assertFalse(reports[A].get("request_plan_reference"))
                summary=c.plan_summary(sample,rows[A],reports[A],272000)
                self.assertIn("任务参考原套餐" if lang=="zh" else "Tasks use the previous Pro tier",summary)

    def test_sample_captions_separate_request_and_task_sources(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.language())
        state=self.completed_sample()
        state["profiles"].update(c.usage_profiles([(self.now-i,B,258400,30000,29500,20500,500) for i in range(80)]))
        reports={}
        for lang in ("zh","en"):
            i18n.set_language(lang)
            table,_=c.overview({B:dict(META,slug=B)},PRICES,state,tasks=reports)
            prompts=c.task_captions(reports[B])
            self.assertIn("80",prompts[0])
            self.assertIn("6",prompts[1])
            self.assertIn("参考" if lang=="zh" else "ref",prompts[1].lower())
            self.assertNotIn("参考" if lang=="zh" else "ref",prompts[0].lower())
            self.assertNotEqual(table[B][1],"—")
            if lang=="en":
                self.assertTrue(all(not any("一"<=ch<="鿿" for ch in prompt) for prompt in prompts))

    def test_insufficient_entire_history_does_not_predict_from_a_single_request(self):
        state=self.calibrated()
        state["profiles"]=c.usage_profiles([(self.now,B,258400,31930,31641,14976,289)],asof=self.now)
        meta=dict(META,slug=B)
        reports={}
        result=c.overview({B:meta},PRICES,state,tasks=reports)[0][B]
        self.assertEqual(result[1:3],("—","—"))
        self.assertIn("不足 20",reports[B]["note"])
        c.select_profile(state,meta,272000)
        fields=c.typical_task(state)+["1","","0","0"]
        r,note=c.budget(meta,PRICES,False,fields,state,["",""])
        self.assertIn("不足 20",note)
        self.assertEqual(r[0][-1],"—")
        manual=c.overview({B:meta},PRICES,state,calibrations={B:("1","")})[0]
        self.assertEqual(manual[B][1],"65")
        state["windows"]=[("每周",0,self.now+500)]
        self.assertEqual(c.overview({B:meta},PRICES,state)[0][B][1],"0")

    def test_calibration_alone_cannot_turn_example_fields_into_remaining_usage(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.language())
        prices=c.load_prices()
        models={A:META,B:dict(META,slug=B)}
        for valid in (0,1,19,20):
            state,events=self.training(range(12))
            # Quota deltas can be priced even when the effective window is absent.
            events=[row if i<valid else (*row[:6],None,*row[7:]) for i,row in enumerate(events)]
            c.use_events(state,None,events)
            self.assertTrue(c.calibration_valid(state))
            for lang,warning in (("zh","不足 20"),("en","Fewer than 20")):
                i18n.set_language(lang)
                reports={}
                table,_=c.overview(models,prices,state,tasks=reports)
                for slug,meta in models.items():
                    with self.subTest(valid=valid,lang=lang,model=slug):
                        c.select_profile(state,meta,272000)
                        row,report=table[slug],reports[slug]
                        self.assertEqual(row[1:3]==("—","—"),valid<20)
                        self.assertEqual("request" in report,valid>=20)
                        if valid<20:
                            self.assertIn(warning,report["note"])
                            self.assertIn(warning,c.plan_summary(state,row,report))
                        elif slug==B:
                            self.assertTrue(report["request_reference"])
                        for fixed in (False,True):
                            trial=c.TrialInputs()
                            trial.fixed=fixed
                            values=trial.values(state,meta,272000)
                            fields=[values[i] for i in range(3)]+["2","640","0","0"]
                            rows,note=c.budget(meta,prices,fixed,fields,state,["",""])
                            self.assertEqual(c.budget(meta,prices,fixed,fields[:5],state,["",""]),(rows,note))
                            if valid<20:
                                self.assertIn(warning,note)
                                self.assertTrue(all(r[2:]==("—","—") for r in rows))
                            else:
                                self.assertNotEqual(rows[0][-1],"—")
                            compare,_=c.compare_models(models,slug,prices,fixed,fields,state,["",""],272000)
                            self.assertEqual(compare[slug][1:3]==("—","—"),valid<20)

    def test_sparse_calls_keep_manual_trials_limits_and_completed_task_forecasts(self):
        for valid in (0,1,19):
            state=self.completed_sample()
            state["profiles"]=c.usage_profiles([(i,A,258400,129200,129100,115510,100)
                                                for i in range(valid)])
            # A stale second baseline and an unselected snapshot are not manual input.
            fields=c.typical_task(state)+["1",""]
            self.assertEqual(c.budget(META,PRICES,False,fields,state,["","1"])[0][0][-1],"—")
            stale=c.overview({A:META},PRICES,state,calibrations={A:("","1")})[0][A]
            self.assertEqual(stale[1:3],("—","—"))
            self.assertIn("不足 20",c.summary(state))
            c.select_profile(state,META,272000)
            fields=c.typical_task(state)+["1","","0","0"]
            reports={}
            row=c.overview({A:META},PRICES,state,tasks=reports)[0][A]
            self.assertEqual(row[1:3],("—","—"))
            self.assertNotEqual(c.task_column(reports[A]),"—")
            expired=dict(state,samples_at=self.now-c.CACHE_TTL)
            c.overview({A:META},PRICES,expired,tasks=reports)
            self.assertEqual(c.task_column(reports[A]),"—")
            self.assertEqual(c.overview({A:META},PRICES,state,calibrations={A:("1","")})[0][A][1],"65")
            self.assertEqual(c.budget(META,PRICES,False,fields,state,["1",""])[0][0][-1],"65 次")
            for fixed in (False,True):
                edited=["25",*fields[1:]]
                self.assertNotEqual(c.budget(META,PRICES,fixed,edited,state,["",""])[0][0][-1],"—")
            for status,overview,trial in ((dict(blocked=True),"—","受限"),
                                          (dict(windows=[("每周",0,self.now+50)]),"0","0 次")):
                limited=dict(state,**status)
                self.assertEqual(c.overview({A:META},PRICES,limited)[0][A][1],overview)
                self.assertEqual(c.budget(META,PRICES,False,fields,limited,["",""])[0][0][-1],trial)

    def test_output_exceeds_target(self):
        f = ["0.1","95","2","1","","0","0"]
        for operation in (lambda:c.estimate(META,PRICES,False,False,f),
                          lambda:c.comparison_task(META,872000,False,f,272000),
                          lambda:c.budget(META,PRICES,False,f,self.usage(),["",""])):
            with self.assertRaisesRegex(ValueError, "0.78%"):
                operation()
        f[0] = "0.78"
        self.assertEqual(c.comparison_task(META,872000,False,f,272000)[0],15)

    def test_failed_quota_saves_new_samples_without_extending_quota(self):
        old=c.refresh_snapshot(self.usage,None)
        self.now+=400
        def offline():
            data=c.snapshot("prolite",{})
            data["profiles"]=c.usage_profiles([(1,A,258400,77520,77420,65000,100)])
            return data
        result=c.refresh_snapshot(offline,old)
        self.assertTrue(result["failed"])
        for state in (result,c.read_cache()):
            self.assertEqual((state["at"],state["samples_at"]),(old["at"],self.now))
            self.assertEqual(state["profiles"][A,258400]["occupancy"],"30.00")
            self.assertEqual(state["windows"][0][1],85)
        self.now=old["at"]+24*HOUR
        for state in (c.previous_limits(result),c.read_cache()):
            self.assertFalse(state["windows"])
            self.assertTrue(state["profiles"])
        self.now+=400
        self.assertFalse((c.read_cache() or {}).get("profiles"))

    def test_five_minutes_is_a_refresh_deadline_not_expiry(self):
        live=c.refresh_snapshot(self.usage,None)
        self.assertIn(c.next_expiry(live),(300,301))
        self.now+=301
        self.assertFalse(c.quota_expired(live))
        self.assertIn("缓存",c.meter(live))
        offline=c.refresh_snapshot(lambda:1/0,c.previous_limits(live))
        self.assertTrue(offline["failed"])
        self.assertIn(c.next_expiry(offline),(60,61))
        self.assertEqual(offline["at"],live["at"])
        self.now+=60
        again=c.refresh_snapshot(lambda:1/0,c.previous_limits(offline))
        self.assertIn(c.next_expiry(again),(120,121))
        self.assertEqual(c.meter(again),c.meter(c.previous_limits(again)))
        self.assertIn("85%",c.meter(again))
        self.assertIn("刷新失败",c.details(again))

    def test_reset_invalidates_before_retry(self):
        state=self.usage()
        state["windows"]=[("每周",85,self.now+12)]
        live=c.refresh_snapshot(lambda:state,None)
        self.assertIn(c.next_expiry(live),(12,13))
        self.now+=12
        self.assertTrue(c.quota_expired(live))
        self.assertFalse(c.previous_limits(live)["windows"])
        self.assertFalse(c.read_cache()["windows"])
        self.assertTrue(c.read_cache()["profiles"])

    def test_do_not_merge_other_account_or_plan(self):
        active=c.refresh_snapshot(lambda:dict(self.usage(),scope="a"*64),None)
        self.now+=20
        other=c.refresh_snapshot(lambda:dict(c.snapshot("prolite",{}),scope="b"*64),active)
        self.assertFalse(other.get("windows"))
        self.assertFalse(other.get("profiles"))
        self.assertFalse((c.read_cache() or {}).get("windows"))
        changed=c.refresh_snapshot(lambda:dict(c.snapshot("plus",{}),scope="a"*64),active)
        self.assertFalse(changed.get("profiles"))
        self.assertFalse(changed.get("windows"))

    def test_effort_cost_per_model_and_blended_baseline(self):
        state=self.calibrated()
        models={A:META,B:dict(META,slug=B)}
        rows=[(self.now-100+i,A,258400,129200,129200-out,120000,out,e,r)
              for e,out,r in [("medium",200,50),("max",2100,1950)] for i in range(32)]
        state["profiles"]=c.usage_profiles(rows)
        ordinary=c.overview(models,PRICES,state)[0]
        counts=[]
        for effort,out,reason in [("medium",200,50),("max",2100,1950)]:
            c.select_profile(state,META,272000,effort)
            sample=state["sample"]
            self.assertEqual((sample["n"],sample["out"],sample["reasoning"]),(32,32*out,32*reason))
            self.assertIn(f"含推理 {reason:,}",c.effort_summary(state,PRICES)[0])
            fields=c.typical_task(state)+["1","","0","0"]
            self.assertEqual(Decimal(fields[2])*1000,out)
            table=c.overview(models,PRICES,state,efforts={A:effort})[0]
            self.assertEqual(table[B],ordinary[B])
            self.assertEqual(table[A][0],ordinary[A][0])
            result,_=c.budget(META,PRICES,False,fields,state,["",""])
            self.assertEqual(result[0][-1],table[A][1]+" 次")
            counts.append(int(table[A][1].replace(",","")))
        self.assertGreater(counts[0],counts[1])
        self.assertEqual(c.overview(models,PRICES,state)[0],ordinary)
        self.assertEqual(c.forecast_stats(state,META,272000,"max")["confidence"],"低")
        self.assertEqual(c.forecast_factor(state,META,272000,"max"),1)

    def test_reasoning_is_an_output_subset_not_an_extra_charge(self):
        rates={A:dict(PRICES[A],usd=[10,1,50],threshold=None)}
        state=self.usage()
        for reasoning in (0,95,100,101,None,-1,True):
            state["profiles"]=c.usage_profiles([(1,A,258400,1100,1000,500,100,"high",reasoning)])
            c.select_profile(state,META,272000,"high")
            self.assertEqual("reasoning" in state["sample"],type(reasoning)==int and 0<=reasoning<=100)
            fields=c.mean_task(state)[:3]+["1","","0","0"]
            for api,cost in [(False,"0.205"),(True,"0.0105")]:
                amounts={}
                c.estimate(META,rates,api,True,fields,amounts)
                self.assertEqual(amounts[0],Decimal(cost))
            self.assertIn("手填",c.effort_summary(state,rates,True)[1])

    def test_effort_fallback_catalog_and_cache(self):
        state=self.calibrated()
        state["profiles"]=c.usage_profiles([(i,A,258400,129200,129100,90000,100,"high",70) for i in range(25)]
                +[(33,A,475000,47500,47200,40000,300,"future",200),(34,B,258400,30000,29000,18000,1000,"max",950)])
        c.save_cache(state)
        cached=c.read_cache()
        self.assertEqual(cached["profiles"],state["profiles"])
        self.assertEqual(cached["profiles"][A,None]["n"],26)
        self.assertEqual(set(c.effort_options(META,cached)),{None,"high","future"})
        meta=dict(META,default_reasoning_level="future",
                  supported_reasoning_levels=[{"effort":"future"},"max","max",{},"bad id"])
        self.assertEqual(list(c.effort_options(meta,cached)),[None,"future","max"])
        c.select_profile(cached,meta,272000,"future")
        # One off-window request must not replace the 25-request model baseline.
        self.assertEqual(cached["sample"],cached["profiles"][A,258400])
        self.assertEqual(c.profile_info(cached,A)[0],"缺样")
        self.assertIn("仅 1 次",c.effort_summary(cached,PRICES)[1])
        c.select_profile(cached,meta,272000,"max")
        self.assertEqual(cached["sample"],cached["profiles"][A,258400])
        self.assertEqual(c.profile_info(cached,A)[0],"缺样")
        self.assertIn("无样本",c.effort_summary(cached,PRICES)[1])
        c.select_profile(cached,meta,272000)
        self.assertNotIn("effort",cached["sample"])
        self.now+=86401
        self.assertTrue(c.expire_samples(cached))
        self.assertFalse(cached["profiles"] or c.reference(cached))

    def test_cached_empty_rollouts_obey_the_file_cap(self):
        path=c.codex_home()/"empty.jsonl"
        path.touch()
        cache={}
        list(c._file_markers(path,"a"*64,None,{},cache,100))
        self.assertEqual(len(cache),1)
        full={i:() for i in range(2048)}
        self.assertEqual(list(c._file_markers(path,"a"*64,None,cache,full,100)),[])
        self.assertEqual(len(full),2048)

    def test_unchanged_rollout_reuse_rechecks_owner_window_and_rewrites(self):
        import sqlite3,json
        from datetime import datetime,timezone
        from switch_window import account_scope
        home=c.codex_home()
        parent=home/"sessions"
        parent.mkdir()
        path=parent/"live.jsonl"
        db=sqlite3.connect(home/"state_5.sqlite")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE threads(rollout_path,model,creator_account_id,creator_user_id,updated_at,thread_source)")
        db.execute("INSERT INTO threads VALUES(?,?,?,?,?,?)",(str(path),A,"acct","me",self.now,"user"))
        db.commit()
        def event(kind,delta,**values):
            stamp=datetime.fromtimestamp(self.now+delta,timezone.utc).isoformat()
            return json.dumps(dict(type="event_msg",timestamp=stamp,payload=dict(type=kind,**values)))+"\n"
        def request(total,delta):
            return event("token_count",delta,info=dict(model_context_window=258400,
                last_token_usage=dict(input_tokens=1200,cached_input_tokens=300,output_tokens=30),
                total_token_usage=dict(total_tokens=total)),rate_limits=dict(plan_type="prolite",
                primary=dict(window_minutes=10080,resets_at=self.now+360000,used_percent=12)))
        header=json.dumps(dict(type="session_meta",payload=dict(creator_account_id="acct",
            creator_user_id="me",instructions="not-a-meter-field")))+"\n"
        first=header+event("task_started",-60,turn_id="demo")+request(1230,-50)
        path.write_text(first,encoding="utf8")
        state=dict(self.usage(),scope=account_scope("acct","me"))
        partial=c.usage_events()
        self.assertEqual(len(partial),1)
        self.assertFalse(partial.completed(state,PRICES,self.now))
        # No decoding of unchanged JSONL data. Event groups are reconstructed,
        # not borrowed by reference from an earlier, mutable scan.
        partial.groups.clear()
        partial[0][11]["primary"]["used_percent"]=99
        with patch.object(c.json,"loads",side_effect=AssertionError("unchanged rollout parsed twice")):
            warm=c.usage_events()
        self.assertEqual(warm[0][11]["primary"]["used_percent"],12)
        self.assertTrue(warm.groups)
        with path.open("a",encoding="utf8") as stream:
            stream.write(request(2460,-30)+event("task_complete",-10,turn_id="demo",last_agent_message="not-a-meter-field"))
        complete=c.usage_events()
        self.assertEqual(complete.completed(state,PRICES,self.now)[0][5:9],[2,2400,600,60])
        db.execute("UPDATE threads SET creator_user_id='other'")
        db.commit()
        self.assertFalse(c.usage_events())
        db.execute("UPDATE threads SET creator_user_id='me'")
        db.commit()
        self.assertEqual(len(c.usage_events()),2)
        self.now+=604775
        recent=c.usage_events()
        self.assertFalse(recent)
        self.assertEqual(len(recent.extra_samples),2)
        self.assertFalse(recent.completed(state,PRICES,self.now))
        path.write_text(header+request(1230,-20),encoding="utf8")
        rewritten=c.usage_events()
        self.assertEqual(len(rewritten),1)
        self.assertFalse(rewritten.extra_samples or rewritten.groups)
        path.unlink()
        self.assertFalse(c.usage_events())

    def test_turn_effort_and_counters_follow_session_boundaries(self):
        import sqlite3,json
        from datetime import datetime,timezone
        from switch_window import account_scope
        home=c.codex_home()
        parent=home/"sessions"
        parent.mkdir()
        stamp=datetime.fromtimestamp(self.now-20,timezone.utc).isoformat()
        def turn(effort):
            return dict(type="turn_context",payload=dict(model=A,effort=effort))
        def token(total):
            usage=dict(input_tokens=129100,cached_input_tokens=50000,output_tokens=100,reasoning_output_tokens=40)
            info=dict(last_token_usage=usage,total_token_usage=dict(total_tokens=total),model_context_window=258400)
            return dict(type="event_msg",timestamp=stamp,payload=dict(type="token_count",info=info,
                        rate_limits=dict(limit_id="codex",plan_type="prolite")))
        conn=sqlite3.connect(home/"state_5.sqlite")
        try:
            conn.execute("CREATE TABLE threads(rollout_path,model,creator_account_id,creator_user_id,updated_at)")
            for i,events in enumerate([[turn("high"),token(1),token(1),turn("max"),token(2),turn(None),token(3),turn("max"),token(4)],
                                      [token(1)],[turn("high"),token(1)]]):
                path=parent/f"{i}.jsonl"
                path.write_text("".join(json.dumps(x)+"\n" for x in events),encoding="utf8")
                conn.execute("INSERT INTO threads VALUES(?,?,?,?,?)",(str(path),A,"test","other" if i==2 else "me",self.now-i))
            conn.commit()
        finally:conn.close()
        state=self.usage()
        state.update(scope=account_scope("test","me"))
        c.history(state)
        self.assertEqual(state["profiles"][A,258400]["n"],5)
        self.assertEqual(state["profiles"][A,258400,"high"]["n"],1)
        self.assertEqual(state["profiles"][A,258400,"max"]["n"],2)
        self.assertEqual(state["profiles"][A,258400,"max"]["reasoning"],80)

    def test_complete_parent_with_linked_cost_and_duplicate_counters(self):
        import sqlite3,json
        from datetime import datetime,timezone
        from switch_window import account_scope
        home=c.codex_home()
        folder=home/"sessions"
        folder.mkdir()
        def log(name,slug,kind="user",root="first",close="task_complete",user="me",plan="prolite",end=200):
            turn=root if kind=="user" else name
            stamp=lambda offset:datetime.fromtimestamp(self.now-offset,timezone.utc).isoformat()
            def event(typ,offset=500,**payload):
                return dict(type="event_msg",timestamp=stamp(offset),payload=dict(type=typ,**payload))
            def counter(total,a,b,out):
                return event("token_count",rate_limits=dict(limit_id="codex",plan_type=plan),
                    info=dict(model_context_window=258400,total_token_usage=dict(total_tokens=total),
                              last_token_usage=dict(input_tokens=a,cached_input_tokens=b,output_tokens=out)))
            usage=counter(1000,1000,0,0) if kind!="user" else counter(3270,3000,3000,270)
            events=[event("task_started",900,turn_id=turn,root_turn_id=root),
                    dict(type="turn_context",payload=dict(turn_id=turn,model=slug,effort="high")),
                    usage,usage,counter(usage["payload"]["info"]["total_token_usage"]["total_tokens"],0,0,0)]
            if close:events.append(event(close,end,turn_id=turn,root_turn_id=root))
            path=folder/(name+".jsonl")
            path.write_text("".join(json.dumps(e)+"\n" for e in events),encoding="utf8")
            db.execute("insert into threads values(?,?,?,?,?,?)",(str(path),slug,"acct",user,self.now,kind))
        db=sqlite3.connect(home/"state_5.sqlite")
        try:
            db.execute("create table threads(rollout_path,model,creator_account_id,creator_user_id,updated_at,thread_source)")
            log("sub",B,"subagent")
            log("other",B,"subagent",user="other")
            log("main",A)
            log("unfinished",A,root="pending",close=None)
            log("cancelled",A,root="aborted",close="turn_aborted")
            log("otherplan",A,root="plan",plan="plus")
            log("child-only",B,"subagent",root="orphan")
            log("partial",A,root="pending-child")
            log("pending-sub",B,"subagent",root="pending-child",close=None)
            log("missing",A,root="missing-rate")
            log("unknown","future","subagent",root="missing-rate")
            db.commit()
        finally:db.close()
        data=self.usage()
        data.update(scope=account_scope("acct","me"))
        with patch.object(c,"load_prices",return_value=PRICES):c.history(data)
        self.assertEqual([r[:11] for r in data["tasks"]],[[self.now-200,700,A,258400,"high",1,3000,3000,270,1,200000000]])
        self.assertEqual(data["tasks"][0][12:],[self.now-900,self.now-200])
        # Simulate two large active rollouts on opposite sides of the old
        # 2 GiB cutoff. A long non-event must not swallow the next marker.
        main=folder/"main.jsonl"
        original=main.read_bytes()
        main.write_bytes(b'{"type":"response_item","payload":"' + b'x'*150000 + b'"}\n' + original)
        stat=Path.stat
        def large_file(path,*args,**kwargs):
            from types import SimpleNamespace
            if path.name in ("main.jsonl","sub.jsonl"):
                return SimpleNamespace(st_size=1200*1024**2,st_mode=stat(path).st_mode)
            return stat(path,*args,**kwargs)
        with patch.object(Path,"stat",large_file):
            scan=c.usage_events()
        self.assertFalse(scan.incomplete)
        self.assertEqual(scan.completed(data,PRICES,self.now),data["tasks"])


    def test_cycle_jitter_only_with_same_scope_plan_product_period(self):
        state,source=self.training(range(8))
        def check(delta,change=None):
            rows=list(source)
            for i in range(25,50):
                e=list(rows[i])
                p=dict(e[11]["primary"])
                p["resets_at"]+=delta
                e[11]={"primary":p}
                if change:change(e,p)
                rows[i]=tuple(e)
            h=c.history(dict(state),rows)
            return h["n"] if h else 0
        self.assertEqual(check(1),check(0))
        self.assertEqual(check(-1),check(0))
        for delta,alter in [(2,None),(-2,None),(1,lambda e,p:p.update(window_minutes=300)),
                            (1,lambda e,p:e.__setitem__(1,"other")),(0,lambda e,p:e.__setitem__(2,"plus")),
                            (1,lambda e,p:e.__setitem__(3,"other"))]:
            self.assertLess(check(delta,alter),check(0))

    def test_status_before_lookback_only_ignores_identical_zero(self):
        import json,sqlite3
        from datetime import datetime,timezone
        from switch_window import account_scope
        folder=c.codex_home()/"sessions"
        folder.mkdir()
        file=folder/"roll.jsonl"
        db=sqlite3.connect(c.codex_home()/"state_5.sqlite")
        db.execute("create table threads(rollout_path,model,creator_account_id,creator_user_id,updated_at,thread_source)")
        db.execute("insert into threads values(?,?,?,?,?,?)",(str(file),A,"acct","me",self.now,"user"))
        db.commit()
        db.close()
        def evt(age,kind,**kw):
            return dict(type="event_msg",timestamp=datetime.fromtimestamp(self.now-age,timezone.utc).isoformat(),
                        payload=dict(type=kind,**kw))
        def count(age,total,inp=0,plan=None):
            info=dict(model_context_window=258400,total_token_usage=dict(total_tokens=total),
                      last_token_usage=dict(input_tokens=inp,output_tokens=0,cached_input_tokens=0))
            return evt(age,"token_count",info=info,rate_limits=dict(limit_id="codex",plan_type=plan))
        for first,repeat,inp,expect in [(10,10,0,1),(10,10,1,0),(10,11,0,0),(None,None,0,0)]:
            events=[count(604900,first,10,"prolite"),evt(90,"task_started",turn_id="a"),
                    count(80,repeat,inp),count(70,30,20,"prolite"),evt(60,"task_complete",turn_id="a")]
            file.write_text("".join(json.dumps(e)+"\n" for e in events),encoding="utf8")
            data=dict(self.usage(),scope=account_scope("acct","me"))
            c.history(data)
            self.assertEqual(len(data["tasks"]),expect)
            profile=data["profiles"][A,258400]
            self.assertEqual(profile["week_n"],1)
            self.assertEqual(profile["n"],2 if first is not None else 1)
            self.assertEqual(profile["period"],30 if first is not None else 7)

    def test_fractional_range_counts_match_between_panels(self):
        from fractions import Fraction
        for n in (1,115,11351,62391):
            for margin in (0,3500,3967,10000):
                stats=dict(capacity=Fraction(n*10+9,10),margin=margin,confidence="低",source="同档")
                row=c.forecast_panel({"request":stats},f"{n:,}")[1][1]
                self.assertIn(row[2]+"–"+row[4]+" 次",c.range_text(n,stats))
        self.assertEqual(c.forecast_bounds(Fraction(1,10),5000),(0,1))

    def test_turn_types_confidence_and_rounded_display(self):
        from fractions import Fraction
        state=self.completed_sample()
        report=c.task_estimate(state,PRICES,META,272000,None,Fraction(3))
        self.assertEqual([r["value"] for r in report["detail"]],["13","30","10","30","10"])
        title,rows,note=c.forecast_panel(report,"5")
        self.assertIn("无子代理 30 轮",title)
        self.assertEqual(rows[6][3],"10")
        self.assertEqual(rows[6][5:7],("—","低"))
        self.assertIn("5 轮",note)
        state["tasks"]=state["tasks"][:-1]
        small=c.task_estimate(state,PRICES,META,272000,None,Fraction(3))
        self.assertEqual(c.forecast_panel(small,"5")[1][6][3],"—")
        self.assertIn("样本不足",c.forecast_panel(small,"5")[0])
        self.assertEqual(c.forecast_panel({"values":("0",)*3},"0")[1][-1][3],"0")

    def test_concentration_cannot_charge_a_second_duration_reserve(self):
        sample=self.completed_sample()["tasks"][0]
        short=[([*sample,0,self.now-20,self.now-1],float(1+i%5)) for i in range(20)]
        normal=c.weighted_values([(price,) for _,price in short])[0]
        self.assertEqual(c.task_mean(short)[0],normal)
        short[-1][0][1]=600
        self.assertGreater(c.task_mean(short)[0],normal)
        self.assertLessEqual(c.task_mean(short)[0],normal*1.1)

    def test_turn_replay_excludes_overlaps_and_tracks_sampling(self):
        from fractions import Fraction
        row=self.completed_sample()["tasks"][0]
        batch=[]
        for i in range(30):
            t=self.now-(30-i)*11000
            batch.append(([t,*row[1:],i%4,t-700,t+1],1.0))
        report=c.task_stats(batch,Fraction(30),False,0)
        self.assertEqual((report["checks"],report["error"],report["confidence"]),(4,0,"中"))
        for r,_ in batch:r[13]=self.now
        self.assertEqual(c.task_stats(batch,Fraction(30),False,0)["checks"],0)
        for r,_ in batch:r[11],r[13]=0,r[0]
        low=c.task_stats(batch,Fraction(30),False,0)
        self.assertEqual(low["confidence"],"低")
        self.assertEqual((low["conversations"],low["concentration"]),(1,30))
        self.assertEqual(c.task_stats(batch,Fraction(30),True,0)["checks"],0)
        for r,_ in batch[-10:]:r[9]=3
        self.assertIn("含子代理",c.mix_change([r for r,_ in batch]))
        self.assertFalse(c.task_row_valid([*batch[0][0][:-1],self.now+1],self.now))
        self.assertFalse(c.task_row_valid([*row,"name",self.now-20,self.now],self.now))

    def test_drift_requires_two_batches_and_cache_roundtrip(self):
        self.assertEqual(c.sustained_shift([1]*15+[4]*5,5),0)
        self.assertEqual(c.sustained_shift([1]*10+[2]*5+[3]*5,5),100)
        state,events=self.training(range(12),per=90)
        c.use_events(state,None,events)
        c.refresh_snapshot(lambda:state,None)
        cached=c.read_cache()
        self.assertEqual(state["history"]["diagnostics"],cached["history"]["diagnostics"])
        self.assertIsNotNone(c.forecast_stats(cached,META,272000)["error"])
        self.assertIsNone(c.forecast_stats(cached,META,500000)["error"])
        with self.assertRaises(ValueError):
            c.cached_sample(dict(state["history"],diagnostics=[[A,258400,-1,0]]),True)

    def completed_sample(self):
        state=self.calibrated()
        state["tasks"]=[[self.now-10+i,599 if i<3 else 600,A,258400,"high",1,3000,3000,270,
                         int(i>=3),200000000 if i>=3 else 0] for i in range(6)]
        return state

    def test_completed_turns_without_calls_keep_cache_deadline_and_plan_summary(self):
        import i18n
        self.addCleanup(i18n.set_language,i18n.language())
        state=dict(self.completed_sample(),profiles={},identity=self.login,
                   samples_at=self.now-c.CACHE_TTL+1)
        c.save_cache(state)
        for data in (state,c.read_cache()):
            self.assertEqual(data["tasks"],state["tasks"])
            self.assertEqual(c.next_expiry(data,loading=True),1)
            for lang,amount,warning in (("zh","剩余约 1,234 轮任务","请求样本不足"),
                                        ("en","1,234 tasks","Too few call samples")):
                i18n.set_language(lang)
                reports={}
                row=c.overview({A:META},PRICES,data,tasks=reports)[0][A]
                self.assertEqual(row[1:3],("—","—"))
                self.assertEqual(c.task_column(reports[A]),"1,234")
                period,summary=c.plan_summary(data,row,reports[A],split=True)
                self.assertIn("65%",period)
                self.assertIn(amount,summary)
                self.assertIn(warning,summary)
        self.now+=1
        self.assertTrue(c.expire_samples(state))
        self.assertFalse(state.get("tasks"))
        self.assertFalse(c.read_cache().get("tasks"))

    def test_new_task_scan_never_replaced_by_older_calls(self):
        old=dict(self.completed_sample(),identity=self.login)
        old["tasks"]=old["tasks"][:2]
        self.now+=2
        fresh=dict(self.completed_sample(),profiles={})
        result=c.merge_limits(fresh,old,self.login)
        self.assertEqual(result["tasks"],fresh["tasks"])
        self.assertFalse(result["profiles"])
        no_scan=dict(self.usage(samples=False),scope=old["scope"])
        self.assertEqual(c.merge_limits(no_scan,result,self.login)["tasks"],fresh["tasks"])
        empty=dict(no_scan)
        c.use_events(empty,old,[])
        merged=c.merge_limits(empty,old,self.login)
        self.assertFalse(merged.get("profiles") or merged.get("tasks"))

    def test_legacy_counts_respect_the_selected_trial_window(self):
        state=dict(self.completed_sample(),profiles={})
        trial=c.TrialInputs()
        trial.fixed=True
        for size in (272000,500000,800000):
            defaults=trial.values(state,META,size)
            fields=[defaults[i] for i in range(3)]+["1","","0","0"]
            totals={}
            counts,_=c.model_counts({A:META},A,PRICES,True,fields,state,["",""],totals,window=size)
            self.assertEqual((counts[A],totals[A]),("—","—"))
            if size==272000:
                self.assertEqual(c.model_counts({A:META},A,PRICES,True,fields,state,["",""])[0][A],"—")
            fields[0]="30"
            self.assertNotEqual(c.model_counts({A:META},A,PRICES,True,fields,state,["",""],window=size)[0][A],"—")

    def test_task_forecast_prices_entire_turn_with_recency_and_cache(self):
        from fractions import Fraction
        state=self.completed_sample()
        def calc(size=272000,effort=None,pool=Fraction(3)):
            return c.task_estimate(state,PRICES,META,size,effort,pool)
        # 3 short turns at .1, 3 long turns at .3 with .2 in linked calls.
        report=calc()
        self.assertEqual(report["counts"],(6,3,3))
        self.assertEqual(report["values"],("13","30","10"))
        self.assertIn("子代理",report["note"])
        self.assertEqual(calc(effort="high"),report)
        self.assertEqual(calc(effort="max")["values"],("—",)*3)
        self.assertEqual(calc(pool=0)["values"],("0",)*3)
        self.assertEqual(calc(pool=Fraction(1,100))["values"],("<1",)*3)
        self.assertLess(int(calc(800000)["values"][0]),13)
        self.assertTrue(calc(800000)["reference"])
        self.assertEqual(calc(800000)["values"][2],"9")
        state["tasks"]=state["tasks"][:4]
        self.assertEqual(calc()["values"][2],"—")
        state["tasks"]=state["tasks"][:2]
        self.assertEqual(calc()["values"],("—",)*3)

    def test_task_eligibility_cache_and_earliest_limit(self):
        state=self.completed_sample()
        state.update(identity=self.login,samples_at=self.now)
        c.save_cache(state)
        cached=c.read_cache()
        self.assertEqual(cached["tasks"],state["tasks"])
        self.assertNotIn("first",str(cached["tasks"]))
        def trial(data,readings=None,models=None):
            result={}
            c.overview(models or {A:META},PRICES,data,calibrations=readings,tasks=result)
            return result[A].get("values",("—",)*3)
        live=trial(cached)
        self.assertNotEqual(live[0],"—")
        for flag in ("blocked","signed_out","ambiguous","local_only","unverified"):
            self.assertEqual(trial(dict(cached,**{flag:True})),("—",)*3)
        self.assertEqual(trial(dict(cached,windows=[("每周",95,self.now-10)])),("—",)*3)
        multi=dict(cached,windows=[("每周",85,self.now+30),("5 小时",0,self.now+60)])
        self.assertEqual(trial(multi),("0",)*3)
        self.assertEqual(trial(dict(multi,windows=[("每周",85,self.now+30),("5 小时",10,self.now+60)])),("—",)*3)
        partial=c.merge_limits(dict(c.snapshot(None,{}),scope=cached["scope"]),cached,self.login)
        self.assertEqual(partial["tasks"],cached["tasks"])
        other=c.merge_limits(dict(c.snapshot("plus",{}),scope="b"*64),cached,self.login)
        self.assertFalse(other.get("tasks"))
        self.now+=86401
        self.assertTrue(c.expire_samples(cached))
        self.assertFalse(cached.get("tasks"))

    def test_task_estimates_independent_of_other_models_and_input_edits(self):
        state=self.completed_sample()
        def result(effort):
            output={}
            c.overview({A:META,B:dict(META,slug=B)},PRICES,state,efforts=effort,tasks=output)
            return output
        original=result({})
        self.assertTrue(original[B]["reference"])
        self.assertEqual(result({A:"medium"})[B],original[B])
        self.assertEqual(result({B:"high"})[A],original[A])
        self.assertIn("不足",result({B:"high"})[B]["note"])
        self.assertEqual(c.task_column(original[B])[0],"≈")

    def test_profile_and_calibration_scope(self):
        from switch_window import account_scope
        personal=account_scope("x","u")
        other=account_scope("x","v")
        self.assertNotEqual(personal,other)
        self.assertNotEqual(personal,account_scope("z","u"))
        self.assertFalse(account_scope(None,"u"))
        data=self.usage()
        data.update(scope=personal)
        reset=data["windows"][0][2]
        events=[]
        for i,(identity,plan,limit) in enumerate([(personal,"plus","codex"),(other,"prolite","codex"),
                                          (personal,"prolite","review"),(personal,None,"codex"),
                                          (None,"prolite","codex"),(personal,"prolite","codex")]):
            events.append((self.now-10+i,identity,plan,limit,i,A,258400,25840,25740,21000,100,
                           {"primary":{"window_minutes":10080,"resets_at":reset,"used_percent":3}}))
        with patch.object(c,"fit",return_value=None) as fit:
            c.history(data,events)
            self.assertEqual(len(fit.call_args.args[0]),1)
        self.assertEqual(data["profiles"][A,258400]["n"],1)
        data.update(scope=None)
        c.history(data,events)
        self.assertFalse(data["profiles"])

    def test_gap_only_uses_the_latest_complete_run(self):
        points=[(i*10+j,i,A,1000,900,10) for i in (0,1,2,3,4,5,6,10,11,12,13,14,15,16,19)
                for j in range(10)]
        result=c.fit(points,19,PRICES,"prolite")
        self.assertEqual((result["span"],result["n"]),(5,50))
        self.assertIsNone(c.fit([row for row in points if row[1] in (0,1,3,4,5,10,11,15,16,19)],
                                19,PRICES,"prolite"))
        self.assertIsNone(c.fit(points,100,PRICES,"prolite"))

    def test_fresh_balance_arrives_before_slow_history_and_invalidates_old_account(self):
        from threading import Event
        prior=c.refresh_snapshot(self.calibrated,None)
        new=dict(self.usage(96,False),scope="b"*64)
        arrived,finished=Event(),Event()
        visible=[]
        def delayed():
            arrived.wait(.5)
            finished.set()
            return []
        def display(state):
            visible.append((state,finished.is_set()))
            arrived.set()
        with patch.object(c,"read_quota",return_value=new),patch.object(c,"usage_events",delayed):
            result=c.refresh_snapshot(c.fetch_limits,prior,display)
        self.assertTrue(visible,"Balance should not wait for the file scan")
        preview,too_late=visible[0]
        self.assertFalse(too_late)
        self.assertEqual(preview["windows"],new["windows"])
        self.assertTrue(preview["pending"])
        self.assertFalse(preview.get("profiles") or preview.get("history"))
        self.assertIn("本机",c.details(preview))
        reports={}
        c.overview({A:META},PRICES,preview,tasks=reports)
        self.assertIn("读取",reports[A]["note"])
        self.assertNotIn("手动校准",reports[A]["note"])
        self.assertFalse(result.get("pending"))
        self.assertEqual(result["scope"],new["scope"])
        self.assertEqual(c.read_cache()["windows"],new["windows"])

    def test_local_snapshot_precedes_server_and_no_raw_ids(self):
        import os
        from threading import Event
        marker=c.codex_home()/"auth.json"
        marker.touch()
        os.utime(marker,(self.now-30,self.now-30))
        scope="a"*64
        event=(self.now-2,scope,"prolite","codex",1,A,258400,25840,25740,21000,100,{})
        loaded=Event()
        def online():
            loaded.wait(2)
            return dict(self.usage(53,False),scope=scope)
        partial=[]
        def display(snapshot):
            partial.append(snapshot)
            loaded.set()
        with patch.object(c,"read_quota",online),patch.object(c,"usage_events",return_value=[event]):
            state=c.refresh_snapshot(c.fetch_limits,None,display)
        self.assertTrue(loaded.is_set())
        self.assertTrue(partial[0]["pending"])
        self.assertTrue(partial[0]["local_only"])
        self.assertFalse(partial[0]["windows"])
        self.assertEqual(state["windows"][0][1],53)
        self.assertFalse(state.get("local_only"))
        self.assertEqual(c.read_cache()["profiles"][A,258400]["n"],1)
        changed=c.snapshot(None,{})
        c.use_events(changed,None,[event,(self.now-1,"b"*64,*event[2:])])
        self.assertFalse(changed.get("profiles"))
        stale=c.snapshot(None,{})
        c.use_events(stale,None,[(self.now-40,*event[1:])])
        self.assertFalse(stale.get("profiles"))

    def test_signed_out_never_reuses_active_cache(self):
        prior=c.refresh_snapshot(self.usage,None)
        self.now+=5
        out=c.refresh_snapshot(lambda:dict(c.snapshot(None,{}),signed_out=True),prior)
        self.assertFalse(out["windows"] or out["profiles"])
        self.assertIsNone(c.read_cache())

    def test_bad_history_does_not_hide_limits(self):
        with patch.object(c,"read_quota",return_value=dict(self.usage(0,False),scope="b"*64)), \
             patch.object(c,"usage_events",return_value=[]),patch.object(c,"history",side_effect=ValueError):
            state=c.refresh_snapshot(c.fetch_limits,None)
        self.assertTrue(state["blocked"])
        self.assertTrue(c.read_cache()["blocked"])

    def test_late_worker_cannot_reuse_another_login(self):
        state=c.refresh_snapshot(self.usage,None)
        self.login="B"
        result=c.refresh_snapshot(lambda:1/0,state)
        self.assertFalse(result.get("windows"))
        self.assertFalse(result.get("profiles"))
        self.assertIsNone(c.read_cache())


if __name__=="__main__":
    unittest.main()
