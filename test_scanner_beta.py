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
        self.assertFalse(self.p['pending']);self.assertFalse(self.s['outbox']);self.assertIn('NVDA',self.s['notice_watch'])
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


class Beta3Tests(unittest.TestCase):
    def setUp(self):
        self.t=pd.Timestamp('2027-01-02T09:30:00Z');self.s=m.initial();self.w={'extras':{}};self.g=m.expected_grid(m.r.sessions('2026-12-20',self.t),self.t);self.latest=self.g[-1]
    def make_tf(self,unknown=None):
        ix=pd.DatetimeIndex([self.latest+m.STEP]);df=pd.DataFrame({'MOM':[1.],'P1_DIR':[1],'SAR_DIR':[1],'MOM_STATE':['BULL_STRONG']},index=ix)
        return {k:df.copy() if k!=unknown else df.iloc[:0] for k in m.TF}
    def make_inputs(self):
        ix=pd.date_range('2026-01-01',periods=60);d=pd.DataFrame({'Open':100.,'High':110.,'Low':95.,'Close':100.,'ATR':4.,'Volume':1e6,'MA20':100.,'MA50':99.,'P1':95.,'SAR':98.,'RSI':50.},index=ix)
        h=d.copy();b=pd.DataFrame({'Close':[105.]},index=pd.DatetimeIndex([self.latest]));return (d,h),b
    def make_diag(self,unknown=None):
        f,b=self.make_inputs();return m.diagnostic('MU',f,self.make_tf(unknown),b,self.t,{},[],self.latest,True)
    def test_beta2_migration_keeps_ledger(self):
        self.s['version']='10.0-beta.2';self.s['portfolios']['VWAP_BASE']['trades']=[{'net_r':1.}];self.s['seen']={'old':'x'};self.s['reviews']={'NET':{'status':'OBSERVE_ONLY'}};old=json.loads(json.dumps(self.s));m.check_state(self.s);old['version']=m.VERSION;self.assertEqual(self.s,old)
    def test_tf_warmup(self):
        z=self.make_diag('W');self.assertEqual(z['status'],'暖機不足');self.assertFalse(z['ready']);self.assertFalse(z['tf']['W']['ready']);self.assertTrue(z['tf']['D']['ready']);self.assertIn('僅觀察',m.detail_text('MU',z))
    def test_tf_closed_only(self):
        z=m.tf_snapshot(self.make_tf(),self.latest);self.assertFalse(any(x['ready'] for x in z.values()))
    def test_diagnosis_structural_levels_and_chinese(self):
        z=self.make_diag();self.assertEqual(z['status'],'趨勢偏強');self.assertEqual(z['support'],100.);self.assertEqual(z['resistance'],110.);self.assertTrue(z['ready']);txt=m.detail_text('MU',z);self.assertIn('多頭增強',txt);self.assertNotIn('BULL_STRONG',txt);self.assertIn('未核對TV',txt);json.dumps(z,allow_nan=False)
    def test_error_never_ready(self):
        z=m.diagnostic('MU',None,None,None,self.t,{'MU':'page limit'},[],self.latest,True);self.assertEqual(z['status'],'資料異常');self.assertFalse(z['active']);self.assertNotIn('price',z)
    def test_review_weighting(self):
        z={'runs':[{'gate':'BASE','delay':15,'bps':5,'n':1,'expectancy_r':2.,'unresolved':0},{'gate':'BASE','delay':15,'bps':5,'n':2,'expectancy_r':-1.,'unresolved':1},{'gate':'BASE','delay':60,'bps':5,'n':10,'expectancy_r':9.,'unresolved':0}]};self.assertEqual(m.review_stats(z),(3,0.,1))
    def test_group_split(self):
        rows=[f'{i:02d} '+('測'*40) for i in range(15)];m.grouped_notice(self.s,'batch','總覽',rows,self.t,limit=160);txt='\n'.join(x['text'] for x in self.s['outbox'].values());self.assertTrue(all(r in txt for r in rows));self.assertGreater(len(self.s['outbox']),1)
    def test_diagnose_only_saved(self):
        self.s['diagnostics']={'MU':self.make_diag()};old=json.loads(json.dumps(self.s['portfolios']));
        with patch.object(m,'fetch_batch',side_effect=AssertionError('no API')):m.query_diagnostics(self.s,'MU,NET',self.t)
        self.assertEqual(self.s['portfolios'],old);txt='\n'.join(x['text'] for x in self.s['outbox'].values());self.assertIn('非即時',txt);self.assertIn('NET｜無已保存診斷',txt)
    def test_overview_dedup_and_review_summary(self):
        f,b=self.make_inputs();syms=['MU','NET'];self.w['extras']={'NET':{}};self.s['reviews']={'NET':{'status':'OBSERVE_ONLY','runs':[]}};args=(self.s,self.w,syms,{k:f for k in syms},{k:self.make_tf() for k in syms},{k:b for k in syms},self.t,{}, {},self.latest,self.t,[]);m.diagnostic_reports(*args);self.assertEqual(len(self.s['outbox']),2);self.assertIn('NET','\n'.join(x['text'] for x in self.s['outbox'].values()));m.diagnostic_reports(*args);self.assertEqual(len(self.s['outbox']),2)
    def test_weekend_skip_and_force_review(self):
        self.s['diagnostics']={'MU':{}};self.s['last_run']={'version':m.VERSION,'rth_latest':m.stamp(self.latest),'index_ready':True,'errors':{}};self.assertFalse(m.should_scan(self.s,self.w,self.t,'scan',False,[]));self.assertFalse(m.should_scan(self.s,self.w,self.t,'scan',True,[]));self.assertTrue(m.should_scan(self.s,self.w,self.t,'review',False,[]));self.assertTrue(m.should_scan(self.s,self.w,self.t,'history',False,[]));self.assertTrue(m.should_scan(self.s,self.w,self.t,'scan',False,['NET']))
    def test_weekend_missed_close_catchup(self):
        self.s['diagnostics']={'MU':{}};self.s['last_run']={'version':m.VERSION,'rth_latest':m.stamp(self.latest-m.STEP),'index_ready':True,'errors':{}};self.assertTrue(m.should_scan(self.s,self.w,self.t,'scan',True,[]))
    def test_first_version_manual_scan(self):
        self.s['last_run']={'version':'10.0-beta.2','eligible':45};self.assertTrue(m.should_scan(self.s,self.w,self.t,'scan',False,[]));self.assertFalse(m.should_scan(self.s,self.w,self.t,'scan',True,[]))

class Beta31Tests(unittest.TestCase):
    def setUp(self):
        self.s=m.initial();self.t=pd.Timestamp('2027-01-02T12:00:00Z')
    def test_beta3_ledger_migration(self):
        self.s['version']='10.0-beta.3';self.s['diagnostics']={'MU':{'price':680.21}};old=json.loads(json.dumps(self.s));m.check_state(self.s);old['version']=m.VERSION;self.assertEqual(self.s,old)
    def test_html_safe_and_readable(self):
        txt=m.rich_text('🇺🇸 🟢 [候選] A&B<TEST>\n💰 現價 123.45\n🎫 [等待] 不追價');self.assertIn('<b>',txt);self.assertIn('A&amp;B&lt;TEST&gt;',txt);self.assertIn('<code>123.45</code>',txt)
    def test_no_truncation(self):
        text='🔴abc\n'*900;chunks=m.split_message(text);self.assertEqual(''.join(chunks),text);self.assertTrue(all(len(x.encode('utf-16-le'))//2<=3000 for x in chunks))
    def test_group_and_prioritize(self):
        m.emit(self.s,'fill:a','one',self.t,group='same');m.emit(self.s,'fill:b','two',self.t,group='same');self.assertEqual(len(self.s['outbox']),1);z=next(iter(self.s['outbox'].values()));self.assertEqual(z['aliases'],['fill:a','fill:b']);self.assertFalse(z['silent']);self.assertIn('two',z['text'])
    def test_routine_silent(self):
        m.emit(self.s,'summary','等待',self.t);self.assertTrue(self.s['outbox']['summary']['silent'])
    def test_group_ack(self):
        m.emit(self.s,'fill:a','one',self.t,group='same');m.emit(self.s,'fill:b','two',self.t,group='same');response=Mock(ok=True);response.json.return_value={'ok':True}
        with patch.dict(os.environ,{'TG_TOKEN':'test','TG_CHAT_ID':'test'}),patch.object(m.requests,'post',return_value=response) as post,patch.object(m,'write'),patch.object(m.time,'sleep'):
            self.assertEqual(m.deliver(self.s),0);self.assertEqual(post.call_count,1);self.assertEqual(post.call_args.kwargs['json']['parse_mode'],'HTML')
        self.assertIn('fill:a',self.s['delivered']);self.assertIn('fill:b',self.s['delivered'])
    def test_partial_delivery_retained(self):
        m.emit(self.s,'large','🟡'*1900,self.t);good=Mock(ok=True);good.json.return_value={'ok':True};bad=Mock(ok=False,status_code=500);bad.json.return_value={'ok':False}
        with patch.dict(os.environ,{'TG_TOKEN':'test','TG_CHAT_ID':'test'}),patch.object(m.requests,'post',side_effect=[good,bad]),patch.object(m,'write'),patch.object(m.time,'sleep'):
            self.assertEqual(m.deliver(self.s),1)
        self.assertEqual(self.s['outbox']['large']['part'],1);self.assertNotIn('large',self.s['delivered'])
    def test_green_candidate_only_after_snapshot_and_capacity(self):
        sess=pd.Timestamp('2026-12-31');g=m.r.session_grid(sess);cut=g[5]+m.STEP;obs=cut+pd.Timedelta(minutes=16)
        b=pd.DataFrame({'Open':99.,'High':100.,'Low':98.,'Close':100.,'Volume':100000.,'session':'2026-12-31'},index=g[:6])
        c={'sym':'NVDA','side':'LONG','strategy':'S1','at':cut,'session':'2026-12-31','ref':100.,'atr':2.,'stop':98.,'target':107.}
        with patch.object(m.r,'mtf_entry_check',return_value=(True,'ok')),patch.object(m,'context',return_value='燈號'):
            m.enqueue(self.s,c,{'NVDA':{}},obs,cut,{'NVDA':b},{},{})
        z=next(iter(self.s['outbox'].values()));self.assertIn('進場候選',z['text']);self.assertIn('待重驗',z['text']);self.assertFalse(z['silent']);self.assertEqual(len(self.s['portfolios']['VWAP_BASE']['pending']),1)
    def test_snapshot_rr_fail_quiet(self):
        sess=pd.Timestamp('2026-12-31');g=m.r.session_grid(sess);cut=g[5]+m.STEP;obs=cut+pd.Timedelta(minutes=16)
        b=pd.DataFrame({'Open':99.,'High':100.,'Low':98.,'Close':100.,'Volume':100000.,'session':'2026-12-31'},index=g[:6])
        c={'sym':'NVDA','side':'LONG','strategy':'S1','at':cut,'session':'2026-12-31','ref':100.,'atr':2.,'stop':98.,'target':101.}
        m.enqueue(self.s,c,{'NVDA':{}},obs,cut,{'NVDA':b},{},{});self.assertFalse(self.s['outbox']);self.assertIn('NVDA',self.s['notice_watch']);self.assertEqual(len(self.s['portfolios']['VWAP_BASE']['pending']),1)
    def test_replay_isolated(self):
        # Exact production replay with synthetic data, one historical download.
        cl=m.r.CAL.session_close(pd.Timestamp('2026-12-31'));ss=m.r.sessions(cl-pd.Timedelta(days=320),cl);grids=[m.r.session_grid(x) for x in ss];ix=grids[0].append(grids[1:]);v=100+np.arange(len(ix))*.001
        b=pd.DataFrame({'Open':v,'High':v+.2,'Low':v-.2,'Close':v,'Volume':100000.},index=ix)
        self.s['cursor']='2027-01-01T00:00:00+00:00';old=json.loads(json.dumps(self.s));w={'extras':{}}
        with patch.object(m,'fetch_batch',return_value=({k:b for k in ('SPY','QQQ','SOXX')},{})) as fetch:
            m.replay_session(self.s,w,'2026-12-31',self.t);self.assertEqual(fetch.call_count,1)
        for key in ('portfolios','cursor','reviews','crypto','last_run'):self.assertEqual(self.s[key],old[key])
        self.assertTrue(all(z['silent'] for z in self.s['outbox'].values()));self.assertTrue(any('開盤第一波' in z['text'] for z in self.s['outbox'].values()));self.assertTrue(any('盤前觀察' in z['text'] for z in self.s['outbox'].values()));self.assertTrue(any('盤中摘要' in z['text'] for z in self.s['outbox'].values()))

if __name__=='__main__':unittest.main()
