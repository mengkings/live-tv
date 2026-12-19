#!/usr/bin/env python3
"""孟伟自用直播聚合: 多源合并, 每台保留 3-5 个可切换源, 画质排序, 死链剔除.
输出 live.m3u (同台多条目) + live.txt (TVBox: 频道,url1#url2#url3) + STATUS.md
"""
import concurrent.futures as cf, json, re, sys, time, urllib.request
from datetime import datetime, timezone, timedelta
UA={"User-Agent":"VLC/3.0.20 LibVLC/3.0.20"}
SOURCES=[
 "https://iptv-org.github.io/iptv/countries/cn.m3u",
 "https://iptv-org.github.io/iptv/countries/hk.m3u",
 "https://iptv-org.github.io/iptv/countries/tw.m3u",
 "https://cdn.jsdelivr.net/gh/vbskycn/iptv@master/tv/iptv4.m3u",
 "https://cdn.jsdelivr.net/gh/YanG-1989/m3u@main/Gather.m3u",
 "https://cdn.jsdelivr.net/gh/Guovin/iptv-api@gd/output/result.m3u",
 "https://cdn.jsdelivr.net/gh/fanmingming/live@main/tv/m3u/ipv6.m3u",
 "https://cdn.jsdelivr.net/gh/YueChan/Live@main/IPTV.m3u",
 "https://cdn.jsdelivr.net/gh/yang-789/m3u@main/Migu.m3u",
]
SPORTS_SRC="https://iptv-org.github.io/iptv/categories/sports.m3u"
KAFEI_TXT="https://cdn.jsdelivr.net/gh/mengkings/live-tv@main/kafei.txt"
MAX_PER_CHANNEL=5
WORKERS=80
def fetch(url,timeout=25,limit=4_000_000):
    req=urllib.request.Request(url,headers=UA)
    with urllib.request.urlopen(req,timeout=timeout) as r:
        return r.read(limit).decode("utf-8","ignore")
ATTR=re.compile(r'(\S+?)="([^"]*)"')
def parse_m3u(text):
    out=[];lines=[l.strip() for l in text.splitlines()];i=0
    while i<len(lines):
        if lines[i].startswith("#EXTINF"):
            attrs=dict(ATTR.findall(lines[i]));name=lines[i].rsplit(",",1)[-1].strip();url="";j=i+1
            while j<len(lines):
                if lines[j].startswith("#"): j+=1;continue
                url=lines[j];break
            if url.startswith("http"):
                out.append({"name":name,"url":url,"group":attrs.get("group-title","").strip(),"logo":attrs.get("tvg-logo","").strip(),"tvgid":attrs.get("tvg-id","").strip()})
            i=j
        i+=1
    return out
NOISE=re.compile(r"[\[\(（【].*?[\]\)）】]|高清|标清|超清|蓝光|综合|财经|综艺|中文国际|体育赛事|电影|国防军事|电视剧|纪录|科教|戏曲|社会与法|新闻|少儿|音乐|农业农村|\bFHD\b|\bHD\b|\bSD\b|1080p|720p|2160p|4k|「.*?」|[-_\s]+$",re.I)
ALIASES=[
 (re.compile(r"山东(电视台)?体育(休闲|频道|台)?"),"山东体育"),
 (re.compile(r"山东体育休闲"),"山东体育"),
 (re.compile(r"凤凰(卫视)?香港(台|频道)?"),"凤凰香港"),
 (re.compile(r"凤凰(卫视)?资讯(台|频道)?"),"凤凰资讯"),
]
def norm_name(name):
    n=name.strip()
    m=re.match(r"(?i)CCTV[-\s]?(\d{1,2})\+?",n)
    if m: return "CCTV"+m.group(1)+("+" if "+" in n[:8] else "")
    if re.match(r"(?i)CCTV[-\s]?5\+",n): return "CCTV5+"
    base=NOISE.sub("",n).strip() or n
    for pat,canon in ALIASES:
        if pat.search(base): return canon
    return base
def is_migu(e):
    return "咪咕" in e["name"] or "咪咕" in e["group"] or e.get("src","").endswith("Migu.m3u")
def key_of(e):
    # 咪咕源单独成台, 不与同名普通源合并丢分组
    prefix="MIGU|" if is_migu(e) else ""
    return prefix+re.sub(r"\s+","",norm_name(e["name"])).upper()
def group_of(e):
    # 统一中文分类, 上游英文/emoji/各省分组全部归并, 不再原样透传
    n,g=e["name"],e["group"]; gl=g.lower()
    if is_migu(e): return "体育"
    if norm_name(n).startswith("CCTV") or "央视" in g or "CGTN" in n.upper(): return "央视"
    if "凤凰" in n or any(k in g for k in ["港澳台","香港","台湾","澳门","港·澳·台"]) or any(k in n for k in ["TVB","翡翠","明珠","华视","中视","台视","民视","东森","三立","纬来","八大"]): return "港澳台"
    if g=="NBA" or "NBA" in n.upper() or any(k in n for k in ["体育","足球","篮球","赛事","五星体育","劲爆"]) or "sports" in gl or "体育" in g: return "体育"
    if "卫视" in n or g=="卫视": return "卫视"
    if "山东" in n: return "山东"
    if any(k in g for k in ["电影","经典剧场"]) or gl=="movies" or any(k in n for k in ["电影","影院","剧场"]): return "电影"
    if any(k in g for k in ["儿童","动画"]) or gl=="kids" or any(k in n for k in ["少儿","卡通","动画"]): return "少儿"
    if "纪录" in g or "documentary" in gl or "纪录" in n: return "纪录"
    if gl=="news" or "新闻" in n: return "新闻"
    if "音乐" in g or gl=="music" or "音乐" in n: return "音乐"
    if "春晚" in g or "春晚" in n: return "其他"
    if "地方" in g or "频道" in g: return "地方"
    if g and all(ord(c)<128 for c in g): return "国际"
    return "其他"
GROUP_ORDER=["央视","卫视","山东","体育","地方","电影","少儿","纪录","新闻","音乐","港澳台","国际","其他"]
def display_name(e):
    # 咪咕台名不带咪咕字样的加前缀, 方便在体育分类里找
    n=e["cname"]
    if is_migu(e) and "咪咕" not in n: return "咪咕·"+n
    return n
def hint(e):
    s=(e["name"]+" "+e["url"]).lower()
    if "2160" in s or "4k" in s: return 4
    if "1080" in s or "fhd" in s: return 3
    if "720" in s or "hd" in s: return 2
    if any(x in s for x in ["576","480","360"]): return 1
    return 0
def check(url):
    for headers in ({**UA,"Range":"bytes=0-2047"},
                    {"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}):
        try:
            req=urllib.request.Request(url,headers=headers)
            with urllib.request.urlopen(req,timeout=6) as r:
                if r.status in (200,206) and len(r.read(2048))>0: return True
        except Exception: pass
    return False
RES=re.compile(r"RESOLUTION=(\d+)x(\d+)"); BW=re.compile(r"BANDWIDTH=(\d+)")
def probe(url):
    if ".m3u8" not in url: return (0,0)
    try:
        req=urllib.request.Request(url,headers=UA)
        with urllib.request.urlopen(req,timeout=5) as r: t=r.read(65536).decode("utf-8","ignore")
        hs=[int(h) for _,h in RES.findall(t)]; bws=[int(b) for b in BW.findall(t)]
        return (max(hs) if hs else 0, max(bws) if bws else 0)
    except Exception: return (0,0)
def tier(h,hintv):
    if h>=2000 or hintv>=4: return 5
    if h>=1000: return 4
    if h>=700 or hintv==3: return 3
    if h>=400 or hintv==2: return 2
    if h>0 or hintv==1: return 1
    return 0
def main():
    t0=time.time(); entries=[]; stats={}
    for src in SOURCES:
        try:
            ents=parse_m3u(fetch(src)); [e.update(src=src) for e in ents]; stats[src]=len(ents); entries+=ents; print(src,len(ents),flush=True)
        except Exception as e: stats[src]=f"FAILED {e}"; print(src,"FAILED",e,flush=True)
    try:
        ents=[e for e in parse_m3u(fetch(SPORTS_SRC)) if "NBA" in e["name"].upper()]; [e.update(src=SPORTS_SRC) for e in ents]
        stats[SPORTS_SRC+" (NBA only)"]=len(ents); entries+=ents
    except Exception as e: stats[SPORTS_SRC]=f"FAILED {e}"
    # 咖啡赛事动态源并入
    kafei=[]
    try:
        for ln in fetch(KAFEI_TXT).splitlines():
            if "," in ln and "http" in ln:
                nm,url=ln.split(",",1); nm=nm.strip()
                if "咖啡" not in nm: nm="咖啡赛事·"+nm
                kafei.append({"name":nm,"url":url.strip(),"group":"体育","logo":"","tvgid":"","cname":nm,"height":0,"bw":0,"tier":0})
        stats[KAFEI_TXT]=len(kafei)
    except Exception as e: stats[KAFEI_TXT]=f"FAILED {e}"
    seen=set(); uniq=[]
    for e in entries:
        if e["url"] in seen: continue
        if "更新时间" in e["name"] or "更新时间" in e["group"]: continue
        seen.add(e["url"]); e["cname"]=norm_name(e["name"]); e["group"]=group_of(e); uniq.append(e)
    # 每台预检上限 10 条(按画质提示), 控制验活量
    by={}
    for e in uniq: by.setdefault(key_of(e),[]).append(e)
    cand=[]
    for k,v in by.items():
        v.sort(key=lambda e:-hint(e)); cand+=v[:10]
    print(f"entries {len(entries)} uniq {len(uniq)} candidates {len(cand)}",flush=True)
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex: alive=list(ex.map(lambda e:check(e["url"]),cand))
    alive_e=[e for e,ok in zip(cand,alive) if ok]
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex: probes=list(ex.map(lambda e:probe(e["url"]),alive_e))
    for e,(h,bw) in zip(alive_e,probes):
        e["height"]=h; e["bw"]=bw; e["tier"]=tier(h,hint(e))
    by={}
    for e in alive_e: by.setdefault(key_of(e),[]).append(e)
    channels=[]
    for k,v in by.items():
        # https 源排前: iPhone 播不了 http 明文源, 先给能播的
        v.sort(key=lambda e:(0 if e["url"].startswith("https://") else 1,-e["tier"],-e["height"],-e["bw"]))
        channels.append(v[:MAX_PER_CHANNEL])
    # 重点台保底: 验活全灭也保留上游源(标注未验活), 避免山东体育/咪咕整台消失; 盒子端可切换试播
    FOCUS_KEEP=["山东体育","咪咕直播","晴彩篮球","睛彩篮球","晴彩竞技","睛彩竞技","凤凰香港","凤凰资讯"]
    present={ch[0]["cname"] for ch in channels}; kept=[]
    cand_by={}
    for e in cand: cand_by.setdefault(e["cname"],[]).append(e)
    for fname in FOCUS_KEEP:
        if fname in present: continue
        pool=[e for e in cand_by.get(fname,[]) if e not in alive_e]
        if not pool:  # 咪咕直播带编号变体
            pool=[e for cn,v in cand_by.items() if cn.startswith(fname) for e in v if e not in alive_e]
        if pool:
            pool.sort(key=lambda e:-hint(e))
            for e in pool[:3]: e.update(height=0,bw=0,tier=0,unverified=True)
            channels.append(pool[:3]); kept.append(fname)
    # 咖啡赛事并入体育分类, 与普通台一起排序输出
    for e in kafei: channels.append([e])
    def crank(ch):
        g=ch[0]["group"]; name=ch[0]["cname"]
        m=re.match(r"CCTV(\d+)(\+?)",name)
        num=int(m.group(1)) if m else 999
        return (GROUP_ORDER.index(g) if g in GROUP_ORDER else len(GROUP_ORDER), num, name)
    channels.sort(key=crank)
    now=datetime.now(timezone(timedelta(hours=8)))
    m3u=[f'#EXTM3U x-tvg-url="" generated="{now.strftime("%Y-%m-%d %H:%M")} CST"']; txt=[]; last=None
    total_src=0; hd=0; uhd=0
    for ch in channels:
        g=ch[0]["group"]; name=display_name(ch[0])
        if g!=last: txt.append(f"{g},#genre#"); last=g
        txt.append(f"{name},"+"#".join(e["url"] for e in ch))
        for idx,e in enumerate(ch):
            total_src+=1
            if e["tier"]>=4: uhd+=1
            elif e["tier"]==3: hd+=1
            attrs=[]
            if e["tvgid"]: attrs.append(f'tvg-id="{e["tvgid"]}"')
            if e["logo"]: attrs.append(f'tvg-logo="{e["logo"]}"')
            attrs.append(f'group-title="{g}"')
            label=name if idx==0 else f"{name} 线路{idx+1}"
            m3u.append(f'#EXTINF:-1 {" ".join(attrs)},{label}'); m3u.append(e["url"])
    open("live.m3u","w",encoding="utf-8").write("\n".join(m3u)+"\n")
    open("live.txt","w",encoding="utf-8").write("\n".join(txt)+"\n")
    focus={}
    for kw in ["CCTV1","CCTV5","山东体育","凤凰香港","凤凰资讯"]:
        hit=[ch for ch in channels if ch[0]["cname"]==kw]
        if hit:
            ch=hit[0]; tag="（未验活保底）" if any(e.get("unverified") for e in ch) else ""
            focus[kw]=f"{len(ch)}源 最高{max(e['height'] for e in ch)}p tier{max(e['tier'] for e in ch)}{tag}"
        else: focus[kw]="无活源（上游无条目或全灭，靠赛事动态源兜底）"
    migu_ch=[ch for ch in channels if is_migu(ch[0])]
    focus["咪咕体育"]=f"{len(migu_ch)}台 {sum(len(ch) for ch in migu_ch)}源（体育分类内，台名带咪咕前缀）"+("（含未验活保底）" if any(e.get("unverified") for ch in migu_ch for e in ch) else "")
    focus["NBA"]=f"{sum(1 for ch in channels if 'NBA' in ch[0]['cname'].upper())}台（体育分类内，固定源少，赛事靠咖啡动态源兜底）"
    status=["# 订阅状态","",f"- 更新时间：{now.strftime('%Y-%m-%d %H:%M')} (北京时间)",
      f"- 频道：{len(channels)} 个，共 {total_src} 条源（每台最多 {MAX_PER_CHANNEL} 源可切换）",
      f"- 超清(1080p+)源 {uhd} 条，高清(720p)源 {hd} 条",
      f"- 咖啡赛事动态源 {len(kafei)} 路并入「体育」分组（台名带咖啡赛事前缀）",
      f"- 本轮耗时：{time.time()-t0:.0f} 秒","","## 重点台",""]+[f"- {k}: {v}" for k,v in focus.items()]+["","## 来源"]+[f"- {s} -> {n}" for s,n in stats.items()]
    open("STATUS.md","w",encoding="utf-8").write("\n".join(status)+"\n")
    print(json.dumps({"channels":len(channels),"sources":total_src,"uhd":uhd,"hd":hd,"kafei":len(kafei),"focus":focus},ensure_ascii=False))
if __name__=="__main__": sys.exit(main())
