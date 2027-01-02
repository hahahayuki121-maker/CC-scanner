"""CC Scanner v10.0 Beta. Observation and PAPER simulation only.
Shared signal/indicator functions: frozen weekend v0.5. No broker orders.
Public-state deployment: only synthetic positions, user-supplied ticker names,
notifications and derived audit records; never secrets, actual holdings or raw bars.
"""
import argparse, json, math, os, re, time, hashlib, copy, html
from pathlib import Path
from collections import Counter
import pandas as pd
import numpy as np
import requests
import cc_weekend_research as r

VERSION='10.0-beta.3.1'; ROOT=Path(__file__).resolve().parent
STATE=ROOT/'cc_beta_state.json'; WATCH=ROOT/'cc_watchlist.json'
PROFILES={'VWAP_BASE':('VWAP_ONLY',False),'VWAP_MTF':('VWAP_ONLY',True),'GUARDED_BASE':('FULL',False)}
EXCLUDED={'00662':'台股資料源未接','BTC':'獨立加密監控','ANT':'身分待核','SPCX':'身分待核','AGLT':'身分待核','WOLF':'重整待核'}
BPS=5; MAX_AGE=pd.Timedelta(minutes=60); STEP=r.MIN15
NEW_DEFAULT='PAYS NET SAIL FFIV OKTA ZETA FROG MANH SHOP AMZN'.split()

def now():return pd.Timestamp.now(tz='UTC')
def ts(x):return r.utc(x)
def stamp(x):return ts(x).isoformat()
def fmt(x,n=2):return f'{x:.{n}f}' if x is not None and math.isfinite(float(x)) else 'N/A'
def load(path):return json.loads(path.read_text())
def write(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n');tmp.replace(path)
def initial():return {'schema':1,'version':VERSION,'cursor':None,'seen':{},'outbox':{},'delivered':{},'reviews':{},'portfolios':{k:{'balance':5000.,'positions':{},'pending':{},'trades':[],'last_exit':{},'daily':{},'skips':{}} for k in PROFILES},'crypto':{},'last_run':None}
def check_state(s):
    if s.get('schema')!=1 or s.get('version') not in (VERSION,'10.0-beta.1','10.0-beta.2','10.0-beta.3') or set(s.get('portfolios',{}))!=set(PROFILES):raise ValueError('state schema/version mismatch; do not reset ledger')
    # Compatible schema: preserve every ledger, cursor, outbox and acknowledgement.
    s['version']=VERSION
    return s

def add_watch(w,value,t):
    syms=list(dict.fromkeys(x for x in re.split(r'[,\s]+',value.upper().strip()) if x))
    if len(syms)>10 or any(not re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,9}',x) for x in syms):raise ValueError('最多10個合法美股代號')
    for sym in syms:
        if sym not in r.POOL and sym not in w['extras']:
            if len(w['extras'])>=60:raise ValueError('新增股池上限60；請人工整理')
            w['extras'][sym]={'added_at':stamp(t),'status':'OBSERVE_ONLY'}
    return [x for x in syms if x in w['extras']]

def emit(s,key,message,t,priority=None,group=None):
    if key in s['seen']:return
    s['seen'][key]=stamp(t)
    urgent=priority=='urgent' or (priority is None and key.startswith(('fill:','exit:','sar:','freeze:','revised:','market-failure:','crypto-error:')))
    if group:
        g='merged:'+hashlib.sha256((group+'|'+stamp(t)).encode()).hexdigest()[:24]
        if g in s['outbox'] and not s['outbox'][g].get('part',0):
            item=s['outbox'][g];item['text']+='\n━━━━━━━━━━━━━\n'+message;item['aliases'].append(key);item['silent']=item['silent'] and not urgent;return
        if g not in s['seen']:
            s['seen'][g]=stamp(t);s['outbox'][g]={'text':message,'at':stamp(t),'silent':not urgent,'aliases':[key]};return
    s['outbox'][key]={'text':message,'at':stamp(t),'silent':not urgent}

# Telegram supports bold and monospace, not arbitrary font colors.  Escape all
# external strings before applying our own formatting; preserve plain text in state.
def rich_text(text):
    result=[]
    for i,line in enumerate(text.split('\n')):
        x=html.escape(line,quote=False)
        if i==0 or line.startswith(('🎫','🟢','🔴','🛡️','📋','📗','📘','⚠️','🌅','🔔','📡','🇺🇸','₿','🧪')):x='<b>'+x+'</b>'
        elif line.startswith(('💰','📊','🧱','🎯','⏰')):
            x=re.sub(r'(?<![\w;])[-+−]?\$?\d[\d,.]*(?:%|R|x|m)?',lambda m:'<code>'+m.group(0)+'</code>',x)
        result.append(x)
    return '\n'.join(result)

def split_message(text,limit=3000):
    # Measure UTF-16 units (emoji occupy 2) and retain every character.
    chunks=[];buf='';size=0
    for line in text.splitlines(keepends=True):
        for ch in line:
            n=2 if ord(ch)>65535 else 1
            if size+n>limit:chunks.append(buf);buf='';size=0
            buf+=ch;size+=n
        if size>=limit:chunks.append(buf);buf='';size=0
    if buf or not chunks:chunks.append(buf)
    return chunks

def headers():
    if not os.getenv('ALPACA_KEY') or not os.getenv('ALPACA_SECRET'):raise ValueError('missing Alpaca credentials')
    return {'APCA-API-KEY-ID':os.environ['ALPACA_KEY'],'APCA-API-SECRET-KEY':os.environ['ALPACA_SECRET']}

def fetch_batch(symbols,start,end):
    # Reuse the v0.5 per-symbol endpoint. Each ticker has its own pagination
    # budget; a failure can never discard the other seven tickers in a batch.
    headers();result={};errors={}
    for sym in dict.fromkeys(symbols):
        try:
            d=r.fetch_alpaca(sym,ts(start),ts(end))
            d=d[(d.index>=start)&(d.index+STEP<=end)]
            if d.empty:raise ValueError('NO_CLOSED_BARS')
            result[sym]=d
        except Exception as e:
            errors[sym]=str(e)[:100] if isinstance(e,ValueError) else type(e).__name__
    return result,errors

def indices_ready(bars,t):
    return all(k in bars and t in bars[k].index for k in r.INDEX)

def expected_grid(ss,cut):
    grids=[r.session_grid(x) for x in ss]; idx=grids[0].append(grids[1:]) if grids else pd.DatetimeIndex([],tz='UTC')
    return idx[idx+STEP<=cut]

def regular_live(raw,ss,cut):
    good=[];missing=[];first=False
    for sess in ss:
        g=r.session_grid(sess);g=g[g+STEP<=cut]
        if not len(g):continue
        b=raw.reindex(g);bad=b.isna().any(axis=1)
        if bad.any():
            if first or sess==ss[-1]:missing.append(str(sess.date()))
            # no synthetic fill; do not bridge within-session holes
            continue
        first=True;b['session']=str(sess.date());b['slot']=np.arange(len(g));good.append(b)
    if not good:raise ValueError('NO_COMPLETE_PREFIX')
    return pd.concat(good),missing

def live_features(b,cut):
    d,h=r.features(b)
    complete=[s for s in d.index if r.CAL.session_close(pd.Timestamp(s))<=cut]
    d=d.loc[complete]
    def closed(row,width):
        start=r.CAL.session_open(pd.Timestamp(row.session))+pd.Timedelta(minutes=int(row.bucket)*width)
        return row.name==min(start+pd.Timedelta(minutes=width),r.CAL.session_close(pd.Timestamp(row.session)))
    h=h.loc[[closed(x,60) for _,x in h.iterrows()]]
    mt=r.mtf_features(b,d,h)
    # mtf_features's last 4H group may represent a still-forming candle.
    valid=set()
    for s,g in b.groupby('session'):
        op=r.CAL.session_open(pd.Timestamp(s));cl=r.CAL.session_close(pd.Timestamp(s))
        for k,gg in g.groupby(g.slot//16):
            end=min(op+pd.Timedelta(hours=4*(int(k)+1)),cl)
            if gg.index[-1]+STEP==end:valid.add(end)
    mt['4H']=mt['4H'].loc[mt['4H'].index.isin(valid)]
    return (d,h),mt

def classify(d):
    if len(d)<55:return 'INSUFFICIENT_HISTORY',None,None
    atr=float((d.ATR/d.Close).tail(20).median());dv=float((d.Close*d.Volume).tail(20).median())
    if not np.isfinite([atr,dv]).all():return 'INSUFFICIENT_HISTORY',None,None
    return ('HIGH_VOL' if atr>=.04 or dv<10_000_000 else 'STANDARD'),atr,dv

def pre_snapshot(raw,d,ss,ds,cut):
    op=r.CAL.session_open(pd.Timestamp(ds));offset=min(pd.Timedelta(minutes=-30),cut-op)
    if offset<pd.Timedelta(minutes=-45):return None
    offset=pd.Timedelta(minutes=-45 if offset<pd.Timedelta(minutes=-30) else -30)
    prior=[];out=None
    for sess in ss:
        sid=str(sess.date());p=r.last_daily(d,sid);op0=r.CAL.session_open(sess);end=op0+offset
        if p is None or end>cut:continue
        b=raw[(raw.index>=op0-pd.Timedelta(hours=5,minutes=30))&(raw.index+STEP<=end)]
        if b.empty:continue
        vol=float(b.Volume.sum());dv=float((b.Close*b.Volume).sum());recent=b.index[-1]+STEP>=end-STEP
        baseline=float(np.median(prior[-20:])) if len(prior)>=10 else 0.
        if sid==ds:
            out={'adequate':len(b)>=8 and recent and dv>=500000 and baseline>0 and vol>0,'rvol':vol/baseline if baseline else None,'gap':float(b.Close.iloc[-1]/p.Close-1),'dollar_volume':dv,'at':stamp(end)}
        if len(b)>=8 and recent and vol>0:prior.append(vol)
    return out

TF=('W','D','4H','1H','15m')
MOM_ZH={'BULL_STRONG':'多頭增強','BULL_WEAK':'多頭減弱','BEAR_STRONG':'空頭增強','BEAR_WEAK':'空頭減弱','UNKNOWN':'未知'}
STRATEGY_ZH={'S1':'趨勢回測','S2':'跌深反彈','S3':'放量突破','S4':'防禦輪動','S5':'反彈失敗','S6':'跌破回測'}
PROFILE_ZH={'VWAP_BASE':'一般波段','VWAP_MTF':'多週期波段','GUARDED_BASE':'嚴格風控波段'}
CLASS_ZH={'HIGH_VOL':'高波動','STANDARD':'一般波動','INSUFFICIENT_HISTORY':'歷史不足'}
REASON_ZH={'net_rr':'盈虧比不足','opening_reversal_or_unknown':'開盤區間／VWAP未通過','outside_entry_band':'超出參考區間','mtf_warmup':'多週期暖機不足','position_size':'倉位不足','portfolio_conflict_or_daily_cap':'持倉衝突／每日上限','market_or_symbol_shock':'市場或個股異動','unknown_guard_data':'風控資料不足'}
def localtime(t):return ts(t).tz_convert('Asia/Taipei').strftime('%Y-%m-%d %H:%M')
def finite(v):
    try:return float(v) if math.isfinite(float(v)) else None
    except (TypeError,ValueError):return None
def direction(v):return '多' if v==1 else '空' if v==-1 else '未知'
def tf_snapshot(mt,t):
    out={}
    for k in TF:
        x=r.asof_row(mt[k],t)
        if x is None or finite(x.get('MOM')) is None or x.get('P1_DIR',0)==0 or x.get('SAR_DIR',0)==0:
            out[k]={'ready':False};continue
        out[k]={'ready':True,'at':stamp(x.name),'p1':int(x.P1_DIR),'sar':int(x.SAR_DIR),'mom':str(x.MOM_STATE)}
    return out
def tf_text(k,z):
    if not z.get('ready'):return f'{k} ⚪ 暖機不足'
    p='🟢' if z['p1']==1 else '🔴';sar='🟢' if z['sar']==1 else '🔴'
    mom={'BULL_STRONG':'🟢','BULL_WEAK':'🟢','BEAR_STRONG':'🔴','BEAR_WEAK':'🟠'}.get(z['mom'],'⚪')
    return f'{k} {p}P1{direction(z["p1"])}｜{mom}{MOM_ZH.get(z["mom"],"未知")}｜{sar}SAR{direction(z["sar"])}'

def context(mt,t):return '\n'.join(tf_text(k,z) for k,z in tf_snapshot(mt,t).items())
def price_levels(d,h,price):
    # Observed structural levels, not a trading signal. No artificial target.
    levels=[]
    for frame in (d.tail(20),h.tail(20)):
        if len(frame):levels.extend([finite(frame.Low.min()),finite(frame.High.max())])
    if len(d):levels.extend(finite(d.iloc[-1].get(k)) for k in ('MA20','MA50','P1','SAR'))
    levels=[x for x in levels if x is not None and x>0]
    return max((x for x in levels if x<price),default=None),min((x for x in levels if x>price),default=None)
def diagnostic(sym,frame,mt,bar,cut,errors,missing,latest,active):
    if sym in errors or frame is None or mt is None or bar is None:
        return {'status':'資料異常','reason':errors.get(sym,'未取得行情'),'at':stamp(cut),'active':False,'tf':{k:{'ready':False} for k in TF}}
    d,h=frame;tf=tf_snapshot(mt,cut);price=float(bar.Close.iloc[-1]);at=bar.index[-1]+STEP
    typ,atr,dv=classify(d);day=d.iloc[-1];sup,res=price_levels(d,h,price);ma=finite(day.MA20);bias=price/ma-1 if ma and ma>0 else None
    dayatr=finite(day.ATR);bias_atr=(price-ma)/dayatr if ma and dayatr and dayatr>0 else None
    w,q,hr,m=(tf[k] for k in ('W','4H','1H','15m'));daily=tf['D'];rs=finite(day.get('RSI'))
    ready=all(z['ready'] for z in tf.values());status='等待確認';why='尚無明確方向；等待1H SAR及15m動能確認'
    if not ready:status='暖機不足';why='缺 '+','.join(k for k,z in tf.items() if not z['ready'])+'；僅觀察，無完整多週期資格'
    elif daily['p1']==1 and hr['sar']==1 and q['mom']!='BEAR_STRONG':status='趨勢偏強';why='等待回測支撐或放量突破；仍須通過進場及盈虧比檢查'
    elif (rs is not None and rs<40) or (bias_atr is not None and bias_atr<=-1):status='跌深觀察';why='等待1H SAR翻多、動能回升及合理盈虧比'
    elif daily['p1']==1 and hr['sar']==-1:status='等待回測';why='日線偏多、1H SAR偏空；等待重新轉強'
    elif daily['p1']==-1 and hr['sar']==-1:status='趨勢偏弱';why='日線及1H SAR偏空；觀察止跌，不是做空指令'
    if missing:why+=f'；歷史缺漏{len(missing)}日'
    heat='未知' if bias_atr is None else '🥵偏熱' if bias_atr>=2 else '🥶偏冷' if bias_atr<=-2 else '正常區間'
    return {'status':status,'reason':why,'at':stamp(at),'price':price,'class':typ,'atr_pct':atr,'dollar_volume':dv,'history_sessions':len(d),'missing_sessions':len(missing),'tf':tf,'support':sup,'resistance':res,'bias':bias,'bias_atr':bias_atr,'heat':heat,'rsi':rs,'active':bool(active),'ready':ready,'latest':bool(bar.index[-1]==latest)}
def review_stats(z,gate='BASE'):
    rows=[x for x in z.get('runs',[]) if x['gate']==gate and x['delay']==15 and x['bps']==5]
    n=sum(x['n'] for x in rows);u=sum(x['unresolved'] for x in rows)
    avg=sum(x['n']*x['expectancy_r'] for x in rows if x['n'] and x['expectancy_r'] is not None)/n if n and all(x['expectancy_r'] is not None for x in rows if x['n']) else None
    return n,avg,u

def review_line(sym,z):
    if not z or z.get('status')!='OBSERVE_ONLY':return f'{sym}｜歷史審查未完成／資料缺漏'
    n,avg,u=review_stats(z);mn,_,mu=review_stats(z,'MTF');p=Counter()
    for x in z.get('runs',[]):
        if x['gate']=='BASE' and x['delay']==15 and x['bps']==5:p.update(x['skipped'])
    top=REASON_ZH.get(p.most_common(1)[0][0],'其他限制') if p else '未記錄' if not z.get('runs') else '無'
    label='樣本不足' if n<30 else '仍需樣本外驗證'
    if u or mu:label+='／有未結算'
    avg_txt=f'{avg:+.2f}R' if avg is not None else '無績效可估'
    return f'{sym}｜{CLASS_ZH.get(z.get("class"),"未分類")}｜{z.get("history_sessions",0)}交易日｜一般{n}筆 {avg_txt}｜多週期{mn}筆｜{label}｜主要限制：{top}'
def detail_text(sym,z,review=None):
    at=localtime(z['at']) if z.get('at') else '未知';lines=[f'🇺🇸 🟡 [{z["status"]}] {sym}']
    if z.get('price') is not None:
        bias=z.get('bias');bias_txt='未知' if bias is None else f'{bias:+.2%}'
        atr=z.get('atr_pct');atr_txt='未知' if atr is None else f'{atr:.2%}'
        lines.extend([f'💰 收盤 {fmt(z["price"])}｜EMA20乖離 {bias_txt} {z["heat"]}',f'📊 RSI {fmt(z.get("rsi"),1)}｜日ATR {atr_txt}｜{CLASS_ZH.get(z.get("class"),"未知")}',f'🧱 支撐 {fmt(z["support"])}｜🎯 壓力 {fmt(z["resistance"])}（參考）'])
    lines.append('━━━━━━━━━━━━━');lines.extend(tf_text(k,z['tf'][k]) for k in TF)
    lines.append('━━━━━━━━━━━━━');lines.append('🎫 [等待] '+z['reason']);lines.append('原有模擬候選池；仍須驗證進場／市場風控' if z.get('active') and z.get('ready') else '僅觀察；不安排模擬新單')
    if review:
        lines.append('📊 歷史：'+review_line(sym,review))
    else:lines.append('歷史：未保存此股獨立策略統計，不代表零交易')
    lines.extend([f'⏰ {at} TWN｜延遲SIP／最後已收RTH K線','未核對TV；上述為行情診斷，非買賣指令。']);return '\n'.join(lines)

def grouped_notice(s,key,header,rows,t,limit=3200):
    # Split before Telegram truncation, never discard the remaining tickers.
    parts=[];buf=header
    for line in rows:
        if len(buf)+len(line)+1>limit and buf!=header:parts.append(buf);buf=header
        buf+='\n'+line
    if buf!=header or not parts:parts.append(buf)
    for i,body in enumerate(parts):emit(s,f'{key}:{i}',body+f'\n({i+1}/{len(parts)})' if len(parts)>1 else body,t)
def overview_lines(diag,latest,heading='等待'):
    ready=sum(z.get('ready',False) for z in diag.values());counts={k:sum(z.get('tf',{}).get(k,{}).get('ready',False) for z in diag.values()) for k in TF}
    labels=('跌深觀察','等待回測','趨勢偏強');chosen=[]
    for label in labels:
        for sym,z in diag.items():
            if z.get('status')==label and len(chosen)<5:chosen.append((sym,z))
    lines=[f'⏰ {localtime(latest+STEP)} TWN｜延遲SIP','🟢 有效新交易機會：未確認（本頁僅技術診斷）','━━━━━━━━━━━━━','🟡 優先觀察']
    lines.extend(f'• {sym}｜{z["status"]}｜{z["reason"]}' for sym,z in chosen)
    if not chosen:lines.append('無符合觀察分類')
    lines.extend([f'⚪ 其餘 {len(diag)-len(chosen)} 檔：等待／觀察',f'🛡️ 五週期就緒 {ready}/{len(diag)}｜'+' '.join(f'{k} {n}/{len(diag)}' for k,n in counts.items()),'🎫 [等待] 不把趨勢偏強視為買訊。TV未核對。'])
    return lines

def diagnostic_reports(s,w,syms,frames,mt,bars,cut,errors,missing,latest,t,reviewed):
    old_summary=s.get('diagnostic_summary_version')
    diag={sym:diagnostic(sym,frames.get(sym),mt.get(sym),bars.get(sym),cut,errors,missing.get(sym,[]),latest,sym in r.ACTIVE) for sym in syms};s['diagnostics']=diag
    ds=str(latest.tz_convert('America/New_York').date())
    # Only one upgrade overview; normal sessions use the 3 planned summaries.
    if old_summary!=VERSION:
        grouped_notice(s,f'overview:{VERSION}:{ds}','📋 CC Scanner · 股池總覽',overview_lines(diag,latest),t);s['diagnostic_summary_version']=VERSION
    names=list(dict.fromkeys((list(w['extras']) if old_summary!=VERSION else [])+list(reviewed)))
    if names:
        rows=[]
        for sym in names:
            z=diag.get(sym,{});rows.append(f'• {sym}｜{z.get("status","資料待確認")}｜收盤 {fmt(z.get("price"))}\n  🎫 [等待] {z.get("reason","資料待確認")}\n  '+review_line(sym,s['reviews'].get(sym)))
        grouped_notice(s,f'review-summary:{VERSION}:{t.date()}:{hashlib.sha256("|".join(names).encode()).hexdigest()[:10]}',f'📋 CC Scanner · 新股審查\n⏰ {localtime(latest+STEP)} TWN｜僅觀察',rows,t)

def query_diagnostics(s,value,t):
    symbols=list(dict.fromkeys(x for x in re.split(r'[,\s]+',value.upper().strip()) if x))
    if len(symbols)>10 or any(not re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,9}',x) for x in symbols):raise ValueError('最多10個股票代號')
    if not symbols:symbols=['MU','NVDA','QQQ']
    rows=[]
    for sym in symbols:
        z=s.get('diagnostics',{}).get(sym)
        rows.append(detail_text(sym,z,s.get('reviews',{}).get(sym)) if z else f'{sym}｜無已保存診斷；先執行 scan（不新增股池）')
    grouped_notice(s,f'diagnose:{stamp(t)}','🔍 指定股票診斷｜使用最近已保存快照，非即時',rows,t)

def should_scan(s,w,t,mode,scheduled,requested):
    if mode in ('review','history') or requested:return True
    if mode!='scan':return False
    et=t.tz_convert('America/New_York');ds=pd.Timestamp(et.date());minute=et.hour*60+et.minute
    if r.CAL.is_session(ds) and 8*60+55<=minute<=17*60:return True
    # Scheduled crypto-only off-hours, except a needed final RTH catch-up or first diagnostic.
    last=s.get('last_run') or {};cut=(t-pd.Timedelta(minutes=16)).floor('15min')
    grid=expected_grid(r.sessions(cut-pd.Timedelta(days=10),cut),cut)
    if not len(grid):return False
    if last.get('version')!=VERSION or not s.get('diagnostics'):return not scheduled
    if last.get('rth_latest')!=stamp(grid[-1]):return True
    if any(x not in s.get('reviews',{}) for x in w['extras']):return True
    if last.get('errors') or not last.get('index_ready'):return not scheduled
    return False

def eligible_entry(c,p,t,bar,flags,gaps,opening,mt):
    sym=c['sym'];x=float(bar.Open); q=r.risk_quality(x,c['stop'],c['target'],c['side'],BPS)
    if q is None or q[1]<(2.5 if sym in r.B else 2.):return None,'net_rr'
    if abs(x-c['ref'])>.5*c['atr']:return None,'outside_entry_band'
    levels=opening.get((sym,t))
    if levels is None or x<max(levels):return None,'opening_reversal_or_unknown'
    policy,mtf=PROFILES[p]
    if policy=='FULL':
        req=r.INDEX if sym in r.CHIP or sym in r.INDEX else ['QQQ','SPY']
        if any((z,t) not in flags for z in req) or (sym,bar.session) not in gaps:return None,'unknown_guard_data'
        if any(flags[z,t] for z in req) or gaps[sym,bar.session]:return None,'market_or_symbol_shock'
    if mtf:
        ok,reason=r.mtf_entry_check(c,t,mt[sym])
        if not ok:return None,reason
    return q,'ok'

def skip(p,reason):p['skips'][reason]=p['skips'].get(reason,0)+1

EXIT_ZH={'STOP_GAP':'跳空停損','STANDING_STOP_MODEL':'硬停損','SAR_OBSERVED_EXIT':'SAR翻空出場','TIME':'持倉期限'}
def settle(s,name,p,sym,x,t,reason,observed):
    pos=p['positions'].pop(sym);pnl=((x-pos['entry'])-(pos['entry']+x)*BPS/10000)*pos['qty'];p['balance']+=pnl
    trade={**pos,'exit':x,'exit_at':stamp(t),'net_r':pnl/(pos['risk']*pos['qty']),'pnl':pnl,'reason':reason};p['trades'].append(trade);p['last_exit'][sym]=stamp(t)
    emit(s,f'exit:{name}:{pos["id"]}',f'🔴 [模擬出場] {sym}｜{EXIT_ZH.get(reason,reason)}\n💰 {fmt(x)}｜{fmt(trade["net_r"])}R｜USD {fmt(pnl)}\n🛡️ {PROFILE_ZH.get(name,name)}｜⏰ {localtime(t)} TWN｜非真實成交',observed,group=f'exit:{sym}:{stamp(t)}')

def process_bar(s,name,p,t,bars,frames,mt,flags,gaps,opening,observed):
    ds=str(t.tz_convert('America/New_York').date())
    # Process existing positions first. Missing path freezes the affected position.
    for sym,pos in list(p['positions'].items()):
        if pos.get('frozen'):continue
        if sym not in bars or t not in bars[sym].index:
            pos['frozen']='DATA_GAP';emit(s,f'freeze:{name}:{pos["id"]}',f'🔴 [風險] {sym}｜{PROFILE_ZH.get(name,name)} 模擬持倉資料缺漏，未結算；需人工核對',observed,group=f'freeze:{sym}');continue
        row=bars[sym].loc[t];o=float(row.Open)
        if o<=pos['stop']:settle(s,name,p,sym,o,t,'STOP_GAP',observed);continue
        if pos.get('exit_due') and t>=ts(pos['exit_due']):settle(s,name,p,sym,o,t,'SAR_OBSERVED_EXIT',observed);continue
    due=[]
    for key,c in list(p['pending'].items()):
        if t<ts(c['due']):continue
        del p['pending'][key]
        if t>ts(c['due']) or t-ts(c['at'])>MAX_AGE or c['session']!=ds:skip(p,'expired');continue
        sym=c['sym']
        if not indices_ready(bars,t):skip(p,'missing_market_index_bar');continue
        if sym not in bars or t not in bars[sym].index:skip(p,'missing_entry_bar');continue
        row=bars[sym].loc[t];q,reason=eligible_entry(c,name,t,row,flags,gaps,opening,mt)
        if q is None:skip(p,reason);continue
        due.append((q[1],key,c,q[0],row))
    for rr,key,c,risk,row in sorted(due,key=lambda a:(-a[0],a[1])):
        sym=c['sym'];x=float(row.Open)
        if len(p['positions'])>=2 or any(r.same_group(sym,k) for k in p['positions']) or p['daily'].get(ds,0)>=2 or (sym in p['last_exit'] and t<ts(p['last_exit'][sym])+pd.Timedelta(hours=1)):
            skip(p,'portfolio_conflict_or_daily_cap');continue
        available=max(0,p['balance']-sum(a['entry']*a['qty'] for a in p['positions'].values())); remaining=max(0,p['balance']*.01-sum(a['risk']*a['qty'] for a in p['positions'].values()))
        budget=min(remaining,p['balance']*(.0015 if sym in r.B else .0025));qty=int(min(budget/risk,available/(x*(1+BPS/10000))))
        if qty<=0:skip(p,'position_size');continue
        pos={**c,'id':key,'entry':x,'entry_at':stamp(t),'entry_session':ds,'risk':risk,'qty':qty,'anchor_at':stamp(t),'anchor_close':float(row.Close)}
        p['positions'][sym]=pos;p['daily'][ds]=p['daily'].get(ds,0)+1
        emit(s,f'fill:{name}:{key}',f'📗 [紙上成交紀錄] {sym}｜{STRATEGY_ZH.get(c["strategy"],c["strategy"])}\n💰 {fmt(x)} × {qty}｜淨RR {fmt(rr)}R\n🛡️ 停損 {fmt(c["stop"])}｜{PROFILE_ZH.get(name,name)}\n⏰ 模擬成交 {localtime(t)} TWN｜歷史成交回報，非當下買訊',observed,priority='routine',group=f'fill:{sym}:{stamp(t)}')
    # Only after open-time decisions: intrabar stops and end-of-day exits.
    # Never free capital at the opening using a stop that occurred later in that bar.
    for sym,pos in list(p['positions'].items()):
        if pos.get('frozen'):continue
        row=bars[sym].loc[t]
        if row.Low<=pos['stop']:
            settle(s,name,p,sym,pos['stop'],t+STEP,'STANDING_STOP_MODEL',observed);continue
        n=len(r.sessions(pos['entry_session'],ds));limit=7 if sym in r.B else 10
        if n>=limit and t+STEP==r.CAL.session_close(pd.Timestamp(ds)):
            settle(s,name,p,sym,float(row.Close),t+STEP,'TIME',observed);continue
        pos['anchor_at']=stamp(t);pos['anchor_close']=float(row.Close)

def future_slot(t):return (t+pd.Timedelta(minutes=2)).ceil('15min')

def preview_quality(c,observed,cut,bars,mt,flags,gaps):
    # Closed-bar snapshot only; no future open or future fills. Require the
    # original RR/price-band/opening filter using the observed close as a proxy.
    sym=c['sym'];b=bars.get(sym)
    if b is None or b.empty:return None
    day=b[(b.session==c['session'])&(b.index+STEP<=cut)]
    if len(day)<4 or day.index[-1]+STEP!=cut:return None
    price=float(day.Close.iloc[-1]);q=r.risk_quality(price,c['stop'],c['target'],c['side'],BPS)
    if q is None or q[1]<(2.5 if sym in r.B else 2.) or abs(price-c['ref'])>.5*c['atr']:return None
    vol=float(day.Volume.sum())
    if vol<=0:return None
    vwap=float((((day.High+day.Low+day.Close)/3)*day.Volume).sum()/vol);mid=float((day.High.iloc[:4].max()+day.Low.iloc[:4].min())/2)
    if price<max(vwap,mid):return None
    # MTF is informational here; actual fill still uses original profile rules.
    ok,_=r.mtf_entry_check(c,cut,mt[sym]);return price,q[1],ok,max(vwap,mid),q[0]

def enqueue(s,c,mt,observed,cut,bars=None,flags=None,gaps=None):
    c={**c,'at':stamp(c['at'])};sym=c['sym'];key=f'{sym}:{c["strategy"]}:{c["at"]}';due=future_slot(observed)
    if key in s['seen']:return
    age=(observed-ts(c['at'])).total_seconds()/60;strategy=STRATEGY_ZH.get(c['strategy'],c['strategy'])
    active=sym in r.ACTIVE and c['strategy'] in ('S1','S2') and c['side']=='LONG'
    timely=active and due-ts(c['at'])<=MAX_AGE and due<r.CAL.session_close(pd.Timestamp(c['session'])) and str(due.tz_convert('America/New_York').date())==c['session']
    if timely:
        for name,p in s['portfolios'].items():p['pending'][key]={**c,'due':stamp(due),'observed':stamp(observed)}
    quality=preview_quality(c,observed,cut,bars,mt,flags,gaps) if timely and bars is not None else None
    if quality:
        price,rr,mtok,floor,risk=quality
        p=s['portfolios']['VWAP_BASE'];available=max(0,p['balance']-sum(a['entry']*a['qty'] for a in p['positions'].values()));remaining=max(0,p['balance']*.01-sum(a['risk']*a['qty'] for a in p['positions'].values()))
        budget=min(remaining,p['balance']*(.0015 if sym in r.B else .0025))
        if len(p['positions'])>=2 or any(r.same_group(sym,k) for k in p['positions']) or p['daily'].get(c['session'],0)>=2 or (sym in p['last_exit'] and due<ts(p['last_exit'][sym])+pd.Timedelta(hours=1)) or min(budget/risk,available/(price*(1+BPS/10000)))<1:quality=None
    if quality:
        lo=c['ref']-.5*c['atr'];hi=c['ref']+.5*c['atr']
        # RR-valid upper limit, not merely the original ATR tolerance. Algebra
        # uses the same fee-inclusive long formula as risk_quality.
        k=2.5 if sym in r.B else 2.;fee=BPS/10000;max_rr=((1-fee)*c['target']+k*(1-fee)*c['stop'])/((1+fee)*(1+k))
        lo=max(lo,c['stop'],floor);hi=min(hi,max_rr)
        msg=f'🇺🇸 🟢 [{strategy}｜進場候選] {sym}\n💰 參考現價 {fmt(price)}｜淨RR {fmt(rr)}R\n🎯 價格參考帶 {fmt(lo)}～{fmt(hi)}｜壓力 {fmt(c["target"])}\n🛡️ 初始停損 {fmt(c["stop"])}｜1H SAR動態出場\n━━━━━━━━━━━━━\n'+context(mt[sym],cut)+f'\n🎫 [候選，待重驗] 一般波段快照通過；MTF {"通過" if mtok else "未通過"}。尚須實際開盤價格、倉位與風控重驗。\n⏰ 訊號 {localtime(c["at"])}｜觀測 {localtime(observed)}｜延遲 {age:.0f}m；行情 {localtime(cut)} TWN\nBeta紙上研究／TV未核對，非成交。'
        emit(s,key,msg,observed,priority='urgent',group=f'candidate:{sym}')
    else:
        # Research, stale or failed precheck: record for summary, never ping.
        s['seen'][key]=stamp(observed)
        watch=s.setdefault('notice_watch',{});watch[sym]={'at':stamp(observed),'strategy':strategy,'reason':'等待價格／風控重驗' if timely else '觀察或逾時，不追價'}

def audit_anchors(s,bars,t):
    for name,p in s['portfolios'].items():
        for sym,pos in p['positions'].items():
            a=ts(pos['anchor_at']);b=bars.get(sym)
            if b is not None and ((a>=b.index[0] and a not in b.index) or (a in b.index and abs(float(b.loc[a,'Close'])/pos['anchor_close']-1)>.005)):
                pos['frozen']='REVISED_OR_SPLIT';emit(s,f'revised:{name}:{pos["id"]}',f'🔴 [風險] {sym} 歷史價格變更（可能拆股／資料修正），{PROFILE_ZH.get(name,name)}模擬持倉凍結',t,group=f'revised:{sym}')

def review(s,w,sym,bars,frames,mt,flags,gaps,opening,t):
    d,_=frames[sym];typ,atr,dv=classify(d); dates=list(frames['SPY'][0].index)[55:];split=int(len(dates)*.7)
    cs=r.candidate_rows(frames,[sym]); results=[]
    if split>=5 and len(dates)-split>=5 and typ!='INSUFFICIENT_HISTORY':
        for label,ds in [('earlier',dates[:split]),('recent',dates[split:])]:
            for gate in ('BASE','MTF'):
                for delay,bps in ((15,5),(60,5),(15,15)):
                    z=r.simulate(cs,bars,frames,ds,delay,False,bps,flags,gaps,[],opening,rr_floor=2.5 if typ=='HIGH_VOL' else 2.,guard_policy='VWAP_ONLY',exit_policy='T1_H1_SAR',exit_delay=delay,additional_gate=r.extra_gate('MTF',mt,{}) if gate=='MTF' else None)
                    results.append({'window':label,'gate':gate,'delay':delay,'bps':bps,**{k:z[k] for k in ('n','expectancy_r','pf','net_pnl','unresolved','skipped')}})
    s['reviews'][sym]={'at':stamp(t),'class':typ,'atr_pct':atr,'dollar_volume':dv,'candidates':len(cs),'status':'OBSERVE_ONLY','runs':results,'history_sessions':len(d)}
    w['extras'][sym]['status']='OBSERVE_ONLY_REVIEWED'

def historical_week(s,bars,frames,mt,t,force=False):
    # Reuse this run's bars. No additional API downloads. Fixed stock pool only.
    if not all(k in frames for k in r.INDEX):return
    end=frames['SPY'][0].index[-1];week=pd.Timestamp(end).isocalendar();key=f'{week.year}-{week.week}'
    if not force and s.get('historical',{}).get('key')==key:return
    dates=[x for x in frames['SPY'][0].index if pd.Timestamp(x)>=pd.Timestamp(end)-pd.Timedelta(days=89)]
    if len(dates)<5:return
    syms=[x for x in r.ACTIVE if x in frames]
    cs=[c for c in r.candidate_rows(frames,syms) if c['strategy'] in ('S1','S2') and c['side']=='LONG' and c['session'] in dates and r.mtf_ready(c['at'],mt[c['sym']])]
    short={k:v[v.session.isin(dates)] for k,v in bars.items()};flags,gaps,opening=r.guard_flags(short,frames)
    runs=[]
    for days in (30,90):
        ds=[x for x in dates if pd.Timestamp(x)>=pd.Timestamp(end)-pd.Timedelta(days=days-1)]
        for name,(policy,gate) in PROFILES.items():
            for delay in (15,60):
                z=r.simulate(cs,bars,frames,ds,delay,policy=='FULL',BPS,flags,gaps,[],opening,guard_policy=policy,exit_policy='T1_H1_SAR',exit_delay=delay,additional_gate=r.extra_gate('MTF',mt,{}) if gate else None)
                runs.append({'days':days,'profile':name,'delay':delay,**{k:z[k] for k in ('n','expectancy_r','pf','net_pnl','unresolved','halted')}})
    s['historical']={'key':key,'at':stamp(t),'last_session':end,'coverage':len(syms),'runs':runs,'status':'DESCRIPTIVE_ONLY','candidates':len(cs)}

def market(s,w,t,requested,force_history=False):
    cut=(t-pd.Timedelta(minutes=16)).floor('15min'); start=cut-pd.Timedelta(days=320)
    ss=r.sessions(start,cut);syms=list(dict.fromkeys([x for x in r.POOL if x not in EXCLUDED]+list(w['extras'])))
    # New identity check only on explicit review or not-yet-reviewed tickers.
    for sym in list(w['extras']):
        if sym in requested or not w['extras'][sym].get('identity'):
            try:w['extras'][sym]['identity']=r.asset_identity(sym)
            except Exception as e:
                w['extras'][sym]['status']='BLOCKED_IDENTITY';emit(s,f'identity:{sym}:{t.date()}',f'⚠️ {sym} 身分未確認（{type(e).__name__}），不掃描',t)
                syms.remove(sym);continue
    raw,errors=fetch_batch(syms,start,cut);bars={};frames={};mt={};missing={}
    for sym,b in raw.items():
        try:
            reg,miss=regular_live(b,ss,cut);f,m=live_features(reg,cut)
            if len(f[0])<55:raise ValueError('INSUFFICIENT_HISTORY')
            bars[sym]=reg;frames[sym]=f;mt[sym]=m;missing[sym]=miss
        except Exception as e:errors[sym]=str(e)[:100] if isinstance(e,ValueError) else type(e).__name__
    observed=now();grid=expected_grid(ss,cut)
    if not len(grid):return
    for sym in bars:
        if grid[-1] not in bars[sym].index:errors[sym]='MISSING_LATEST_RTH_BAR'
    index_ok=indices_ready(bars,grid[-1]) and not any(k in errors for k in r.INDEX)
    # Existing portfolio must see all scheduled bars, including gaps, not only SPY-present rows.
    cursor=ts(s['cursor']) if s['cursor'] else grid[-1]; audit_anchors(s,bars,observed)
    if cursor<grid[0]-STEP:
        for p in s['portfolios'].values():
            for pos in p['positions'].values():pos['frozen']='OUTSIDE_REPLAY_WINDOW'
            p['pending'].clear()
        cursor=grid[-1]
    recent_days=set(str(x.date()) for x in ss[-5:]);shortbars={k:v[v.session.isin(recent_days)] for k,v in bars.items()}
    flags,gaps,opening=r.guard_flags(shortbars,frames) if all(k in shortbars for k in r.INDEX) else ({},{},{})
    for x in grid[grid>cursor]:
        for name,p in s['portfolios'].items():process_bar(s,name,p,x,bars,frames,mt,flags,gaps,opening,observed)
    s['cursor']=stamp(grid[-1])
    # Observe unusual premarket/open/volume without pretending entry proof.
    et=observed.tz_convert('America/New_York');ds=str(et.date());pre=[];vol=[]
    for sym,b in bars.items():
        if sym not in raw:continue
        if 8*60+55<=et.hour*60+et.minute<=10*60+20:
            pp=pre_snapshot(raw[sym],frames[sym][0],ss[-25:],ds,cut) if r.CAL.is_session(pd.Timestamp(ds)) else None
            if pp and pp['adequate'] and abs(pp['gap'])>=.02:
                pre.append((abs(pp['gap']),f'{sym} {pp["gap"]:+.1%} RVOL {fmt(pp["rvol"])} 金額 ${pp["dollar_volume"]/1e6:.1f}M'))
        m=mt[sym]['15m'];x=r.asof_row(m,cut)
        if x is not None and x.name==grid[-1]+STEP and (x.TOP_VOLUME or x.BOTTOM_VOLUME):vol.append(f'{sym} {"高檔拒絕" if x.TOP_VOLUME else "低檔承接"} RVOL {fmt(x.RVOL15)}')
    if 8*60+55<=et.hour*60+et.minute<=9*60+29 and r.CAL.is_session(pd.Timestamp(ds)) and cut>=r.CAL.session_open(pd.Timestamp(ds))-pd.Timedelta(minutes=45):
        cut_label=min(cut,r.CAL.session_open(pd.Timestamp(ds))-pd.Timedelta(minutes=30)).tz_convert('America/New_York').strftime('%H:%M')
        emit(s,f'pre:{ds}', f'🌅 CC Scanner · 盤前 {cut_label} ET\n⏰ 延遲SIP｜觀察，不追價\n━━━━━━━━━━━━━\n'+('\n'.join(z[1] for z in sorted(pre,reverse=True)[:5]) if pre else '無符合量能及2%異動門檻的標的／資料不足'),observed)
    if r.CAL.is_session(pd.Timestamp(ds)):
        op=r.CAL.session_open(pd.Timestamp(ds));closed_today=grid[grid>=op]
        if len(closed_today) and op+STEP<=cut<=op+pd.Timedelta(hours=2):
            movers=[]
            for sym,b in bars.items():
                if op not in b.index:continue
                prev=r.last_daily(frames[sym][0],ds);x=b.loc[op];m=r.asof_row(mt[sym]['15m'],op+STEP)
                if prev is None or m is None or m.name!=op+STEP:continue
                gap=float(x.Open/prev.Close-1);chg=float(x.Close/prev.Close-1);rv=float(m.RVOL15)
                if abs(gap)>=.02 or (abs(chg)>=.02 and np.isfinite(rv) and rv>=2):
                    movers.append((abs(chg),f'{sym} 跳空{gap:+.1%} 首15m {chg:+.1%} RVOL {fmt(rv)}；'+('回吐/反向' if gap*(chg-gap)<0 else '延續/待確認')))
            emit(s,f'open:{ds}','🔔 CC Scanner · 開盤第一波\n⏰ 首15m｜延遲SIP，非買訊\n━━━━━━━━━━━━━\n'+('\n'.join(z[1] for z in sorted(movers,reverse=True)[:5]) if movers else '無符合異動門檻／資料不足'),observed)
    # Abnormal volume remains a saved observation, not an automatic sell signal.
    s['volume_watch']={'at':stamp(grid[-1]+STEP),'rows':vol[:15]}
    # New symbol historical study only on explicit request / pending review.
    to_review=[x for x in w['extras'] if x in requested or (x not in s['reviews'] and x in frames)]
    reviewed=[]
    if to_review and index_ok:
        f2,g2,o2=r.guard_flags(bars,frames)
        for sym in to_review:
            if sym not in frames:continue
            if len(missing[sym])>max(2,.05*(len(frames[sym][0])+len(missing[sym]))):
                w['extras'][sym]['status']='OBSERVE_ONLY_DATA_GAPS';s['reviews'][sym]={'status':'OBSERVE_ONLY_DATA_GAPS','at':stamp(observed),'missing':len(missing[sym])};reviewed.append(sym);continue
            review(s,w,sym,bars,frames,mt,f2,g2,o2,observed);reviewed.append(sym)
    # At the close of the last trading session of each week, calculate a compact
    # historical 30/90-day report using already downloaded data, not a new sweep.
    end=frames['SPY'][0].index[-1] if 'SPY' in frames else None
    if end is not None and index_ok:
        end_date=pd.Timestamp(end);week_end=end_date+pd.Timedelta(days=4-end_date.weekday());week_sessions=r.sessions(end_date,week_end)
        last_of_week=len(week_sessions)>0 and str(week_sessions[-1].date())==end
        if force_history or (last_of_week and str(et.date())==end and cut>=r.CAL.session_close(end_date)):
            historical_week(s,bars,frames,mt,observed,force=force_history)
    observed=now()
    # Exit only after scanner observes a closed SAR flip. Standing stop separately modeled.
    for name,p in s['portfolios'].items():
        for sym,pos in p['positions'].items():
            if pos.get('frozen') or pos.get('exit_due') or sym not in frames:continue
            h=frames[sym][1];since=ts(pos['entry_at']);flips=h[(h.index>since)&h.SAR_FLIP_DOWN]
            if len(flips):
                pos['exit_due']=stamp(future_slot(observed));emit(s,f'sar:{name}:{pos["id"]}',f'🔴 [SAR翻空｜模擬出場預警] {sym}\n🛡️ {PROFILE_ZH.get(name,name)}｜安排下根可用K線出場\n⏰ 原始 {localtime(flips.index[0])}｜觀測 {localtime(observed)} TWN',observed,group=f'sar:{sym}:{stamp(flips.index[0])}')
    # Review only the newest hourly candidates; sufficient trailing context for dedup/levels.
    shortframes={k:(v[0],v[1].tail(75)) for k,v in frames.items()}
    fresh=r.candidate_rows(shortframes,list(shortframes))
    for c in fresh:
        if not (cut-pd.Timedelta(hours=2)<=c['at']<=cut):continue
        if c['session'] in missing.get(c['sym'],[]) or any(x in recent_days for x in missing.get(c['sym'],[])):continue
        if not index_ok or c['sym'] in errors:continue
        # v0.5 BASE and MTF shared the same weekly warmup universe.
        if not r.mtf_ready(c['at'],mt[c['sym']]):
            s.setdefault('notice_watch',{})[c['sym']]={'at':stamp(observed),'strategy':c['strategy'],'reason':'多週期暖機不足'};continue
        enqueue(s,c,mt,observed,cut,bars,flags,gaps)
    diagnostic_reports(s,w,syms,frames,mt,bars,cut,errors,missing,grid[-1],observed,list(dict.fromkeys(reviewed+requested)))
    if r.CAL.is_session(pd.Timestamp(ds)) and 12*60+30<=et.hour*60+et.minute<=15*60 and cut>=r.CAL.session_open(pd.Timestamp(ds))+pd.Timedelta(hours=2):
        lines=overview_lines(s['diagnostics'],grid[-1]);lines+=['📊 異常量價（觀察）']+ (vol[:5] or ['無／未取得'])
        grouped_notice(s,f'midday:{ds}','📡 CC Scanner · 盤中摘要',lines,observed)
    # Report all failure reasons; a recovery or version change gets a fresh notice.
    previous=s.get('last_run') or {};eligible=sum(k not in errors for k in frames)
    fingerprint=hashlib.sha256(json.dumps(errors,sort_keys=True).encode()).hexdigest()[:10]
    if errors!=previous.get('errors',{}) or index_ok!=previous.get('index_ready',True) or not previous:
        groups={}
        for sym,reason in errors.items():groups.setdefault(reason,[]).append(sym)
        details='\n'.join(f'{reason} ({len(names)}): '+', '.join(names) for reason,names in groups.items())
        if not details:details='無行情下載／最新K線錯誤'
        emit(s,f'coverage:{VERSION}:{ds}:{"close" if et.hour>=16 else "partial"}:{fingerprint}',f'📡 v{VERSION}｜資料 {eligible}/{len(syms)}｜API {r.API_CALLS["alpaca"]}\nTV未核對｜市場指標 {"可用" if index_ok else "不足：暫停新增模擬交易"}\nRTH最後15m收盤 {localtime(grid[-1]+STEP)} 台灣\n'+details+'\n未接：'+', '.join(k for k in EXCLUDED if k!='BTC')+'；BTC獨立監控',observed,priority='urgent' if errors or not index_ok else 'routine')
    s['last_run']={'version':VERSION,'at':stamp(observed),'cutoff':stamp(cut),'rth_latest':stamp(grid[-1]),'eligible':eligible,'errors':errors,'index_ready':index_ok,'requests':dict(r.API_CALLS)}

def crypto(s,t):
    # Independent 24/7 spot trend observation; not a contract quote or trade signal.
    contexts={};lasts={}
    for pair in ('ETHXBT','XBTUSD'):
        for label,mins in [('W',10080),('D',1440),('4H',240),('1H',60),('15m',15)]:
            try:
                z=requests.get('https://api.kraken.com/0/public/OHLC',params={'pair':pair,'interval':mins},timeout=(8,15));z.raise_for_status();j=z.json()
                if j.get('error'):raise ValueError('exchange error')
                rows=next(v for k,v in j['result'].items() if k!='last');d=pd.DataFrame(rows,columns=['t','Open','High','Low','Close','vwap','Volume','count']);d.index=pd.to_datetime(d.t,unit='s',utc=True);d=r.validate_bars(d[r.COLS]);d=d[d.index+pd.Timedelta(minutes=mins)<=t]
                if len(d)<40 or t-(d.index[-1]+pd.Timedelta(minutes=mins))>pd.Timedelta(minutes=mins*2):raise ValueError('stale')
                d=r.indicators(d);x=d.iloc[-1];contexts.setdefault(pair,{})[label]=f'{"多" if x.P1_DIR==1 else "空"}/{x.MOM_STATE}';
                if label=='1H':lasts[pair]=(float(x.Close),stamp(d.index[-1]+pd.Timedelta(hours=1)))
            except Exception:contexts.setdefault(pair,{})[label]='UNKNOWN'
    for pair,(price,at) in lasts.items():
        old=s['crypto'].get(pair,{});levels=[.038,.05] if pair=='ETHXBT' else [];cross=[v for v in levels if 'price' in old and (old['price']<v<=price or old['price']>=v>price)]
        ctx=contexts[pair];oldctx=old.get('ctx',{});changed=any('/' in ctx.get(k,'') and '/' in oldctx.get(k,'') and ctx[k].split('/')[0]!=oldctx[k].split('/')[0] for k in ('W','D','4H'))
        if cross or changed or not old:
            pair_label='ETH/BTC' if pair=='ETHXBT' else 'BTC/USD'
            local_at = ts(at).tz_convert("Asia/Taipei").strftime("%Y-%m-%d %H:%M")
            emit(s,f'crypto:{pair}:{at}',f'₿ {pair_label} 現貨監控（Kraken，非永續）｜{price:.6g}\n1H收盤時間 {local_at} 台灣\n'+ '\n'.join(f'{k}：'+(v.split('/')[0]+'｜'+MOM_ZH.get(v.split('/')[-1],'未知') if '/' in v else '未知') for k,v in ctx.items())+ ('\n跨越關卡 '+str(cross) if cross else '')+'\n🎫 [觀察] BREAK／半木夏未驗證，不發交易推薦。',t,priority='urgent' if cross or changed else 'routine')
        s['crypto'][pair]={'price':price,'at':at,'ctx':ctx}
    if not lasts:emit(s,f'crypto-error:{t.date()}','⚠️ 加密現貨資料不可用；未產生訊號。',t)

def weekly(s,t,manual=False):
    lines=[f'📊 CC Scanner {VERSION}｜模擬週報','TV未核對；三個獨立紙上組合不可相加；非歷史回測。']
    for name,p in s['portfolios'].items():
        lines.append(f'{PROFILE_ZH.get(name,name)}｜模擬餘額 {fmt(p["balance"])}｜持倉 {len(p["positions"])}｜凍結 {sum(bool(x.get("frozen")) for x in p["positions"].values())}')
        for days in (7,30,90,365):
            trades=[x for x in p['trades'] if ts(x['exit_at'])>=t-pd.Timedelta(days=days)];rs=[x['net_r'] for x in trades];loss=sum(-x for x in rs if x<0);pf=sum(x for x in rs if x>0)/loss if loss else None
            lines.append(f'  {days}日 {len(rs)}筆 R {fmt(float(np.mean(rs)) if rs else None)} PF {fmt(pf)} USD {fmt(sum(x["pnl"] for x in trades))}')
    hist=s.get('historical',{})
    if hist:
        lines.append(f'歷史重播（描述性，非實時模擬）截至 {hist["last_session"]}，固定池 {hist["coverage"]}/27；日期較舊時請勿視為本週結果')
        for z in hist['runs']:
            profile=PROFILE_ZH.get(z['profile'],z['profile'])
            lines.append(f'{profile} {z["days"]}日 {z["delay"]}m：{z["n"]}筆 R {fmt(z["expectancy_r"])} PF {fmt(z["pf"])} 未結算 {z["unresolved"]}')
    else:lines.append('歷史重播：尚無本週結果，可手動選 history。')
    lines.append('新股票 '+str(len(s['reviews']))+'檔審查紀錄；ETH/BTC僅監控。')
    emit(s,f'weekly:{t.isocalendar().year}:{t.isocalendar().week}'+(f':manual:{t.floor("min").isoformat()}' if manual else ''),'\n'.join(lines),t)

def deliver(s):
    token=os.getenv('TG_TOKEN');chat=os.getenv('TG_CHAT_ID')
    if not token or not chat:raise ValueError('missing Telegram secrets')
    failed=0
    # Risk and valid candidates first. Acknowledgements remain durable per part.
    queue=sorted(s['outbox'].items(),key=lambda x:bool(x[1].get('silent',False)))[:80]
    for key,item in queue:
        try:
            parts=split_message(item['text']);start=item.get('part',0)
            for i in range(start,len(parts)):
                tail='\nID '+hashlib.sha256(key.encode()).hexdigest()[:10]+(f' {i+1}/{len(parts)}' if len(parts)>1 else '')
                plain=parts[i]+tail;payload={'chat_id':chat,'text':rich_text(plain),'parse_mode':'HTML','disable_notification':bool(item.get('silent',False))}
                url=f'https://api.telegram.org/bot{token}/sendMessage';res=requests.post(url,json=payload,timeout=(8,20));j=res.json()
                if not res.ok and getattr(res,'status_code',None)==400 and 'parse' in str(j.get('description','')).lower():
                    payload.pop('parse_mode');payload['text']=plain;res=requests.post(url,json=payload,timeout=(8,20));j=res.json()
                if not res.ok or not j.get('ok'):raise ValueError('delivery unsuccessful')
                item['part']=i+1;write(STATE,s);time.sleep(.2)
            for alias in [key]+item.get('aliases',[]):s['delivered'][alias]=stamp(now())
            del s['outbox'][key];write(STATE,s)
        except Exception:failed+=1
    print('Telegram remaining',len(s['outbox']),'failed',failed)
    return failed

def replay_session(s,w,date,submitted):
    """Replay notifications for an isolated session, not an OOS performance test.
    Use current roster (not historical constituents), empty paper positions,
    historical 15m SIP, 16m vendor buffer + fixed 10m run time. No live ledger.
    """
    sess=pd.Timestamp(date)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date) or not r.CAL.is_session(sess):raise ValueError('replay date must be an exchange session YYYY-MM-DD')
    op=r.CAL.session_open(sess);cl=r.CAL.session_close(sess)
    if submitted<cl+pd.Timedelta(minutes=16):raise ValueError('replay requires a completed historical session')
    start=cl-pd.Timedelta(days=320);ss=r.sessions(start,cl);syms=[x for x in r.POOL if x not in EXCLUDED]+[x for x,z in w['extras'].items() if z.get('identity') and x not in r.POOL]
    raw,errors=fetch_batch(syms,start,cl);bars={};frames={};mt={};missing={}
    for sym,b in raw.items():
        try:
            reg,miss=regular_live(b,ss,cl);f,m=live_features(reg,cl)
            if len(f[0])<55 or cl-STEP not in reg.index:raise ValueError('insufficient or incomplete history')
            bars[sym]=reg;frames[sym]=f;mt[sym]=m;missing[sym]=miss
        except Exception as e:errors[sym]=str(e)[:100] if isinstance(e,ValueError) else type(e).__name__
    ready=all(k in frames for k in r.INDEX)
    day_grid=r.session_grid(sess);prior_grid=expected_grid(ss,op);sim=initial();sim['cursor']=stamp(prior_grid[-1]) if len(prior_grid) else None
    # Only today's candidates and flags; indicators computed causally and sliced
    # by completed bar time. No use of current day's close in a premarket view.
    short={k:b[b.session==date] for k,b in bars.items()}
    flags,gaps,opening=r.guard_flags(short,frames) if ready else ({},{},{})
    # Same session-anchored 15m data and frozen candidate functions as live.
    shortframes={k:(f[0],f[1].tail(100)) for k,f in frames.items()}
    cs=[c for c in r.candidate_rows(shortframes,list(shortframes)) if c['session']==date and c['sym'] not in errors and r.mtf_ready(c['at'],mt[c['sym']]) and not any(x in {str(y.date()) for y in ss[-5:]} for x in missing.get(c['sym'],[]))] if ready else []
    # Planned workflow starts, relative to regular open (DST-safe). Fixed runtime
    # assumption is explicit, not an assertion of actual historical arrival.
    starts=[op-pd.Timedelta(minutes=25),op+pd.Timedelta(minutes=20),op+pd.Timedelta(minutes=35)]
    starts += [op+pd.Timedelta(minutes=n) for n in range(80,390,60)]
    starts += [cl+pd.Timedelta(minutes=20)];starts=sorted(set(x for x in starts if x<=cl+pd.Timedelta(minutes=20)))
    for start_t in starts:
        cut=min(cl,(start_t-pd.Timedelta(minutes=16)).floor('15min'));observed=start_t+pd.Timedelta(minutes=10)
        for x in day_grid[(day_grid+STEP<=cut)&(day_grid>ts(sim['cursor']))]:
            for name,p in sim['portfolios'].items():process_bar(sim,name,p,x,bars,frames,mt,flags,gaps,opening,observed)
            sim['cursor']=stamp(x)
        for name,p in sim['portfolios'].items():
            for sym,pos in p['positions'].items():
                if pos.get('frozen') or pos.get('exit_due'):continue
                h=frames[sym][1];flips=h[(h.index>ts(pos['entry_at']))&(h.index<=cut)&h.SAR_FLIP_DOWN]
                if len(flips):
                    pos['exit_due']=stamp(future_slot(observed));emit(sim,f'sar:{name}:{pos["id"]}',f'🔴 [SAR翻空｜模擬出場預警] {sym}\n🛡️ {PROFILE_ZH[name]}｜安排下根可用K線出場\n⏰ 原始 {localtime(flips.index[0])}｜觀測 {localtime(observed)} TWN',observed,group=f'sar:{sym}:{stamp(flips.index[0])}')
        if cut<op and 'pre:'+date not in sim['seen']:
            rows=[];valid=0
            for sym,b in raw.items():
                if sym not in frames:continue
                pp=pre_snapshot(b,frames[sym][0],ss[-25:],date,cut)
                if pp and pp['adequate']:
                    valid+=1
                    if abs(pp['gap'])>=.02:rows.append((abs(pp['gap']),f'• {sym} 跳空 {pp["gap"]:+.1%}｜量比 {fmt(pp["rvol"])}x｜${pp["dollar_volume"]/1e6:.1f}M'))
            emit(sim,'pre:'+date,'🌅 CC Scanner · 盤前觀察\n⏰ '+localtime(cut)+' TWN｜資料門檻 '+str(valid)+'/'+str(len(syms))+'\n━━━━━━━━━━━━━\n'+('\n'.join(x[1] for x in sorted(rows,reverse=True)[:5]) if rows else '無達量價門檻／資料不足')+'\n🎫 [等待] 非買訊，不追價。',observed)
        if op+STEP<=cut and 'open:'+date not in sim['seen']:
            rows=[]
            for sym,b in short.items():
                if op not in b.index:continue
                p=r.last_daily(frames[sym][0],date);m=r.asof_row(mt[sym]['15m'],op+STEP)
                if p is None or m is None or m.name!=op+STEP:continue
                x=b.loc[op];gap=float(x.Open/p.Close-1);chg=float(x.Close/p.Close-1);rv=finite(m.RVOL15)
                if abs(gap)>=.02 or (abs(chg)>=.02 and rv is not None and rv>=2):rows.append((abs(chg),f'• {sym} 跳空 {gap:+.1%}｜首15m {chg:+.1%}｜量比 {fmt(rv)}x｜'+('回吐／反向' if gap*(chg-gap)<0 else '延續／待確認')))
            emit(sim,'open:'+date,'🔔 CC Scanner · 開盤第一波\n⏰ '+localtime(op+STEP)+' TWN｜延遲行情\n━━━━━━━━━━━━━\n'+('\n'.join(x[1] for x in sorted(rows,reverse=True)[:5]) if rows else '無符合異動門檻／資料不足')+'\n🎫 [觀察] 不等於有效買進。',observed)
        for c in cs:
            if cut-pd.Timedelta(hours=2)<=c['at']<=cut:enqueue(sim,c,mt,observed,cut,bars,flags,gaps)
        if cut>=op+pd.Timedelta(hours=3) and 'midday:'+date not in sim['seen']:
            diag={}
            for sym,b in bars.items():
                # No incomplete daily candle or later prices in diagnosis.
                d,h=frames[sym];d=d.loc[[r.CAL.session_close(pd.Timestamp(k))<=cut for k in d.index]];h=h[h.index<=cut];bb=b[b.index+STEP<=cut]
                if not d.empty and not bb.empty:diag[sym]=diagnostic(sym,(d,h),mt[sym],bb,cut,errors,missing[sym],cut-STEP,sym in r.ACTIVE)
            emit(sim,'midday:'+date,'📡 CC Scanner · 盤中摘要\n'+'\n'.join(overview_lines(diag,cut-STEP)),observed)
    # Replay result is a read-only message preview. Do not copy any paper trade,
    # cursor, diagnostic or watchlist state back to the production ledger.
    runkey=f'replay:{date}:{stamp(submitted)}';lines=[f'📋 CC Scanner · {date} 歷史通知重播','🎫 [重播] 現有股池、空模擬倉起始；假設16m資料緩衝＋10m執行，不代表實際當天曾收到通知。',f'🛡️ 行情 {len(frames)}/{len(syms)}｜API {r.API_CALLS["alpaca"]}｜訊號候選 {len(cs)}']
    if errors:lines.append('缺漏：'+', '.join(f'{k}:{v}' for k,v in errors.items()))
    for name,p in sim['portfolios'].items():lines.append(f'{PROFILE_ZH[name]}：已結算 {len(p["trades"])}｜收盤未結算 {len(p["positions"])}｜未執行 {len(p["pending"])}')
    emit(s,runkey+':head','\n'.join(lines),submitted,priority='routine')
    for i,(_,item) in enumerate(sim['outbox'].items()):emit(s,runkey+f':{i}','🧪 歷史重播｜非現在訊號\n'+item['text'],submitted,priority='routine')
    print('replay messages',len(sim['outbox']),'eligible',len(frames),'requests',r.API_CALLS)


def main():
    a=argparse.ArgumentParser();a.add_argument('--mode',choices=['scan','weekly','deliver','review','history','diagnose','replay'],default='scan');a.add_argument('--replay-date',default='2026-12-31');a.add_argument('--new-symbols',default='');a.add_argument('--scheduled',action='store_true');args=a.parse_args()
    s=check_state(load(STATE));w=load(WATCH);t=now()
    if w.get('schema')!=1 or w.get('fixed')!=r.POOL or len(w.get('extras',{}))>60:raise ValueError('watchlist schema mismatch')
    if args.mode=='deliver':raise SystemExit(1 if deliver(s) else 0)
    if args.mode=='replay':
        replay_session(s,w,args.replay_date,t);s['last_attempt']={'at':stamp(t),'status':'REPLAY_ONLY'};write(STATE,s);return
    if args.mode=='diagnose':
        query_diagnostics(s,args.new_symbols,t);s['last_attempt']={'at':stamp(t),'status':'DIAGNOSE_ONLY'};write(STATE,s);return
    requested=add_watch(w,args.new_symbols,t)
    et=t.tz_convert('America/New_York');ds=pd.Timestamp(et.date());minute=et.hour*60+et.minute
    trading=r.CAL.is_session(ds);window=trading and 8*60+55<=minute<=17*60
    s['last_attempt']={'at':stamp(t),'status':'SKIPPED_OR_WEEKLY'}
    # Weekly historical catch-up once if holiday/late schedule missed last session.
    tw=t.tz_convert('Asia/Taipei');weekend=bool(args.scheduled and tw.weekday()==5 and 9<=tw.hour<=11)
    recent=r.sessions(t-pd.Timedelta(days=10),t);end=str(recent[-1].date()) if len(recent) else None
    catchup=bool(weekend and end and s.get('historical',{}).get('last_session')!=end and s.get('history_attempt_session')!=end)
    run_market=should_scan(s,w,t,args.mode,args.scheduled,requested) or catchup
    if not run_market and args.mode=='scan':s['last_attempt']['status']='SKIPPED_NO_NEW_RTH'
    if run_market:
        before_s=copy.deepcopy(s);before_w=copy.deepcopy(w)
        try:
            market(s,w,t,requested,force_history=args.mode=='history' or catchup)
            if args.mode=='history':weekly(s,t,manual=True)
            s['last_attempt']['status']='DEGRADED' if (s.get('last_run') or {}).get('errors') else 'OK'
        except Exception as e:
            s=before_s;w=before_w;s['last_attempt']['status']='FAILED'
            emit(s,f'market-failure:{t.date()}:{t.hour}',f'⚠️ 美股掃描失敗（{type(e).__name__}），未更新紙上交易；下一次重試。',t)
            print('market failed',type(e).__name__)
    if catchup:s['history_attempt_session']=end
    if args.mode=='scan' and (not args.scheduled or t.minute>=40):crypto(s,now())
    # Saturday 09:00 Taiwan nominal; retry at any hourly schedule in the morning.
    tw=t.tz_convert('Asia/Taipei')
    if args.mode=='weekly' or (args.scheduled and tw.weekday()==5 and 9<=tw.hour<=11):weekly(s,t,manual=args.mode=='weekly')
    write(WATCH,w);write(STATE,s);print('attempt',s['last_attempt'],'last completed scan',s.get('last_run'),'outbox',len(s['outbox']))

if __name__=='__main__':main()
