import unittest
import numpy as np
import pandas as pd
import cc_weekend_research as m

class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.ss=m.sessions('2026-12-28','2026-12-31')
        grids=[m.session_grid(s) for s in self.ss]
        idx=grids[0].append(grids[1:]);self.raw=pd.DataFrame({'Open':100.,'High':100.1,'Low':99.9,'Close':100.,'Volume':1000.},index=idx)
        self.b,_=m.regular(self.raw,self.ss)
        self.t=grids[0][4];self.dates=sorted(set(self.b.session));self.bars={s:self.b.copy() for s in ['SPY','QQQ','NVDA','AVGO','SOXX']}
        self.c={'sym':'NVDA','strategy':'S1','side':'LONG','at':self.t,'session':self.dates[0],'ref':100.,'atr':2.,'stop':98.,'target':106.}
        self.flags={(s,t):False for s in m.INDEX for t in idx};self.gaps={(s,d):False for s in self.bars for d in self.dates};self.opening={(s,t):(99.,99.) for s in self.bars for t in idx}
    def run_sim(self,c=None,delay=0,guard=True,events=()):
        return m.simulate([self.c] if c is None else c,self.bars,{},self.dates,delay,guard,5,self.flags,self.gaps,events,self.opening)
    def test_roster(self):self.assertEqual(len(m.POOL),41);self.assertNotIn('VRT',m.POOL);self.assertEqual(len(m.ACTIVE),27)
    def test_holiday(self):self.assertEqual(str(m.sessions('2027-01-01','2027-01-04')[0].date()),'2027-01-04')
    def test_bad_ohlc(self):
        bad=self.raw.copy();bad.iloc[0,3]=120
        with self.assertRaises(ValueError):m.validate_bars(bad)
    def test_incomplete_session(self):
        b,missing=m.regular(self.raw.drop(self.raw.index[30]),self.ss)
        self.assertEqual(missing,[self.dates[1]]);self.assertNotIn(self.dates[1],set(b.session))
    def test_gap_stop(self):
        p={'stop':98,'target':106,'side':'LONG'};r=pd.Series({'Open':95,'High':99,'Low':94})
        self.assertEqual(m.exit_on_bar(p,r,5),(95.,'STOP_GAP'))
    def test_short_gap(self):
        p={'stop':102,'target':94,'side':'SHORT'};r=pd.Series({'Open':104,'High':105,'Low':99})
        self.assertEqual(m.exit_on_bar(p,r,5),(104.,'STOP_GAP'))
    def test_same_bar_stop_priority(self):
        p={'stop':98,'target':106,'side':'LONG'};r=pd.Series({'Open':100,'High':107,'Low':97})
        self.assertEqual(m.exit_on_bar(p,r,5),(98,'STOP'))
    def test_entry_then_target_before_later_stop(self):
        self.bars['NVDA'].loc[self.t,'High']=107
        self.bars['NVDA'].loc[self.t+m.MIN15,'Low']=90
        r=self.run_sim();self.assertEqual(r['n'],1);self.assertEqual(r['trades'][0]['reason'],'TARGET')
    def test_pre_entry_low_ignored(self):
        self.bars['NVDA'].loc[self.t-m.MIN15,'Low']=90
        self.bars['NVDA'].loc[self.t+m.MIN15,'High']=107
        r=self.run_sim();self.assertEqual(r['trades'][0]['reason'],'TARGET')
    def test_opening_lock(self):
        c={**self.c,'at':self.b.index[0]};r=self.run_sim([c]);self.assertEqual(r['n'],0);self.assertEqual(r['skipped']['opening_lock'],1)
    def test_market_shock(self):
        self.flags[('QQQ',self.t)]=True;r=self.run_sim();self.assertEqual(r['n'],0);self.assertEqual(self.run_sim(guard=False)['n'],1)
    def test_event_lock(self):self.assertEqual(self.run_sim(events=[(self.t-m.MIN15,self.t+m.MIN15)])['n'],0)
    def test_opening_reversal(self):
        self.opening[('NVDA',self.t)]=(101.,99.);self.assertEqual(self.run_sim()['skipped']['opening_reversal_or_unknown'],1)
    def test_delayed_bad_price(self):
        self.bars['NVDA'].loc[self.t+4*m.MIN15,'Open']=103
        self.assertEqual(self.run_sim(delay=60)['n'],0)
    def test_group_conflict(self):
        c={**self.c,'sym':'AVGO'};r=self.run_sim([self.c,c]);self.assertEqual(r['n'],1)
    def test_no_fake_close_on_missing_bar(self):
        self.bars['NVDA']=self.bars['NVDA'].drop(self.t+m.MIN15);r=self.run_sim();self.assertTrue(r['halted']);self.assertEqual(r['unresolved'],1)
    def test_cost_monotonic(self):self.assertGreater(m.risk_quality(100,98,106,'LONG',5)[1],m.risk_quality(100,98,106,'LONG',30)[1])
    def test_rr_floor_experiment(self):
        c={**self.c,'target':103.6}
        args=([c],self.bars,{},self.dates,0,False,5,self.flags,self.gaps,[],self.opening)
        self.assertEqual(m.simulate(*args)['n'],0)
        self.assertEqual(m.simulate(*args,rr_floor=1.5)['n'],1)
    def test_shock_half(self):
        args=([self.c],self.bars,{},self.dates,0,False,5,self.flags,self.gaps,[],self.opening)
        normal=m.simulate(*args,guard_policy='SHOCK_HALF')['trades'][0]['qty']
        self.flags[('QQQ',self.t)]=True
        reduced=m.simulate(*args,guard_policy='SHOCK_HALF')['trades'][0]['qty']
        self.assertLess(reduced,normal)
    def test_vwap_only_does_not_block_shock(self):
        self.flags[('QQQ',self.t)]=True
        args=([self.c],self.bars,{},self.dates,0,False,5,self.flags,self.gaps,[],self.opening)
        self.assertEqual(m.simulate(*args,guard_policy='VWAP_ONLY')['n'],1)
    def test_unknown_guard_data_blocks_half(self):
        del self.flags[('QQQ',self.t)]
        args=([self.c],self.bars,{},self.dates,0,False,5,self.flags,self.gaps,[],self.opening)
        self.assertEqual(m.simulate(*args,guard_policy='SHOCK_HALF')['skipped']['unknown_guard_data'],1)
    def test_features(self):
        ss=m.sessions('2026-01-02','2026-04-30'); gs=[m.session_grid(s) for s in ss];idx=gs[0].append(gs[1:]);v=100+np.arange(len(idx))*.01+np.sin(np.arange(len(idx))/8)*.2
        raw=pd.DataFrame({'Open':v,'High':v+.3,'Low':v-.3,'Close':v+.05,'Volume':1000.},index=idx)
        b,_=m.regular(raw,ss);d,h=m.features(b);self.assertEqual(len(d),len(ss));self.assertTrue(h.index.is_monotonic_increasing);self.assertTrue(np.isfinite(h.MOM.iloc[-1]));self.assertEqual(m.last_daily(d,d.index[-1]).name,d.index[-2]);self.assertIsInstance(m.candidate_rows({'NVDA':(d,h)}),list)
        flags,gaps,opening=m.guard_flags({s:b for s in m.INDEX},{s:(d,h) for s in m.INDEX});self.assertTrue(flags);self.assertTrue(opening)

class MTFTests(unittest.TestCase):
    setUp=ResearchTests.setUp
    run_sim=ResearchTests.run_sim
    def setup_mtf(self):
        self.setUp(); d,h=m.features(self.b); return m.mtf_features(self.b,d,h)
    def test_v03_session_anchored(self):
        mt=self.setup_mtf(); first=self.ss[0];op=m.CAL.session_open(first);cl=m.CAL.session_close(first)
        self.assertEqual(list(mt['4H'].index[:2]),[op+pd.Timedelta(hours=4),cl]);self.assertIsNone(m.asof_row(mt['4H'],op+pd.Timedelta(hours=3)))
        self.assertEqual(mt['D'].index[0],cl);self.assertEqual(mt['15m'].index[0],op+m.MIN15)
    def test_v03_closed_week(self):
        mt=self.setup_mtf();self.assertEqual(len(mt['W']),1);end=m.CAL.session_close(self.ss[-1]);self.assertEqual(mt['W'].index[0],end);self.assertIsNone(m.asof_row(mt['W'],end-m.MIN15))
    def test_v03_matched_t0(self):
        mt=self.setup_mtf();self.bars['NVDA'].loc[self.t,'High']=107
        original=self.run_sim()['trades'][0]
        x=m.matched_exit(original,self.bars['NVDA'],mt,self.dates,'T0_FIXED',5,98,106)
        self.assertAlmostEqual(x['net_r'],original['net_r']);self.assertEqual(x['reason'],'TARGET')
    def test_v03_dynamic_target_not_cap(self):
        mt=self.setup_mtf();self.bars['NVDA'].loc[self.t,'High']=107
        original=self.run_sim()['trades'][0];x=m.matched_exit(original,self.bars['NVDA'],mt,self.dates,'T3_H4_P1',5,98,106)
        self.assertNotEqual(x['reason'],'TARGET');self.assertGreater(pd.Timestamp(x['exit_at']),pd.Timestamp(original['exit_at']))
    def test_v03_missing_bar_unresolved(self):
        mt=self.setup_mtf();original=self.run_sim()['trades'][0]
        self.assertIsNone(m.matched_exit(original,self.bars['NVDA'].drop(self.t+m.MIN15),mt,self.dates,'T3_H4_P1',5,98,106))
    def test_v03_overnight_flip(self):
        mt=self.setup_mtf();end=m.CAL.session_close(self.ss[0]);nxt=m.CAL.session_open(self.ss[1]);mt['4H'].loc[end,'SAR_FLIP_DOWN']=True
        self.assertTrue(m.exit_signal('T2_H4_SAR','LONG',mt,nxt,self.t,end-m.MIN15));self.assertFalse(m.exit_signal('T2_H4_SAR','LONG',mt,nxt,self.t,end))
    def test_v03_no_future_signal(self):
        mt=self.setup_mtf();end=m.CAL.session_open(self.ss[0])+pd.Timedelta(hours=4);mt['4H'].loc[end,'SAR_FLIP_DOWN']=True
        self.assertFalse(m.exit_signal('T2_H4_SAR','LONG',mt,end-m.MIN15,self.t));self.assertTrue(m.exit_signal('T2_H4_SAR','LONG',mt,end,self.t,end-m.MIN15))

class V04Tests(unittest.TestCase):
    setUp=ResearchTests.setUp
    def dynamic(self,delay):
        end=self.t+4*m.MIN15
        hour=pd.DataFrame({'SAR_FLIP_DOWN':[False,True],'SAR_FLIP_UP':[False,False]},index=[self.t,end])
        frames={'NVDA':(None,hour)}
        return m.simulate([self.c],self.bars,frames,self.dates,0,False,5,self.flags,self.gaps,[],self.opening,exit_policy='T1_H1_SAR',exit_delay=delay)
    def test_v04_dynamic_exit_and_delay(self):
        for delay in (0,15,60):
            r=self.dynamic(delay);self.assertEqual(r['n'],1);t=r['trades'][0];self.assertEqual(t['reason'],'SIGNAL_EXIT');self.assertEqual(pd.Timestamp(t['exit_at']),self.t+4*m.MIN15+pd.Timedelta(minutes=delay))
    def test_v04_stop_before_delayed_exit(self):
        self.bars['NVDA'].loc[self.t+5*m.MIN15,'Low']=97
        self.assertEqual(self.dynamic(60)['trades'][0]['reason'],'STOP')
    def test_v04_target_not_cap_dynamic(self):
        self.bars['NVDA'].loc[self.t,'High']=107
        self.assertEqual(self.dynamic(0)['trades'][0]['reason'],'SIGNAL_EXIT')
    def opening_fixture(self):
        ss=m.sessions('2026-09-01','2026-10-15');ds=[str(s.date()) for s in ss]; data={}
        for s in ss:
            ix=pd.date_range(m.CAL.session_open(s),m.CAL.session_close(s),freq='5min',inclusive='left');data[str(s.date())]=pd.DataFrame({'Open':100.,'High':100.2,'Low':99.8,'Close':100.,'Volume':1000.},index=ix)
        return ds,data
    def test_v04_opening_no_future_volume(self):
        ds,d=self.opening_fixture(); b=d[ds[-1]];t=b.index[0];b.loc[t,['Open','High','Low','Close','Volume']]=[102.,103.,101.9,102.95,4000.]
        c=m.opening_candidates(d,ds,5);self.assertEqual(len(c),1);self.assertEqual(c[0]['at'],t+m.MIN5);self.assertEqual(c[0]['strategy'],'OPEN_CONT')
        b.loc[b.index[1],'Volume']=1e8;self.assertEqual(c,m.opening_candidates(d,ds,5))
    def test_v04_opening_reversal(self):
        ds,d=self.opening_fixture();b=d[ds[-1]];b.iloc[0]=[97.,99.,96.9,98.9,4000.]
        c=m.opening_candidates(d,ds,5);self.assertEqual(c[0]['strategy'],'OPEN_REV')
    def test_v04_opening_exits_same_day(self):
        ds,d=self.opening_fixture();b=d[ds[-1]];t=b.index[1];c={'sym':'NVDA','session':ds[-1],'at':t,'ref':100.,'stop':99.,'target':103.,'risk':1.,'rvol':3.,'strategy':'OPEN_CONT'}
        r=m.opening_replay([c],{'NVDA':d},ds[-1:],0,5);self.assertEqual(r['n'],1);self.assertEqual(r['trades'][0]['reason'],'EOD');self.assertEqual(pd.Timestamp(r['trades'][0]['exit_at']),b.index[-1]+m.MIN5)
    def test_v04_opening_same_bar_stop_first(self):
        ds,d=self.opening_fixture();b=d[ds[-1]];t=b.index[1];c={'sym':'NVDA','session':ds[-1],'at':t,'ref':100.,'stop':99.,'target':103.,'risk':1.,'rvol':3.,'strategy':'OPEN_CONT'};b.loc[t,['Low','High']]=[98.,104.]
        r=m.opening_replay([c],{'NVDA':d},ds[-1:],0,5);self.assertEqual(r['trades'][0]['reason'],'STOP')
    def test_v04_opening_missing_bar_not_imputed(self):
        ds,d=self.opening_fixture();b=d[ds[-1]];ss=m.sessions(ds[-1],ds[-1]);self.assertFalse(m.opening_sessions(b.drop(b.index[2]),ss))

class V05Tests(unittest.TestCase):
    setUp=ResearchTests.setUp
    def test_new_tickers(self):
        self.assertEqual(m.new_symbols('NVDA, xyz XYZ, Ab-C'),['XYZ','AB-C'])
        for bad in ('../../foo','A;B',','.join('X'+str(x) for x in range(11))):
            with self.assertRaises(ValueError):m.new_symbols(bad)
    def fixture_mtf(self):
        t=self.t
        row={'MOM':1.,'P1_DIR':1,'SAR_DIR':1,'MOM_STATE':'BULL_STRONG'}
        return {k:pd.DataFrame([row],index=[t]) for k in ('W','D','4H','1H','15m')}
    def test_mtf_no_future(self):
        mt=self.fixture_mtf();mt['W'].index=[self.t+m.MIN15]
        self.assertEqual(m.mtf_entry_check(self.c,self.t,mt),(False,'mtf_warmup'))
    def test_mtf_rebound_allows_bear_week(self):
        mt=self.fixture_mtf();mt['W'].iloc[0]=[-1.,-1,-1,'BEAR_STRONG'];mt['D'].iloc[0]=[-1.,-1,-1,'BEAR_WEAK'];mt['4H'].iloc[0]=[-1.,-1,-1,'BEAR_WEAK']
        self.assertFalse(m.mtf_entry_check(self.c,self.t,mt)[0]);self.assertTrue(m.mtf_entry_check({**self.c,'strategy':'S2'},self.t,mt)[0])
    def test_mtf_h1_reversal(self):
        mt=self.fixture_mtf();mt['1H'].loc[self.t,'SAR_DIR']=-1
        self.assertEqual(m.mtf_entry_check(self.c,self.t,mt),(False,'mtf_hour_reversed'))
    def test_pre_risk_no_unknown_hard_block(self):
        self.assertEqual(m.extra_gate('PRE_HALF',{},{})(self.c,self.t,100),(1.,'pre_unknown_observe'))
    def test_pre_risk_half(self):
        s={'adequate':True,'atr':2.,'last':103.,'prior_close':100.,'high':104.,'low':100.}
        self.assertEqual(m.premarket_risk(self.c,104.,s),'EXTENDED');self.assertEqual(m.premarket_risk(self.c,101.,s),'NORMAL')
        self.assertEqual(m.extra_gate('PRE_HALF',{}, {'NVDA':{self.c['session']:s}})(self.c,self.t,104.),(.5,'pre_extended_half'))
    def test_snapshot_excludes_future(self):
        ss=m.sessions('2026-01-02','2026-06-30');days=[str(s.date()) for s in ss]
        day=pd.DataFrame({'Close':100.,'ATR':2.},index=days);pieces=[]
        for ds in days:
            lo,cut,op=m.pre_bounds(ds);idx=pd.date_range(lo,cut,freq='15min',inclusive='left');pieces.append(pd.DataFrame({'Open':100.,'High':104.,'Low':99.,'Close':103.,'Volume':10000.},index=idx))
        raw=pd.concat(pieces);out=m.premarket_snapshots(raw,day,ss);ds=days[-1];self.assertTrue(out[ds]['adequate']);lo,cut,op=m.pre_bounds(ds)
        raw.loc[cut]=[999.,999.,999.,999.,1e10]
        self.assertEqual(m.premarket_snapshots(raw,day,ss)[ds],out[ds])
    def test_additional_gate_scale(self):
        self.bars['NVDA'].loc[self.t,'High']=107
        x=m.simulate([self.c],self.bars,{},self.dates,0,False,5,self.flags,self.gaps,[],self.opening)
        y=m.simulate([self.c],self.bars,{},self.dates,0,False,5,self.flags,self.gaps,[],self.opening,additional_gate=lambda c,t,x:(.5,'half'))
        self.assertGreater(x['trades'][0]['qty'],y['trades'][0]['qty']);self.assertEqual(y['skipped']['half'],1)
    def test_archive_timestamp_units(self):
        import zipfile,io
        x=io.BytesIO()
        with zipfile.ZipFile(x,'w') as z:z.writestr('bars.csv','1735688700000,1,2,1,1,3\n1735689600000000,1,2,1,1,3\n')
        d=m.archive_frame(x.getvalue());self.assertEqual(d.index[1]-d.index[0],m.MIN15)
    def test_crypto_pivot_no_future(self):
        idx=pd.date_range('2026-01-01',periods=600,freq='15min',tz='UTC');c=1+np.sin(np.arange(600)/15)*.1
        d=pd.DataFrame({'Open':c,'High':c+.01,'Low':c-.01,'Close':c,'Volume':100.},index=idx)
        full,_=m.crypto_features(d);part,_=m.crypto_features(d.iloc[:500]);pd.testing.assert_series_equal(full.DIV.iloc[:500],part.DIV);pd.testing.assert_series_equal(full.HIDDEN_DIV.iloc[:500],part.HIDDEN_DIV)
    def test_15m_replay_interval(self):
        b={s:g for s,g in self.b.groupby('session')};c={**self.c,'risk':2.,'rvol':3.}
        r=m.opening_replay([c],{'NVDA':b},self.dates,0,5,step=m.MIN15)
        self.assertEqual(r['n'],1);self.assertEqual(pd.Timestamp(r['trades'][0]['exit_at']),m.CAL.session_close(pd.Timestamp(self.dates[0])))

if __name__=='__main__':unittest.main(verbosity=2)
