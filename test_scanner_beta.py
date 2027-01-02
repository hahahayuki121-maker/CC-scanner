import unittest, tempfile, os, json
from pathlib import Path
from unittest.mock import patch, Mock
import pandas as pd
import numpy as np
import scanner as m

class BetaTests(unittest.TestCase):
    def setUp(self):
        self.s=m.initial();self.p=self.s['portfolios']['VWAP_BASE'];self.ss=m.r.sessions('2026-12-28','2026-12-31');self.g=m.r.session_grid(self.ss[0]);self.t=self.g[5];self.ds=str(self.ss[0].date());self.raw=pd.DataFrame({'Open':100.,'High':101.,'Low':99.,'Close':100.,'Volume':100000.},index=self.g);self.raw['session']=self.ds;self.raw['slot']=np.arange(len(self.g));self.bars={x:self.raw.copy() for x in ('NVDA','AVGO','AEP','SPY','QQQ','SOXX')};self.c={'sym':'NVDA','side':'LONG','strategy':'S1','at':m.stamp(self.t-pd.Timedelta(minutes=30)),'due':m.stamp(self.t),'session':self.ds,'ref':100.,'atr':2.,'stop':98.,'target':107.};self.opening={(s,self.t):(99.,99.) for s in self.bars};self.flags={(s,self.t):False for s in m.r.INDEX};self.gaps={(s,self.ds):False for s in self.bars}
    def step(self,t=None,name='VWAP_BASE'):
        m.process_bar(self.s,name,self.s['portfolios'][name],t or self.t,self.bars,{}, {},self.flags,self.gaps,self.opening,self.t+pd.Timedelta(minutes=20))
    def pos(self,sym='NVDA',id='x'):
        return {**self.c,'sym':sym,'id':id,'qty':5,'risk':2.,'entry':100.,'entry_at':m.stamp(self.t-m.STEP),'entry_session':self.ds,'anchor_at':m.stamp(self.t-m.STEP),'anchor_close':100.}
    def test_roster(self):self.assertEqual(len(m.r.POOL),41);self.assertNotIn('VRT',m.r.POOL)
    def test_watch_persist_and_dedupe(self):
        w={'extras':{}};self.assertEqual(m.add_watch(w,'NET,NET,AMZN,NVDA',self.t),['NET','AMZN']);a=w['extras']['NET']['added_at'];m.add_watch(w,'NET',self.t+m.STEP);self.assertEqual(w['extras']['NET']['added_at'],a)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'state.json';m.write(p,w);self.assertEqual(m.load(p),w)
    def test_watch_invalid(self):
        with self.assertRaises(ValueError):m.add_watch({'extras':{}},'bad/asset',self.t)
    def test_state_version(self):
        with self.assertRaises(ValueError):m.check_state({})
    def test_no_future_bar(self):
        b,miss=m.regular_live(self.raw[m.r.COLS],self.ss[:1],self.g[6]);self.assertEqual(len(b),6);self.assertEqual(miss,[])
    def test_gap_session(self):
        with self.assertRaises(ValueError):m.regular_live(self.raw[m.r.COLS].drop(self.g[1]),self.ss[:1],self.g[6])
    def test_pending_future_only(self):
        self.p['pending']['x']={**self.c,'due':m.stamp(self.t+m.STEP)};self.step();self.assertEqual(self.p['positions'],{});self.assertIn('x',self.p['pending'])
    def test_fill(self):
        self.p['pending']['x']=self.c;self.step();self.assertIn('NVDA',self.p['positions']);self.assertEqual(self.p['positions']['NVDA']['entry_at'],m.stamp(self.t))
    def test_expired(self):
        self.p['pending']['x']={**self.c,'at':m.stamp(self.t-pd.Timedelta(minutes=75))};self.step();self.assertFalse(self.p['positions']);self.assertEqual(self.p['skips']['expired'],1)
    def test_rr_recheck(self):
        self.p['pending']['x']={**self.c,'target':101.};self.step();self.assertEqual(self.p['skips']['net_rr'],1)
    def test_group_conflict(self):
        self.p['positions']['AVGO']=self.pos('AVGO');self.p['pending']['x']=self.c;self.step();self.assertNotIn('NVDA',self.p['positions'])
    def test_no_intrabar_future_cash_release(self):
        self.p['positions']['AVGO']=self.pos('AVGO');self.p['positions']['AEP']=self.pos('AEP','y');self.bars['AVGO'].loc[self.t,'Low']=97.;self.p['pending']['x']=self.c;self.step();self.assertNotIn('NVDA',self.p['positions']);self.assertNotIn('AVGO',self.p['positions']);self.assertEqual(self.p['trades'][0]['reason'],'STANDING_STOP_MODEL')
    def test_same_bar_stop(self):
        self.bars['NVDA'].loc[self.t,'Low']=97.;self.p['pending']['x']=self.c;self.step();self.assertEqual(self.p['trades'][0]['reason'],'STANDING_STOP_MODEL');self.assertLess(self.p['trades'][0]['net_r'],0)
    def test_gap_stop(self):
        self.p['positions']['NVDA']=self.pos();self.bars['NVDA'].loc[self.t,'Open']=95.;self.step();self.assertEqual(self.p['trades'][0]['exit'],95.)
    def test_missing_freeze(self):
        self.p['positions']['NVDA']=self.pos();self.bars['NVDA']=self.bars['NVDA'].drop(self.t);self.step();self.assertEqual(self.p['positions']['NVDA']['frozen'],'DATA_GAP');self.assertFalse(self.p['trades'])
    def test_sar_only_after_due(self):
        self.p['positions']['NVDA']={**self.pos(),'exit_due':m.stamp(self.t+m.STEP)};self.step();self.assertIn('NVDA',self.p['positions']);self.step(self.t+m.STEP);self.assertEqual(self.p['trades'][0]['reason'],'SAR_OBSERVED_EXIT')
    def test_split_revision_freeze(self):
        self.p['positions']['NVDA']=self.pos();self.bars['NVDA'].loc[self.t-m.STEP,'Close']=50.;m.audit_anchors(self.s,self.bars,self.t);self.assertEqual(self.p['positions']['NVDA']['frozen'],'REVISED_OR_SPLIT')
    def test_guarded_reject_unknown(self):
        p=self.s['portfolios']['GUARDED_BASE'];p['pending']['x']=self.c;self.flags={};self.step(name='GUARDED_BASE');self.assertEqual(p['skips']['unknown_guard_data'],1)
    def test_enqueue_stale(self):
        with patch.object(m,'context',return_value='ctx'):
            m.enqueue(self.s,self.c,{'NVDA':{}},self.t+pd.Timedelta(minutes=45),self.t)
        self.assertFalse(self.p['pending']);self.assertTrue(self.s['outbox'])
    def test_enqueue_new_observe_only(self):
        with patch.object(m,'context',return_value='ctx'):
            m.enqueue(self.s,{**self.c,'sym':'NET'}, {'NET':{}},self.t,self.t)
        self.assertFalse(self.p['pending'])
    def test_enqueue_future(self):
        with patch.object(m,'context',return_value='ctx'):
            m.enqueue(self.s,self.c,{'NVDA':{}},self.t,self.t)
        self.assertTrue(self.p['pending']);self.assertGreater(m.ts(next(iter(self.p['pending'].values()))['due']),self.t)
    def test_duplicate_outbox(self):
        m.emit(self.s,'x','abc',self.t);m.emit(self.s,'x','def',self.t);self.assertEqual(self.s['outbox']['x']['text'],'abc')
    def test_delivery_failure_retained(self):
        m.emit(self.s,'x','abc',self.t)
        with patch.dict(os.environ,{'TG_TOKEN':'test','TG_CHAT_ID':'test'}),patch.object(m.requests,'post',side_effect=RuntimeError('network')):
            self.assertEqual(m.deliver(self.s),1)
        self.assertIn('x',self.s['outbox'])
    def test_delivery_success(self):
        m.emit(self.s,'x','abc',self.t);response=Mock(ok=True);response.json.return_value={'ok':True}
        with patch.dict(os.environ,{'TG_TOKEN':'test','TG_CHAT_ID':'test'}),patch.object(m.requests,'post',return_value=response),patch.object(m,'write'),patch.object(m.time,'sleep'):
            self.assertEqual(m.deliver(self.s),0)
        self.assertIn('x',self.s['delivered']);self.assertNotIn('x',self.s['outbox'])
    def test_weekly_once(self):
        m.weekly(self.s,self.t);m.weekly(self.s,self.t+m.STEP);self.assertEqual(len(self.s['outbox']),1)
    def test_partial_higher_tf_no_lookahead(self):
        ss=m.r.sessions('2026-01-02','2026-04-01');g=[m.r.session_grid(x) for x in ss];idx=g[0].append(g[1:]);cut=g[-1][5];idx=idx[idx+m.STEP<=cut];v=100+np.arange(len(idx))*.01
        raw=pd.DataFrame({'Open':v,'High':v+.2,'Low':v-.2,'Close':v,'Volume':100000.},index=idx);b,_=m.regular_live(raw,ss,cut);(d,h),mt=m.live_features(b,cut)
        self.assertNotIn(str(ss[-1].date()),d.index);self.assertEqual(h.index[-1],g[-1][4]);self.assertLess(mt['4H'].index[-1],g[-1][0]);self.assertEqual(mt['15m'].index[-1],cut)
    def test_batch_independent_pagination(self):
        def response(bars,token=None):
            z=Mock(ok=True,status_code=200);z.json.return_value={'bars':bars,'next_page_token':token};return z
        def bar(t):return {'t':m.stamp(t),'o':100,'h':101,'l':99,'c':100,'v':100}
        calls=[]
        def fake(url,**kw):
            calls.append((url,kw['params'].get('page_token')))
            if '/AEP/' in url:return response([])
            if kw['params'].get('page_token'):return response([bar(self.g[1])])
            return response([bar(self.g[0])],'page2')
        with patch.dict(os.environ,{'ALPACA_KEY':'test','ALPACA_SECRET':'test'}),patch.object(m.r,'paced_get',side_effect=fake):
            got,err=m.fetch_batch(['NVDA','AEP','AVGO'],self.g[0],self.g[2]);self.assertEqual(set(got),{'NVDA','AVGO'});self.assertIn('AEP',err);self.assertEqual(len(got['NVDA']),2);self.assertEqual(len(calls),5)
    def test_batch_failure_isolated(self):
        raw=self.raw[m.r.COLS]
        with patch.object(m,'headers',return_value={}),patch.object(m.r,'fetch_alpaca',side_effect=[ValueError('pagination limit'),raw]):
            got,err=m.fetch_batch(['NVDA','AEP'],self.g[0],self.g[2]);self.assertEqual(set(got),{'AEP'});self.assertEqual(len(got['AEP']),2);self.assertEqual(err,{'NVDA':'pagination limit'})
    def test_beta1_state_migration(self):
        self.s['version']='10.0-beta.1';self.s['seen']['keep']='date';self.p['positions']['NVDA']=self.pos();self.p['trades'].append({'pnl':1});self.s['cursor']=m.stamp(self.t)
        old=json.loads(json.dumps(self.s));m.check_state(self.s);old['version']=m.VERSION;self.assertEqual(self.s,old)
    def test_missing_index_no_new_fill(self):
        self.p['pending']['x']=self.c;self.bars['QQQ']=self.bars['QQQ'].drop(self.t);self.step();self.assertFalse(self.p['positions']);self.assertEqual(self.p['skips']['missing_market_index_bar'],1)
    def test_public_json_serializable(self):
        self.p['pending']['x']=self.c;self.step();json.dumps(self.s,allow_nan=False)

if __name__=='__main__':unittest.main()
