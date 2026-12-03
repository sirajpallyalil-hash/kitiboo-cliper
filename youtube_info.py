"""Official YouTube metadata only; never extracts media streams."""
import os,re
from urllib.parse import urlsplit,parse_qs
import aiohttp

def video_id(url):
    try:
        p=urlsplit(url)
        if len(url)>2000 or any(ord(c)<33 for c in url) or p.scheme!='https' or p.username or p.password or p.port not in (None,443): return None
        if p.hostname=='youtu.be': value=p.path.strip('/')
        elif p.hostname in {'youtube.com','www.youtube.com','m.youtube.com'}:
            if p.path=='/watch': value=parse_qs(p.query).get('v',[''])[0]
            elif p.path.startswith(('/shorts/','/live/')): value=p.path.split('/')[2]
            else: return None
        else: return None
        return value if re.fullmatch(r'[A-Za-z0-9_-]{11}',value) else None
    except ValueError: return None

async def lookup(vid):
    url='https://www.youtube.com/watch?v='+vid
    key=os.getenv('YOUTUBE_API_KEY','').strip()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),trust_env=False) as s:
        if key:
            try:
                async with s.get('https://www.googleapis.com/youtube/v3/videos',params={'part':'snippet,contentDetails,status','id':vid,'key':key},allow_redirects=False) as r:
                    if r.status==200:
                        items=(await r.json()).get('items',[])
                        if items:
                            item=items[0]; sn=item['snippet']; status=item.get('status',{})
                            if status.get('privacyStatus')!='public': return None
                            license_name={'creativeCommon':'Creative Commons','youtube':'Standard YouTube license'}.get(status.get('license'),'Unknown')
                            return dict(title=sn['title'],author=sn.get('channelTitle','Unknown'),duration=item.get('contentDetails',{}).get('duration','Unknown'),license=license_name,thumbnail=sn.get('thumbnails',{}).get('high',{}).get('url',''))
            except (aiohttp.ClientError,TimeoutError,ValueError,KeyError): pass
        try:
            async with s.get('https://www.youtube.com/oembed',params={'url':url,'format':'json'},allow_redirects=False) as r:
                if r.status==200:
                    d=await r.json(); return dict(title=d.get('title','Unknown'),author=d.get('author_name','Unknown'),duration='Unknown (API key needed)',license='Unknown (API key needed)',thumbnail=d.get('thumbnail_url',''))
        except (aiohttp.ClientError,TimeoutError,ValueError): pass
    return None