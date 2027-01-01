"""CC V3.2.9 PRO default indicator port; closed OHLC bars only.
Pine sections 03–05. Numerical parity with TradingView export still required.
"""
import numpy as np
import pandas as pd


def rma(values, n):
    x = np.asarray(values, dtype=float)
    out = np.full(len(x), np.nan)
    if n < 1: raise ValueError('n must be positive')
    seed = []
    prev = np.nan
    for i, v in enumerate(x):
        if not np.isfinite(v):
            out[i] = prev
            continue
        if not np.isfinite(prev):
            seed.append(v)
            if len(seed) == n: prev = float(np.mean(seed))
        else:
            prev = (prev * (n - 1) + v) / n
        out[i] = prev
    return out


def sar_pine(h, l, c, start=.02, inc=.02, maximum=.2):
    """Implementation following the published Pine ta.sar reference algorithm."""
    result = np.full(len(c), np.nan)
    below = False
    extreme = accel = value = np.nan
    for i in range(1, len(c)):
        first = False
        if i == 1:
            below = c[i] > c[i-1]
            extreme = h[i] if below else l[i]
            value = l[i-1] if below else h[i-1]
            accel = start
            first = True
        value += accel * (extreme - value)
        if below and value > l[i]:
            first, below = True, False
            value = max(h[i], extreme)
            extreme, accel = l[i], start
        elif not below and value < h[i]:
            first, below = True, True
            value = min(l[i], extreme)
            extreme, accel = h[i], start
        if not first:
            if below and h[i] > extreme:
                extreme, accel = h[i], min(accel + inc, maximum)
            elif not below and l[i] < extreme:
                extreme, accel = l[i], min(accel + inc, maximum)
        if below:
            value = min(value, l[i-1])
            if i > 1: value = min(value, l[i-2])
        else:
            value = max(value, h[i-1])
            if i > 1: value = max(value, h[i-2])
        result[i] = value
    return result


def indicators(df, lookback=22, atr_period=22, atr_mult=3., mom_period=20,
               ma_period=20, ma_type='EMA', sar_start=.02, sar_inc=.02, sar_max=.2,
               bb_period=20, bb_mult=2., kc_period=20, kc_mult=1.5):
    if df.empty or df.index.has_duplicates or not df.index.is_monotonic_increasing:
        raise ValueError('OHLC must be nonempty, chronological and unique')
    if min(lookback, atr_period, ma_period) < 1 or min(mom_period, bb_period, kc_period) < 2:
        raise ValueError('Invalid period')
    d = df.copy()
    h,l,c = (d[k].astype(float) for k in ('High','Low','Close'))
    if not np.isfinite(d[['High','Low','Close']].to_numpy(dtype=float)).all() or ((h<l)|(c>h)|(c<l)).any():
        raise ValueError('Invalid OHLC')
    tr = pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1)
    atr = rma(tr,atr_period)
    hi = h.rolling(lookback,min_periods=1).max().to_numpy()
    lo = l.rolling(lookback,min_periods=1).min().to_numpy()
    ma = (c.ewm(span=ma_period,adjust=False).mean() if ma_type=='EMA' else c.rolling(ma_period).mean()).to_numpy()
    cv = c.to_numpy(); ls=hi-atr*atr_mult; ss=lo+atr*atr_mult
    direction=np.zeros(len(d),dtype=int)
    for i in range(len(d)):
        if not np.isfinite(atr[i]): continue
        lp = ls[i-1] if i and np.isfinite(ls[i-1]) else ls[i]
        sp = ss[i-1] if i and np.isfinite(ss[i-1]) else ss[i]
        if i and cv[i-1]>lp: ls[i]=max(ls[i],lp)
        if i and cv[i-1]<sp: ss[i]=min(ss[i],sp)
        prev=direction[i-1] if i else 0
        direction[i] = (-1 if cv[i]<lp else 1) if prev==1 else ((1 if cv[i]>sp else -1) if prev==-1 else (0 if not np.isfinite(ma[i]) else (1 if cv[i]>=ma[i] else -1)))
    x=np.arange(mom_period,dtype=float); xc=x-x.mean(); denom=np.dot(xc,xc)
    # ta.linreg(source, length, 0) = fitted value at the last x.
    src=c-((h.rolling(mom_period,min_periods=1).max()+l.rolling(mom_period,min_periods=1).min())/2+c.rolling(mom_period).mean())/2
    mom=src.rolling(mom_period).apply(lambda y: y.mean()+np.dot(xc,y)/denom*xc[-1],raw=True)
    pos=mom>=0; strong=(pos & (mom>mom.shift())) | (~pos & (mom<mom.shift()))
    state=np.select([pos&strong,pos&~strong,~pos&strong,~pos&~strong],['BULL_STRONG','BULL_WEAK','BEAR_STRONG','BEAR_WEAK'],default='UNKNOWN')
    state=pd.Series(state,index=d.index).where(mom.notna(),'UNKNOWN')
    bbmid=c.rolling(bb_period).mean(); bbwidth=c.rolling(bb_period).std(ddof=0)*bb_mult
    kcmid=c.rolling(kc_period).mean(); kcwidth=tr.rolling(kc_period).mean()*kc_mult
    sq=(bbmid-bbwidth>kcmid-kcwidth)&(bbmid+bbwidth<kcmid+kcwidth)
    sar=sar_pine(h.to_numpy(),l.to_numpy(),cv,sar_start,sar_inc,sar_max)
    d['ATR']=atr; d['MA20']=ma; d['P1_LONG_STOP']=ls; d['P1_SHORT_STOP']=ss
    d['P1_DIR']=direction; d['P1']=np.where(direction==1,ls,np.where(direction==-1,ss,np.nan))
    d['P1_FLIP_UP']=(d.P1_DIR==1)&(d.P1_DIR.shift()==-1)
    d['P1_FLIP_DOWN']=(d.P1_DIR==-1)&(d.P1_DIR.shift()==1)
    d['MOM']=mom; d['MOM_STATE']=state; d['SQUEEZE']=sq; d['SQUEEZE_RELEASE']=sq.shift(1,fill_value=False)&~sq
    d['SAR']=sar; d['SAR_DIR']=np.where(np.isnan(sar),0,np.where(cv>sar,1,np.where(cv<sar,-1,0)))
    d['SAR_FLIP_UP']=(d.SAR_DIR==1)&(d.SAR_DIR.shift()==-1)
    d['SAR_FLIP_DOWN']=(d.SAR_DIR==-1)&(d.SAR_DIR.shift()==1)
    d['BOS_UP']=c>h.shift().rolling(15).max(); d['BOS_DOWN']=c<l.shift().rolling(15).min()
    return d

# CC weekend research v0.1. No orders, Telegram, or legacy state mutation.
import argparse, json, os, time, math
from pathlib import Path
from collections import Counter, defaultdict
import exchange_calendars as xc
import requests

A='NVDA AVGO GOOGL ANET ASML TSM TXN ETN AEP ISRG TMO DHR AMGN BRK.B'.split()
B='AMD MU ARM TSLA PLTR CRDO ALAB TER ASX CRL'.split()
C='INTC AEHR'.split(); D='ANT SPCX AGLT CRCL BTI'.split()
E='QQQ SPY SOXX SOXS SQQQ 00662 BTC'.split()
F='CRL AGLT AXTI WOLF NVTS CRCL SPCX AEHR TSLA PLTR CRDO ALAB ARM ANT'.split()
POOL=list(dict.fromkeys(A+B+C+D+E+F)); INDEX=['QQQ','SPY','SOXX']
ACTIVE=A+B+INDEX
CHIP=set('NVDA AVGO ANET ASML TSM TXN AMD MU ARM CRDO ALAB TER ASX SOXX'.split())
GROUPS=[CHIP, set('TMO DHR ISRG AMGN CRL'.split()),set('ETN AEP'.split()),set('QQQ SPY GOOGL TSLA PLTR'.split())]
CAL=xc.get_calendar('XNYS'); COLS=['Open','High','Low','Close','Volume']; MIN15=pd.Timedelta(minutes=15)

def utc(v):
    t=pd.Timestamp(v)
    if t.tzinfo is None: raise ValueError('timezone required')
    return t.tz_convert('UTC')

def sessions(start,end):
    return CAL.sessions_in_range(pd.Timestamp(start).date(),pd.Timestamp(end).date())

def session_grid(s):
    return pd.date_range(CAL.session_open(s),CAL.session_close(s),freq='15min',inclusive='left')

def validate_bars(d):
    d=d[COLS].copy(); d.index=pd.DatetimeIndex([utc(x) for x in d.index]); d=d.sort_index()
    if d.empty or d.index.has_duplicates: raise ValueError('empty/duplicate bars')
    d=d.astype(float)
    if not np.isfinite(d.to_numpy()).all() or (d[['Open','High','Low','Close']]<=0).any().any() or ((d.High<d.Low)|(d.Open>d.High)|(d.Open<d.Low)|(d.Close>d.High)|(d.Close<d.Low)|(d.Volume<0)).any(): raise ValueError('bad OHLCV')
    return d

def regular(d,ss):
    good=[]; absent=[]; first=None
    for s in ss:
        g=session_grid(s); b=d.reindex(g)
        if not b.isna().any().any():
            first=s if first is None else first
            b['session']=str(s.date()); b['slot']=np.arange(len(g)); good.append(b)
        elif first is not None: absent.append(str(s.date()))
    if not good: raise ValueError('no complete regular sessions')
    return pd.concat(good),absent

def fetch_alpaca(sym,start,end):
    key=os.environ.get('ALPACA_KEY',''); secret=os.environ.get('ALPACA_SECRET','')
    if not key or not secret: raise ValueError('missing Alpaca secrets')
    p={'timeframe':'15Min','start':start.isoformat(),'end':end.isoformat(),'feed':'sip','adjustment':'split','limit':10000,'sort':'asc'}
    headers={'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret}; out=[]; seen=set()
    for _ in range(100):
        for retry in range(3):
            r=requests.get(f'https://data.alpaca.markets/v2/stocks/{sym}/bars',params=p,headers=headers,timeout=(10,35))
            if r.status_code==429 or r.status_code>=500: time.sleep(2**retry); continue
            break
        if not r.ok: raise ValueError(f'Alpaca HTTP {r.status_code}')
        data=r.json(); out.extend(data.get('bars') or []); token=data.get('next_page_token')
        if not token: break
        if token in seen: raise ValueError('pagination cycle')
        seen.add(token); p['page_token']=token
    else: raise ValueError('pagination limit')
    if not out: raise ValueError('no Alpaca bars')
    return validate_bars(pd.DataFrame(out).set_index('t').rename(columns={'o':'Open','h':'High','l':'Low','c':'Close','v':'Volume'}))

def fetch_yahoo(sym,start,end):
    import yfinance as yf
    # 15m data are restricted to recent history; separate explicit research source.
    d=yf.download(sym.replace('.','-'),interval='15m',start=max(start,end-pd.Timedelta(days=58)).to_pydatetime(),end=end.to_pydatetime(),auto_adjust=False,prepost=False,threads=False,progress=False)
    if isinstance(d.columns,pd.MultiIndex): d.columns=d.columns.get_level_values(0)
    return validate_bars(d)

def features(d):
    agg={'Open':'first','High':'max','Low':'min','Close':'last','Volume':'sum'}
    day=d.groupby('session').agg(agg); day=indicators(day)
    delta=day.Close.diff(); pos=rma(delta.clip(lower=0),14); neg=rma(-delta.clip(upper=0),14)
    day['RSI']=np.where(neg==0,100,100-100/(1+pos/np.where(neg==0,np.nan,neg)))
    day['MA50']=day.Close.rolling(50).mean(); day['UP20']=day.MA20.diff()>0
    day['H20']=day.High.rolling(20).max(); day['L20']=day.Low.rolling(20).min()
    day['RS5']=day.Close.pct_change(5); day['RS20']=day.Close.pct_change(20)
    temp=d.assign(bucket=d.slot//4,end=d.index+MIN15)
    h=temp.groupby(['session','bucket']).agg({**agg,'end':'last','slot':'count'})
    h=h.reset_index().set_index('end'); h=indicators(h)
    h['PRIOR_H3']=h.High.shift().rolling(3).max(); h['PRIOR_L3']=h.Low.shift().rolling(3).min()
    h['RVOL']=h.Volume/h.groupby('bucket').Volume.transform(lambda x:x.shift().rolling(20,min_periods=10).median())
    h['MOM_UP']=h.MOM>h.MOM.shift(); h['MOM_DOWN']=h.MOM<h.MOM.shift()
    return day,h

def last_daily(day,s):
    p=day.loc[day.index<s]
    return p.iloc[-1] if len(p)>=55 else None

def candidate_rows(frames):
    out=[]
    for sym in ACTIVE:
        if sym not in frames: continue
        d,h=frames[sym]; last_kind=set()
        for i in range(65,len(h)):
            r=h.iloc[i]; at=h.index[i]; s=r.session; p=last_daily(d,s)
            if p is None or r.slot!=4 or not np.isfinite([p.ATR,p.MA50,r.ATR,r.MOM,r.MA20]).all(): continue
            prev=h.iloc[i-1]; hist=h.iloc[i-3:i+1]; recent=h.iloc[i-20:i]; kinds=[]
            # Never use today's completed daily bar in an intraday decision.
            bullish=p.P1_DIR==1 and p.Close>p.MA50 and p.UP20
            if bullish and hist.Low.min()<=r.MA20+.3*r.ATR and r.Close>r.MA20 and r.SAR_DIR==1 and r.MOM_UP and (prev.SAR_DIR==-1 or prev.Close<=prev.MA20): kinds.append(('S1','LONG'))
            if sym in A+INDEX and (p.RSI<40 or p.Close<p.MA20-p.ATR) and r.SAR_DIR==1 and r.MOM_UP and r.Close>r.PRIOR_H3: kinds.append(('S2','LONG'))
            if bullish and hist.iloc[:-1].Close.max()>p.H20 and r.Low<=p.H20+.4*r.ATR and r.Close>p.H20 and r.SAR_DIR==1 and r.MOM_UP and np.isfinite(r.RVOL) and r.RVOL>=1.5: kinds.append(('S3','LONG'))
            if sym in ['AEP','AMGN','BRK.B','TMO','DHR','TXN'] and 'SPY' in frames:
                m=last_daily(frames['SPY'][0],s)
                if m is not None and p.RS5>m.RS5 and p.RS20>m.RS20 and p.Close>p.MA20 and r.SAR_DIR==1 and r.MOM_UP and prev.SAR_DIR==-1: kinds.append(('S4','LONG'))
            if sym in INDEX and p.P1_DIR==-1 and p.Close<p.MA20 and r.SAR_DIR==-1 and r.MOM_DOWN:
                if hist.High.max()>=r.MA20-.3*r.ATR and r.Close<r.MA20 and prev.SAR_DIR==1: kinds.append(('S5','SHORT'))
                if hist.iloc[:-1].Close.min()<p.L20 and r.High>=p.L20-.4*r.ATR and r.Close<p.L20: kinds.append(('S6','SHORT'))
            current=set(kinds)
            for kind,side in kinds:
                if (kind,side) in last_kind: continue
                e=float(r.Close); atr=float(r.ATR)
                if atr<=0:continue
                # Actual prior hourly/daily levels, not an invented 2R target.
                if side=='LONG':
                    stop=float(hist.Low.min()-.1*atr); levels=[float(x) for x in [recent.High.max(),p.H20,p.MA20,p.MA50] if np.isfinite(x) and x>e]
                    target=min(levels) if levels else None
                else:
                    stop=float(hist.High.max()+.1*atr); levels=[float(x) for x in [recent.Low.min(),p.L20,p.MA20,p.MA50] if np.isfinite(x) and x<e]
                    target=max(levels) if levels else None
                if target is None or min(e,stop,target)<=0:continue
                out.append({'sym':sym,'strategy':kind,'side':side,'at':at,'session':s,'ref':e,'atr':atr,'stop':stop,'target':target})
            last_kind=current
    return sorted(out,key=lambda z:(z['at'],z['sym'],z['strategy']))

def risk_quality(e,stop,target,side,bps,days=10):
    sign=1 if side=='LONG' else -1
    borrow=e*.03*days/365 if sign==-1 else 0
    loss=sign*(e-stop)+(e+stop)*bps/10000+borrow
    gain=sign*(target-e)-(e+target)*bps/10000-borrow
    if sign*(e-stop)<=0 or sign*(target-e)<=0 or loss<=0:return None
    return loss,gain/loss

def event_windows(path):
    if not path:return []
    result=[]
    for x in json.loads(Path(path).read_text()):
        a,b=utc(x['start']),utc(x['end'])
        if b<=a:raise ValueError('event end must follow start')
        known=utc(x['known_at'])
        if known>a:raise ValueError('event known_at must be no later than start')
        result.append((a,b))
    return result

def guard_flags(bars,frames):
    flags={}; gaps={}; opening={}
    for sym in INDEX:
        d,h=frames[sym]
        for s,b in bars[sym].groupby('session'):
            prev=last_daily(d,s)
            if prev is None:continue
            gap=float(b.Open.iloc[0]/prev.Close-1); threshold=.02 if sym=='SOXX' else .015
            shock=abs(gap)>=threshold
            hh=h[h.session==s]; changes=hh.Close/hh.Open-1
            # Also detect shorter shocks using only previously completed 15m bars.
            short_move=(b.Close/b.Open-1).abs(); short_move.index=short_move.index+MIN15
            # At a bar open t, only completed hourly bars (end <= t) are visible.
            for t in b.index:
                if (changes.loc[changes.index<=t].abs()>=threshold).any() or (short_move.loc[short_move.index<=t]>=threshold/2).any():shock=True
                flags[(sym,t)]=shock
    for sym,b in bars.items():
        if sym not in frames:continue
        for s,day in b.groupby('session'):
            p=last_daily(frames[sym][0],s)
            if p is not None and np.isfinite(p.ATR) and p.ATR>0:gaps[(sym,s)]=abs(day.Open.iloc[0]-p.Close)>=p.ATR
            # Approximate VWAP from completed bars, not true trade-level VWAP.
            typical=(day.High+day.Low+day.Close)/3
            vwap=((typical*day.Volume).cumsum()/day.Volume.cumsum().replace(0,np.nan)).shift()
            if len(day)>=4:
                mid=float((day.High.iloc[:4].max()+day.Low.iloc[:4].min())/2)
                for j,(t,row) in enumerate(day.iterrows()):
                    if j>=4 and np.isfinite(vwap.iloc[j]):
                        opening[(sym,t)]=(float(vwap.iloc[j]),mid)
    return flags,gaps,opening

def same_group(a,b):return a==b or any(a in g and b in g for g in GROUPS)

def exit_on_bar(pos,row,bps):
    s,t=pos['stop'],pos['target']; o,h,l=map(float,(row.Open,row.High,row.Low)); long=pos['side']=='LONG'
    if (o<=s if long else o>=s): return o,'STOP_GAP'
    if (o>=t if long else o<=t): return t,'TARGET_GAP_CONSERVATIVE'
    if (l<=s if long else h>=s): return s,'STOP' # stop first only in the SAME bar
    if (h>=t if long else l<=t): return t,'TARGET'
    return None

def simulate(candidates,bars,frames,dates,delay,protected,bps,flags,gaps,events,opening=None, rr_floor=None, guard_policy=None):
    # Independent experimental guard profiles; legacy defaults unchanged.
    policy=guard_policy or ("FULL" if protected else "NONE")
    if policy not in {"NONE","FULL","SHOCK_HALF","VWAP_ONLY"}:raise ValueError("invalid guard policy")
    if rr_floor is not None and rr_floor<=0:raise ValueError("invalid RR floor")
    timeline=bars['SPY']; timeline=timeline[timeline.session.isin(dates)]; grid=timeline.index
    pending=defaultdict(list); skipped=Counter(); trades=[]; active={}; balance=5000.; peak=balance; dd=0.; used_dates=sorted(dates); rank={s:i for i,s in enumerate(used_dates)}; halted=False; daily_count=Counter(); last_exit={}
    for c in candidates:
        if c['session'] not in rank:continue
        if delay=='NEXT':
            ix=rank[c['session']]+1
            if ix>=len(used_dates):continue
            start=timeline[timeline.session==used_dates[ix]].index[0]+(pd.Timedelta(hours=1) if policy=='FULL' else pd.Timedelta(0))
        else:start=c['at']+pd.Timedelta(minutes=delay)
        j=grid.searchsorted(start)
        if j==len(grid):continue
        t=grid[j]; s=timeline.loc[t,'session']
        if rank[s]-rank[c['session']]>1:skipped['expired']+=1;continue
        pending[t].append(c)
    def close(p,x,t,reason):
        nonlocal balance,peak,dd
        sign=1 if p['side']=='LONG' else -1; days=max(0,(t-p['entry_at']).total_seconds()/86400)
        fees=(p['entry']+x)*bps/10000+(p['entry']*.03*days/365 if sign==-1 else 0)
        pnl=(sign*(x-p['entry'])-fees)*p['qty']; balance+=pnl;peak=max(peak,balance);dd=max(dd,(peak-balance)/peak)
        trades.append({'sym':p['sym'],'strategy':p['strategy'],'side':p['side'],'entry_at':str(p['entry_at']),'exit_at':str(t),'entry':p['entry'],'exit':x,'qty':p['qty'],'net_r':pnl/(p['risk']*p['qty']),'pnl':pnl,'reason':reason})
    for t,row in timeline.iterrows():
        s=row.session
        # Unknown bar path: do not silently jump over data holes or invent an exit.
        if any(t not in bars[sym].index for sym in active):
            skipped['unresolved_position_data_gap']+=len(active);halted=True;break
        ranked=[]
        for c in pending[t]:
            sym=c['sym']; b=bars[sym]
            if t not in b.index:skipped['missing_entry_bar']+=1;continue
            x=float(b.loc[t,'Open']); q=risk_quality(x,c['stop'],c['target'],c['side'],bps)
            floor=rr_floor if rr_floor is not None else (2.5 if sym in B else 2.)
            if q is None or q[1]<floor:skipped['net_rr']+=1;continue
            if abs(x-c['ref'])>.5*c['atr']:skipped['outside_entry_band']+=1;continue
            risk_scale=1.
            if policy in ('FULL','SHOCK_HALF'):
                required=INDEX if sym in CHIP or sym in INDEX else ['QQQ','SPY']
                unknown=any((z,t) not in flags for z in required) or (sym,s) not in gaps
                if unknown:skipped['unknown_guard_data']+=1;continue
                shock=any(flags[(z,t)] for z in required) or gaps[(sym,s)] or any(a<=t<b for a,b in events)
                if policy=='FULL':
                    if int(row.slot)<4:skipped['opening_lock']+=1;continue
                    if any(a<=t<b for a,b in events):skipped['event_lock']+=1;continue
                    if any(flags[(z,t)] for z in required):skipped['market_shock_or_unknown']+=1;continue
                    if gaps[(sym,s)]:skipped['symbol_gap_or_unknown']+=1;continue
                elif shock:risk_scale=.5
            if policy in ('FULL','VWAP_ONLY'):
                levels=(opening or {}).get((sym,t))
                if levels is None or (x<max(levels) if c['side']=='LONG' else x>min(levels)):
                    skipped['opening_reversal_or_unknown']+=1;continue
            ranked.append((q[1],c,x,q[0],risk_scale))
        for rr,c,x,risk,risk_scale in sorted(ranked,key=lambda z:(-z[0],z[1]['sym'],z[1]['strategy'])):
            sym=c['sym'];group_conflict=any(same_group(sym,k) for k in active)
            if len(active)>=2 or group_conflict or daily_count[s]>=2 or (sym in last_exit and t<last_exit[sym]+pd.Timedelta(hours=1)):
                skipped['portfolio_conflict_or_daily_cap']+=1;continue
            available=max(0,balance-sum(p['entry']*p['qty'] for p in active.values()))
            remaining=max(0,balance*.01-sum(p['risk']*p['qty'] for p in active.values()))
            budget=min(remaining,balance*(.0015 if sym in B else .0025)*risk_scale)
            qty=int(min(budget/risk,available/(x*(1+bps/10000))))
            if qty<=0:skipped['position_size']+=1;continue
            active[sym]={**c,'entry':x,'entry_at':t,'entry_session':s,'risk':risk,'qty':qty};daily_count[s]+=1
        for sym,p in list(active.items()):
            b=bars[sym].loc[t]; result=exit_on_bar(p,b,bps)
            limit=5 if p['side']=='SHORT' else 7 if sym in B else 10
            end_session=t+MIN15==CAL.session_close(pd.Timestamp(s))
            if result is None and end_session and (rank[s]-rank[p['entry_session']]+1>=limit or s==used_dates[-1]):result=(float(b.Close),'TIME' if s!=used_dates[-1] else 'WINDOW_END')
            if result:
                close(p,result[0],t+MIN15,result[1]);last_exit[sym]=t+MIN15;del active[sym]
    vals=[p['net_r'] for p in trades]; wins=[x for x in vals if x>0]; losses=[x for x in vals if x<0]
    by={}
    for kind in sorted({x['strategy'] for x in trades}):
        rs=[x['net_r'] for x in trades if x['strategy']==kind];by[kind]={'n':len(rs),'mean_r':float(np.mean(rs))}
    return {'n':len(vals),'win_rate':len(wins)/len(vals) if vals else None,'expectancy_r':float(np.mean(vals)) if vals else None,'pf':sum(wins)/(-sum(losses)) if losses else None,'pf_usd':sum(p['pnl'] for p in trades if p['pnl']>0)/(-sum(p['pnl'] for p in trades if p['pnl']<0)) if any(p['pnl']<0 for p in trades) else None,'net_pnl':balance-5000,'realized_drawdown_pct':dd*100,'unresolved':len(active),'halted':halted,'skipped':dict(skipped),'by_strategy':by,'trades':trades}

def report_md(out):
    def f(x):return 'N/A' if x is None else f'{x:.3f}'
    lines=['# CC Scanner weekend research v0.2','Research only; no orders, no Telegram. Not full v10.0 Pro.','',f"Status: {out.get('status','INCOMPLETE')} | Source: {out['source']} | cutoff: {out['cutoff']} | split: {out['split']} | eligible symbols: {len(out['eligible'])} | historical event windows: {out.get('event_windows',0)}",'', 'Technical-only S1–S6 preliminary variants. The previously inspected holdout is now retrospective validation, NOT an untouched test. Hourly entry triggers remain unchanged (not a test of first 5/15/30-minute entry). PF is R-weighted; USD PF separately reported in JSON. No historical news, earnings, full macro, S7/S8, or TradingView numerical parity. Historical event guard applies only to supplied ex-ante windows. Costs and short borrow assumed; no locate, margin or dividend modeling. VWAP is a 15m approximation. Drawdown is realized-only. Current watchlist creates selection bias.','', '| Variant | Delay min | Cost bps/side | Window | Trades | Win rate | Mean net R | PF(R) | PF(USD) | P&L USD | Realized DD % | Unresolved |','|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for r in out['runs']:
        lines.append(f"| {r['variant']} | {r['delay']} | {r['bps']} | {r['window']} | {r['n']} | {f(r['win_rate'])} | {f(r['expectancy_r'])} | {f(r['pf'])} | {f(r.get('pf_usd'))} | {f(r['net_pnl'])} | {f(r['realized_drawdown_pct'])} | {r['unresolved']} |")
    lines+=['','## Rejection counts (validation, 5 bps)','',*[f"- {r['variant']} {r['delay']} min: {r['skipped']}" for r in out['runs'] if r['window']=='holdout' and r['bps']==5],'','## Data coverage','',* [f'- {s}: {v}' for s,v in out['coverage'].items()], '', 'Never enable real trade alerts on these results alone. Check missing data, sample sizes, out-of-sample and delay/cost sensitivity, then paper test.']
    return '\n'.join(lines)+'\n'

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',choices=['alpaca','yahoo','csv'],default='alpaca');p.add_argument('--days',type=int,default=1000);p.add_argument('--csv-dir',default='weekend_bars');p.add_argument('--out-dir',default='weekend_output');p.add_argument('--events');p.add_argument('--cutoff',default='2027-01-01T00:00:00Z');a=p.parse_args()
    if not 90<=a.days<=1825:p.error('history days must be 90–1825')
    end=utc(a.cutoff)
    if a.source=='alpaca' and end>pd.Timestamp.now(tz='UTC')-pd.Timedelta(minutes=20):p.error('historical SIP cutoff must be at least 20 minutes old')
    start=end-pd.Timedelta(days=a.days);ss=[s for s in sessions(start,end) if CAL.session_close(s)<=end];dest=Path(a.out_dir);dest.mkdir(parents=True,exist_ok=True);raw=Path(a.csv_dir);raw.mkdir(parents=True,exist_ok=True)
    frames={};bars={};coverage={};events=event_windows(a.events)
    # Only S1–S6 symbols are downloaded. C/D/F-only and leveraged execution tools are retained in the roster but not tested here.
    for sym in ACTIVE:
        try:
            path=raw/f'{sym}_15m.csv'
            if a.source=='csv':d=validate_bars(pd.read_csv(path,index_col=0))
            else:
                d=(fetch_alpaca if a.source=='alpaca' else fetch_yahoo)(sym,start,end);d.to_csv(path)
            d,missing=regular(d,ss); days=d.session.nunique();coverage[sym]={'complete_sessions':int(days),'missing_after_first':len(missing),'first':d.session.iloc[0],'last':d.session.iloc[-1]}
            if days<65 or (sym in INDEX and missing) or len(missing)>max(2,days*.03):coverage[sym]['excluded']='insufficient history or gaps';continue
            bars[sym]=d;frames[sym]=features(d)
        except Exception as e:coverage[sym]={'error':str(e)[:160]}
        print(sym,coverage[sym],flush=True)
    out={'research_only':True,'source':a.source,'cutoff':str(end),'roster':POOL,'eligible':list(frames),'coverage':coverage,'runs':[],'split':None,'event_windows':len(events)}
    if not all(s in frames for s in INDEX):
        out['status']='BLOCKED_MISSING_INDEX_OR_HISTORY';(dest/'report.json').write_text(json.dumps(out,indent=2));(dest/'report.md').write_text(report_md(out));raise SystemExit('Missing qualified market data; no usable backtest.')
    dates=sorted(set(bars['SPY'].session)); dates=dates[55:]; split=next((i for i,s in enumerate(dates) if s>='2026-08-28'),len(dates))
    if split<5 or len(dates)-split<5:
        out['status']='BLOCKED_INSUFFICIENT_POST_WARMUP_HISTORY';(dest/'report.json').write_text(json.dumps(out,indent=2));(dest/'report.md').write_text(report_md(out));raise SystemExit('Insufficient chronological history after warmup')
    out['split']=dates[split];candidates=candidate_rows(frames);flags,gaps,opening=guard_flags(bars,frames)
    # One-factor comparisons first; no optimizer, no automatic promotion.
    profiles=[('BASE','NONE',None),('RR15','NONE',1.5),('RR25','NONE',2.5),('SHOCK_HALF','SHOCK_HALF',None),('VWAP_ONLY','VWAP_ONLY',None),('GUARDED','FULL',None)]
    out['research_version']='0.2';out['validation_note']='Previously inspected 2026-08-28 onward; not untouched out-of-sample.'
    for variant,policy,floor in profiles:
        for delay in (0,15,60):
            for name,ds in [('train',dates[:split]),('holdout',dates[split:])]:
                r=simulate(candidates,bars,frames,ds,delay,policy=='FULL',5,flags,gaps,events,opening,rr_floor=floor,guard_policy=policy)
                out['runs'].append({'variant':variant,'delay':delay,'bps':5,'window':name,'rr_floor':floor,'guard_policy':policy,**r});print(name,variant,delay,r['n'],r['expectancy_r'],flush=True)
    # Cost sensitivity, separately reported, not used to select on validation.
    for variant,policy,floor in profiles:
        for name,ds in [('train',dates[:split]),('holdout',dates[split:])]:
            r=simulate(candidates,bars,frames,ds,60,policy=='FULL',15,flags,gaps,events,opening,rr_floor=floor,guard_policy=policy)
            out['runs'].append({'variant':variant,'delay':60,'bps':15,'window':name,'rr_floor':floor,'guard_policy':policy,**r})
    out['status']='DESCRIPTIVE_ONLY';out['candidate_count']=len(candidates)
    (dest/'report.json').write_text(json.dumps(out,indent=2,allow_nan=False));(dest/'report.md').write_text(report_md(out));print('Research report written. No automatic promotion.')

if __name__=='__main__':main()
