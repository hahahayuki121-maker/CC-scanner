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

def fetch_alpaca(sym,start,end,timeframe="15Min"):
    key=os.environ.get('ALPACA_KEY',''); secret=os.environ.get('ALPACA_SECRET','')
    if not key or not secret: raise ValueError('missing Alpaca secrets')
    p={'timeframe':timeframe,'start':start.isoformat(),'end':end.isoformat(),'feed':'sip','adjustment':'split','limit':10000,'sort':'asc'}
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

def simulate(candidates,bars,frames,dates,delay,protected,bps,flags,gaps,events,opening=None, rr_floor=None, guard_policy=None, exit_policy="T0_FIXED", exit_delay=0):
    if exit_policy not in {"T0_FIXED","T1_H1_SAR"} or exit_delay<0:raise ValueError("invalid exit configuration")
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
        trades.append({'sym':p['sym'],'strategy':p['strategy'],'side':p['side'],'entry_at':str(p['entry_at']),'exit_at':str(t),'entry':p['entry'],'exit':x,'qty':p['qty'],'initial_stop':p['stop'],'initial_target':p['target'],'net_r':pnl/(p['risk']*p['qty']),'pnl':pnl,'reason':reason})
    previous_t=None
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
            b=bars[sym].loc[t]; exit_at=t+MIN15
            if exit_policy=='T0_FIXED':result=exit_on_bar(p,b,bps)
            else:
                long=p['side']=='LONG'; o=float(b.Open); result=None
                if (o<=p['stop'] if long else o>=p['stop']):result=(o,'STOP_GAP');exit_at=t
                else:
                    h=asof_row(frames[sym][1],t)
                    if t>p['entry_at'] and h is not None and max(p['entry_at'],previous_t if previous_t is not None else p['entry_at'])<h.name<=t and bool(h['SAR_FLIP_DOWN' if long else 'SAR_FLIP_UP']):
                        p.setdefault('exit_due',h.name+pd.Timedelta(minutes=exit_delay))
                    if 'exit_due' in p and t>=p['exit_due']:result=(o,'SIGNAL_EXIT');exit_at=t
                    elif (b.Low<=p['stop'] if long else b.High>=p['stop']):result=(p['stop'],'STOP')
            limit=5 if p['side']=='SHORT' else 7 if sym in B else 10
            end_session=t+MIN15==CAL.session_close(pd.Timestamp(s))
            if result is None and end_session and (rank[s]-rank[p['entry_session']]+1>=limit or s==used_dates[-1]):result=(float(b.Close),'TIME' if s!=used_dates[-1] else 'WINDOW_END')
            if result:
                close(p,result[0],exit_at,result[1]);last_exit[sym]=exit_at;del active[sym]
        previous_t=t
    vals=[p['net_r'] for p in trades]; wins=[x for x in vals if x>0]; losses=[x for x in vals if x<0]
    by={}
    for kind in sorted({x['strategy'] for x in trades}):
        rs=[x['net_r'] for x in trades if x['strategy']==kind];by[kind]={'n':len(rs),'mean_r':float(np.mean(rs))}
    return {'n':len(vals),'win_rate':len(wins)/len(vals) if vals else None,'expectancy_r':float(np.mean(vals)) if vals else None,'pf':sum(wins)/(-sum(losses)) if losses else None,'pf_usd':sum(p['pnl'] for p in trades if p['pnl']>0)/(-sum(p['pnl'] for p in trades if p['pnl']<0)) if any(p['pnl']<0 for p in trades) else None,'net_pnl':balance-5000,'realized_drawdown_pct':dd*100,'unresolved':len(active),'halted':halted,'skipped':dict(skipped),'by_strategy':by,'trades':trades}

# v0.3: closed-bar multi-timeframe context and matched-entry exit experiment.
EXIT_POLICIES=('T0_FIXED','T1_H1_SAR','T2_H4_SAR','T3_H4_P1','T4_VOLUME_H1','T5_MTF_TRAIL')

def mtf_features(b, day, hour):
    agg={'Open':'first','High':'max','Low':'min','Close':'last','Volume':'sum'}
    # Session anchored 4h + final partial session bar; never cross overnight.
    h4=b.assign(bucket=b.slot//16,end=b.index+MIN15).groupby(['session','bucket']).agg({**agg,'end':'last'}).reset_index().set_index('end')
    h4=indicators(h4)
    # Only complete exchange-calendar weeks, including shortened holiday weeks.
    wsrc=day[COLS].copy(); wsrc['session']=day.index.astype(str)
    wsrc['week']=pd.to_datetime(wsrc.session).dt.to_period('W-FRI')
    ww=[]
    for week,g in wsrc.groupby('week'):
        expected=[str(x.date()) for x in sessions(week.start_time,week.end_time)]
        if list(g.session)!=expected or not expected:continue
        r={k: (g[k].iloc[0] if k=='Open' else g[k].iloc[-1] if k=='Close' else g[k].max() if k=='High' else g[k].min() if k=='Low' else g[k].sum()) for k in COLS}
        r['end']=CAL.session_close(pd.Timestamp(expected[-1]));ww.append(r)
    w=indicators(pd.DataFrame(ww).set_index('end')) if ww else pd.DataFrame()
    d=day.copy();d.index=pd.DatetimeIndex([CAL.session_close(pd.Timestamp(x)) for x in day.index])
    m=b.copy();m.index=m.index+MIN15
    m=indicators(m)
    m['RVOL15']=m.Volume/m.groupby('slot').Volume.transform(lambda x:x.shift().rolling(20,min_periods=10).median()).replace(0,np.nan)
    rng=(m.High-m.Low).replace(0,np.nan)
    upper=(m.High-m[['Open','Close']].max(axis=1))/rng
    lower=(m[['Open','Close']].min(axis=1)-m.Low)/rng
    m['TOP_VOLUME']=(m.RVOL15>=2)&(upper>=.35)&(m.Close<=m.High-.4*rng)&(m.High>=m.High.shift().rolling(20).max())
    m['BOTTOM_VOLUME']=(m.RVOL15>=2)&(lower>=.35)&(m.Close>=m.Low+.4*rng)&(m.Low<=m.Low.shift().rolling(20).min())
    # Prior 3 completed bars only; confirmation must break the anomalous bar level.
    m['TOP_BREAK']=m.Close<m.Low.where(m.TOP_VOLUME).shift().rolling(3,min_periods=1).max()
    m['BOTTOM_BREAK']=m.Close>m.High.where(m.BOTTOM_VOLUME).shift().rolling(3,min_periods=1).min()
    return {'W':w,'D':d,'4H':h4,'1H':hour,'15m':m}

def asof_row(frame,t):
    if frame.empty:return None
    i=frame.index.searchsorted(t,side='right')-1
    return frame.iloc[i] if i>=0 else None

def exit_signal(policy,side,mt,t,entry_at,previous_t=None):
    # t is the decision timestamp (next bar open). Never read that bar OHLC.
    if t<=entry_at:return False
    long=side=='LONG'; sign=1 if long else -1
    h=asof_row(mt['1H'],t); q=asof_row(mt['4H'],t); m=asof_row(mt['15m'],t)
    if h is None or q is None or m is None:return False
    # Direction changes are observed only once when a completed bar becomes available.
    prev=entry_at if previous_t is None else previous_t
    hflip= prev<h.name<=t and bool(h['SAR_FLIP_DOWN' if long else 'SAR_FLIP_UP'])
    qflip= prev<q.name<=t and bool(q['SAR_FLIP_DOWN' if long else 'SAR_FLIP_UP'])
    pflip= prev<q.name<=t and bool(q['P1_FLIP_DOWN' if long else 'P1_FLIP_UP'])
    weak=h.MOM_STATE in (('BULL_WEAK','BEAR_STRONG') if long else ('BEAR_WEAK','BULL_STRONG'))
    vol=prev<m.name<=t and bool(m['TOP_BREAK' if long else 'BOTTOM_BREAK']) and weak
    if policy=='T1_H1_SAR':return hflip
    if policy=='T2_H4_SAR':return qflip
    if policy=='T3_H4_P1':return pflip
    if policy=='T4_VOLUME_H1':return vol
    if policy=='T5_MTF_TRAIL':return qflip or pflip or (vol and h.SAR_DIR==-sign)
    return False

def matched_exit(trade,b,mt,dates,policy,bps,initial_stop,initial_target):
    # All policies start with same actual v0.2 entry, original hard stop, quantity,
    # and maximum holding horizon. Dynamic versions replace fixed profit target.
    at=utc(trade['entry_at']); entry=float(trade['entry']); qty=int(trade['qty']);side=trade['side'];sgn=1 if side=='LONG' else -1
    base_risk=risk_quality(entry,initial_stop,initial_target,side,bps)[0]
    if at not in b.index:return None
    date=b.loc[at,'session']; rank={s:i for i,s in enumerate(dates)}
    if date not in rank:return None
    limit=5 if side=='SHORT' else 7 if trade['sym'] in B else 10
    final=dates[min(rank[date]+limit-1,len(dates)-1)]
    stop=float(initial_stop);target=float(initial_target);favorable=0.; adverse=0.; exit_price=None; reason=None; exit_at=None
    expected=pd.DatetimeIndex([] ,tz='UTC')
    for ds in dates[rank[date]:rank[final]+1]:expected=expected.append(session_grid(pd.Timestamp(ds)))
    previous_t=at
    for t in expected[expected>=at]:
        if t not in b.index:return None
        row=b.loc[t];o=float(row.Open)
        # Gap stop before a discretionary signal, both executed at open.
        if (o<=stop if sgn==1 else o>=stop):exit_price=o;reason='STOP_GAP';exit_at=t+MIN15 if policy=='T0_FIXED' else t;break
        if policy!='T0_FIXED' and exit_signal(policy,side,mt,t,at,previous_t):exit_price=o;reason='SIGNAL_EXIT';exit_at=t;break
        if policy=='T5_MTF_TRAIL' and t>at:
            q=asof_row(mt['4H'],t)
            if q is not None and np.isfinite(q.SAR) and q.SAR_DIR==sgn:
                # Only ratchet after favorable movement at least 1 initial R.
                if sgn*(o-entry)>=base_risk:
                    z=float(q.SAR)
                    if sgn==1 and stop<z<o:stop=z
                    if sgn==-1 and o<z<stop:stop=z
        if policy=='T0_FIXED':hit=exit_on_bar({'stop':stop,'target':target,'side':side},row,bps)
        else:hit=(stop,'STOP') if (row.Low<=stop if sgn==1 else row.High>=stop) else None
        if hit:
            exit_price=float(hit[0]);reason=hit[1];exit_at=t+MIN15
            # No full-bar high/low used after uncertain intrabar exit.
            favorable=max(favorable,sgn*(exit_price-entry),sgn*(o-entry));adverse=max(adverse,-sgn*(exit_price-entry),-sgn*(o-entry));break
        favorable=max(favorable,sgn*((row.High if sgn==1 else row.Low)-entry))
        adverse=max(adverse,-sgn*((row.Low if sgn==1 else row.High)-entry))
        previous_t=t
        if t+MIN15==CAL.session_close(pd.Timestamp(final)):
            exit_price=float(row.Close);reason='TIME' if final!=dates[-1] else 'WINDOW_END';exit_at=t+MIN15;break
    if exit_price is None:return None
    # Include open-gap moves even when exit precedes the bar.
    favorable=max(favorable,sgn*(exit_price-entry));adverse=max(adverse,-sgn*(exit_price-entry))
    fees=(entry+exit_price)*bps/10000+(entry*.03*max(0,(exit_at-at).total_seconds()/86400)/365 if sgn==-1 else 0)
    net=(sgn*(exit_price-entry)-fees)/base_risk
    return {'sym':trade['sym'],'strategy':trade['strategy'],'entry_at':str(at),'exit_at':str(exit_at),'side':side,'reason':reason,'net_r':net,'pnl':net*base_risk*qty,'mfe_r_lower_bound':favorable/base_risk,'mae_r_lower_bound':adverse/base_risk,'giveback_r_lower_bound':(favorable-sgn*(exit_price-entry))/base_risk}

def paired_summary(trades):
    rs=[x['net_r'] for x in trades]; wins=[x for x in rs if x>0];loss=[x for x in rs if x<0]
    return {'n':len(rs),'expectancy_r':float(np.mean(rs)) if rs else None,'win_rate':len(wins)/len(rs) if rs else None,'pf':sum(wins)/-sum(loss) if loss else None,'mean_giveback_r_lower_bound':float(np.mean([x['giveback_r_lower_bound'] for x in trades])) if rs else None}

# v0.4: independent, regular-session early opening experiment. Not live S8.
OPEN_POOL='CRL AXTI NVTS CRCL AEHR TSLA PLTR CRDO ALAB ARM'.split()
OPEN_EXCLUDED={'WOLF':'restructuring history needs identity/adjustment audit','ANT':'provider identity not verified','SPCX':'provider identity not verified','AGLT':'provider identity not verified'}
MIN5=pd.Timedelta(minutes=5)

def opening_sessions(raw,ss):
    out={}
    for s in ss:
        ix=pd.date_range(CAL.session_open(s),CAL.session_close(s),freq='5min',inclusive='left')
        b=raw.reindex(ix)
        if not b.isna().any().any():out[str(s.date())]=b
    return out

def opening_candidates(days,calendar_dates,width):
    if width not in (5,15,30,60):raise ValueError('unsupported opening width')
    n=width//5; history=[]; result=[]; prev_date=None
    for ds in calendar_dates:
        b=days.get(ds)
        if b is None or len(b)<=n:
            prev_date=ds;continue
        block=b.iloc[:n]; o=float(block.Open.iloc[0]); c=float(block.Close.iloc[-1]); high=float(block.High.max()); low=float(block.Low.min()); vol=float(block.Volume.sum()); rng=high-low
        base=float(np.median(history[-20:])) if len(history)>=20 else np.nan
        history.append(vol)
        previous=days.get(prev_date);prev_date=ds
        if previous is None or not np.isfinite(base) or base<=0 or rng<=0:continue
        prior=float(previous.Close.iloc[-1]);gap=o/prior-1; rvol=vol/base
        vwap=float(((block.High+block.Low+block.Close)/3*block.Volume).sum()/vol) if vol>0 else np.nan
        if rvol<2 or c<=o or c<low+.7*rng or c<=vwap:continue
        if gap>=.02:kind='OPEN_CONT'
        elif gap<=-.02 and c>=o+.005*o:kind='OPEN_REV'
        else:continue
        stop=low-.0005*c; risk=c-stop
        if risk<=0 or risk/c>.04:continue
        result.append({'session':ds,'at':block.index[-1]+MIN5,'ref':c,'stop':stop,'target':c+2.5*risk,'risk':risk,'rvol':rvol,'strategy':kind})
    return result

def opening_replay(candidates,by_symbol,dates,delay,bps):
    # One open position, two trades/session, no overnight; chronological next-open execution.
    balance=5000.; peak=balance; dd=0.; trades=[]; skipped=Counter(); pending=defaultdict(list)
    date_set=set(dates)
    for c in candidates:
        if c['session'] not in date_set:continue
        t=c['at']+pd.Timedelta(minutes=delay)
        b=by_symbol[c['sym']].get(c['session'])
        if b is None or t not in b.index or t>=b.index[0]+pd.Timedelta(hours=2):skipped['expired_or_missing']+=1;continue
        pending[(c['session'],t)].append(c)
    for ds in dates:
        idx=pd.date_range(CAL.session_open(pd.Timestamp(ds)),CAL.session_close(pd.Timestamp(ds)),freq='5min',inclusive='left')
        pos=None; count=0; losses=0; day_start=balance; seen=set()
        for t in idx:
            # Existing position first; do not recycle a same-bar intrabar exit into a new fill.
            was_active=pos is not None
            if not was_active and count<2 and losses<2 and day_start-balance<day_start*.005:
                for c in sorted(pending.get((ds,t),[]),key=lambda x:(-x['rvol'],x['sym'])):
                    if c['sym'] in seen:continue
                    b=by_symbol[c['sym']][ds]; x=float(b.loc[t,'Open']); q=risk_quality(x,c['stop'],c['target'],'LONG',bps,days=0)
                    if q is None or q[1]<1.5 or abs(x-c['ref'])>.5*c['risk']:skipped['net_rr_or_chase']+=1;continue
                    budget=min(balance*.0015,max(0,day_start*.005-(day_start-balance)))
                    qty=int(min(budget/q[0],balance/(x*(1+bps/10000))))
                    if qty<=0:skipped['position_size']+=1;continue
                    pos={**c,'entry':x,'entry_at':t,'qty':qty,'initial_risk':q[0],'side':'LONG'};count+=1;seen.add(c['sym']);break
            elif pending.get((ds,t)):skipped['position_or_daily_limit']+=len(pending[(ds,t)])
            if pos is None:continue
            row=by_symbol[pos['sym']][ds].loc[t];hit=exit_on_bar(pos,row,bps)
            if hit is None and t==idx[-1]:hit=(float(row.Close),'EOD')
            if hit is None:continue
            x,reason=hit; net=(x-pos['entry']-(x+pos['entry'])*bps/10000)*pos['qty'];balance+=net;peak=max(peak,balance);dd=max(dd,(peak-balance)/peak);losses+=int(net<0)
            trades.append({'sym':pos['sym'],'strategy':pos['strategy'],'entry_at':str(pos['entry_at']),'exit_at':str(t+MIN5),'reason':reason,'net_r':net/(pos['initial_risk']*pos['qty']),'pnl':net});pos=None
    rs=[t['net_r'] for t in trades];wins=[r for r in rs if r>0];loss=[r for r in rs if r<0]
    return {'n':len(rs),'expectancy_r':float(np.mean(rs)) if rs else None,'win_rate':len(wins)/len(rs) if rs else None,'pf':sum(wins)/-sum(loss) if loss else None,'net_pnl':balance-5000,'realized_drawdown_pct':dd*100,'skipped':dict(skipped),'trades':trades}


def report_md(out):
    def f(x):return 'N/A' if x is None else f'{x:.3f}'
    lines=['# CC Scanner weekend research v0.4','Research only; no orders. Workflow may send Telegram research summary. Not full v10.0 Pro.','',f"Status: {out.get('status','INCOMPLETE')} | Source: {out['source']} | cutoff: {out['cutoff']} | split: {out['split']} | eligible symbols: {len(out['eligible'])} | historical event windows: {out.get('event_windows',0)}",'', 'Technical-only S1–S6 preliminary portfolio variants; separate early opening long-only prototype. The previously inspected holdout is now retrospective validation, NOT an untouched test. Hourly swing entry triggers remain unchanged; opening study is separate. PF is R-weighted; USD PF separately reported in JSON. No historical news, earnings, full macro, full S7/S8, ETH/BTC, or TradingView numerical parity. Historical event guard applies only to supplied ex-ante windows. Costs and short borrow assumed; no locate, margin or dividend modeling. VWAP is a 15m approximation. Drawdown is realized-only. Current watchlist creates selection bias.','', '| Variant | Exit | Delay min | Cost bps/side | Window | Trades | Win rate | Mean net R | PF(R) | PF(USD) | P&L USD | Realized DD % | Unresolved |','|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for r in out['runs']:
        lines.append(f"| {r['variant']} | {r.get('exit_policy','T0_FIXED')} | {r['delay']} | {r['bps']} | {r['window']} | {r['n']} | {f(r['win_rate'])} | {f(r['expectancy_r'])} | {f(r['pf'])} | {f(r.get('pf_usd'))} | {f(r['net_pnl'])} | {f(r['realized_drawdown_pct'])} | {r['unresolved']} |")
    lines+=['','## Rejection counts (validation, 5 bps)','',*[f"- {r['variant']} {r.get('exit_policy','T0_FIXED')} {r['delay']} min: {r['skipped']}" for r in out['runs'] if r['window']=='holdout' and r['bps']==5],'','## Data coverage','',* [f'- {s}: {v}' for s,v in out['coverage'].items()], '', 'Never enable real trade alerts on these results alone. Check missing data, sample sizes, out-of-sample and delay/cost sensitivity, then paper test.']
    lines+=['','## v0.4 opening study', 'Legacy VWAP_ONLY includes a first-hour range midpoint and therefore is NOT an early opening strategy. Dynamic T1 exit has the same assumed notification delay as entry; hard stop remains. Existing conservative portfolio entry-before-exit ordering is unchanged. Opening study is separate long-only regular-session gap continuation/reversal; uses true historical 5m bars if available. No premarket, spread, halt feed, or complete S8 implementation. Fixed 2.5 gross R target is experimental, not resistance forecast. All periods are retrospective.',f"Opening status: {out.get('opening_status','NOT_RUN')}",f"Coverage: {out.get('opening_coverage',{})}",f"Excluded identities: {out.get('opening_excluded',{})}",'| Open window min | Delay min | Cost bps | Period | Trades | Mean R | PF | USD | Realized DD % |','|---:|---:|---:|---|---:|---:|---:|---:|---:|']
    for r in out.get('opening_runs',[]):lines.append(f"| {r['width']} | {r['delay']} | {r['bps']} | {r['window']} | {r['n']} | {f(r['expectancy_r'])} | {f(r['pf'])} | {f(r['net_pnl'])} | {f(r['realized_drawdown_pct'])} |")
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
    out['research_version']='0.4';out['validation_note']='Previously inspected 2026-08-28 onward; not untouched out-of-sample.'
    out['candidate_count']=len(candidates);out['status']='DESCRIPTIVE_ONLY'
    # Re-run actual portfolio selection with dynamic exit (not matched trade sums).
    # Exit delay equals entry delay for T1. T0 uses preplanned stop/target orders.
    for variant,policy in [('BASE','NONE'),('VWAP_ONLY','VWAP_ONLY'),('GUARDED','FULL')]:
        for delay,bps in [(0,5),(15,5),(60,5),(15,15)]:
            for ep in ('T0_FIXED','T1_H1_SAR'):
                for name,ds in [('train',dates[:split]),('holdout',dates[split:])]:
                    r=simulate(candidates,bars,frames,ds,delay,policy=='FULL',bps,flags,gaps,events,opening,guard_policy=policy,exit_policy=ep,exit_delay=delay if ep=='T1_H1_SAR' else 0)
                    out['runs'].append({'variant':variant,'delay':delay,'bps':bps,'window':name,'exit_policy':ep,'exit_delay':delay if ep=='T1_H1_SAR' else 0,**r});print(name,variant,ep,delay,bps,r['n'],r['expectancy_r'],flush=True)
    out['opening_runs']=[];out['opening_coverage']={};out['opening_excluded']=OPEN_EXCLUDED;op_bars={};op_candidates={w:[] for w in (5,15,30,60)}
    cal_dates=[str(s.date()) for s in ss]
    for sym in OPEN_POOL:
        try:
            if a.source=='alpaca':raw5=fetch_alpaca(sym,start,end,'5Min')
            elif a.source=='csv':raw5=validate_bars(pd.read_csv(raw/f'{sym}_5m.csv',index_col=0))
            else:raise ValueError('historical 5m unavailable from this research source')
            data=opening_sessions(raw5,ss); first=next(iter(data),None)
            missing=sum(ds not in data for ds in cal_dates if first is not None and ds>=first)
            out['opening_coverage'][sym]={'complete_sessions':len(data),'missing_after_first':missing,'first':first,'last':next(reversed(data),None)}
            if len(data)<30 or missing>max(2,len(data)*.03):out['opening_coverage'][sym]['excluded']='insufficient complete 5m history';continue
            op_bars[sym]=data
            for w in op_candidates:op_candidates[w].extend({**c,'sym':sym} for c in opening_candidates(data,cal_dates,w))
        except Exception as e:out['opening_coverage'][sym]={'error':str(e)[:160]}
        print('opening 5m',sym,out['opening_coverage'][sym],flush=True)
    out['opening_status']='DESCRIPTIVE_ONLY' if op_bars else 'BLOCKED_NO_QUALIFIED_5M_DATA'
    if op_bars:
        for w,cs in op_candidates.items():
            for delay,bps in [(0,5),(5,5),(15,5),(15,15)]:
                for name,ds in [('train',dates[:split]),('holdout',dates[split:])]:
                    r=opening_replay(cs,op_bars,ds,delay,bps);date_set=set(ds)
                    out['opening_runs'].append({'width':w,'delay':delay,'bps':bps,'window':name,'candidate_count':sum(c['session'] in date_set for c in cs),**r})
                    print('opening',w,delay,bps,name,r['n'],r['expectancy_r'],flush=True)
    (dest/'report.json').write_text(json.dumps(out,indent=2,allow_nan=False));(dest/'report.md').write_text(report_md(out));print('Research report written. No automatic promotion.')

if __name__=='__main__':main()
