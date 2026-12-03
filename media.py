import sys, time, re, logging
log=logging.getLogger('media')
from youtube_info import video_id
import asyncio, ipaddress, socket, json, os
from pathlib import Path
import aiohttp
from aiohttp.abc import AbstractResolver
from policy import validate, Rejected
LIMIT=49_000_000
INPUT_LIMIT=200_000_000
class PublicResolver(AbstractResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        rows=await asyncio.get_running_loop().getaddrinfo(host,port,type=socket.SOCK_STREAM,family=family)
        result=[]
        for fam,_,proto,_,addr in rows:
            if not ipaddress.ip_address(addr[0]).is_global: raise Rejected('Unsafe network address.')
            result.append(dict(hostname=host,host=addr[0],port=port,family=fam,proto=proto,flags=0))
        return result
    async def close(self): pass

def session():
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=PublicResolver(),use_dns_cache=False),timeout=aiohttp.ClientTimeout(total=180),trust_env=False,auto_decompress=False)

def check(r):
    if r.status!=200 or not r.headers.get('Content-Type','').lower().startswith('video/') or r.headers.get('Content-Encoding','identity')!='identity': raise Rejected('Source did not provide a public video file.')
    if r.content_length is not None and r.content_length>INPUT_LIMIT: raise Rejected('Source exceeds the 200 MB input limit.')

async def metadata(url):
    p=validate(url)
    async with session() as s:
        async with s.head(url,allow_redirects=False) as r:
            check(r)
            return Path(p.path).name,r.content_length

async def run(*args,timeout=120):
    proc=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        out,_=await asyncio.wait_for(proc.communicate(),timeout)
    finally:
        if proc.returncode is None:
            proc.kill(); await proc.wait()
    if proc.returncode: raise Rejected('Media processing failed.')
    return out

async def youtube_progress(args, report):
    failure_lines=[]
    proc=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
    try:
        async for raw in proc.stdout:
            line=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', raw.decode(errors='replace')).strip()
            if 'PROGRESS|' in line:
                line=line[line.index('PROGRESS|'):]
                parts=line.split('|')
                if len(parts)==6:
                    _,stream,done,total,speed,eta=parts
                    def numeric(value):
                        try: return float(value)
                        except (TypeError,ValueError): return 0.0
                    d,t,s,e=map(numeric,(done,total,speed,eta))
                    await report(f'Downloading stream {stream}: {d/1e6:.2f} MB' + (f' / {t/1e6:.2f} MB' if t else ''),str(100*d/t) if t else '',f'{s/1e6:.2f} MB/s' if s else '',f'{e:.0f}s' if e else '')
            elif '[Merger]' in line:
                await report('Merging video and audio')
            elif any(tag in line.lower() for tag in ('error:', 'warning:', 'requested format', 'sign in', 'not available', '403', '429')):
                safe=re.sub(r'https?://\\S+', '[video URL]', line)
                failure_lines.append(safe[:400])
                log.warning('yt-dlp: %s',safe[:400])
        code=await proc.wait()
        if code:
            reason='; '.join(failure_lines[-2:]) or f'yt-dlp process exit code {code}'
            log.error('YouTube download failed: %s',reason)
            if '429' in reason or '403' in reason:
                raise Rejected('YouTube is blocking requests from this cloud server (HTTP 429/403). This is a hosting/network restriction, not a problem with your Telegram bot.')
            raise Rejected('YouTube download failed: '+reason[:450])
    finally:
        if proc.returncode is None:
            proc.kill(); await proc.wait()

async def quiet_report(*args,**kwargs): pass

APPROVAL_FILE=Path(__file__).resolve().with_name("approved_youtube_ids.txt")

def approve_video(vid):
    if video_id("https://youtu.be/"+vid)!=vid: raise Rejected("Invalid video ID.")
    if not youtube_allowed(vid):
        with APPROVAL_FILE.open("a",encoding="utf-8") as f: f.write(vid+"\n")

def youtube_allowed(vid):
    saved=set(APPROVAL_FILE.read_text(encoding='utf-8').splitlines()) if APPROVAL_FILE.exists() else set()
    return bool(vid and vid in saved | {'7H4OdjolIQY'} | {v.strip() for v in os.getenv('AUTHORIZED_YOUTUBE_IDS','').split(',') if v.strip()})

def selector(q):
    if q=='audio': return 'ba[ext=m4a]'
    return 'bv[ext=mp4][vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4]'

def sort_args(q):
    return ['-S',f'res:{q}','--format-sort-force'] if q in {'1080','720','480','360'} else []

async def quality_sizes(url):
    vid=video_id(url)
    if not vid or not youtube_allowed(vid): return {}
    raw=await run(sys.executable,'-m','yt_dlp','--ignore-config','--no-playlist','--socket-timeout','5','--retries','0','--extractor-retries','0','--skip-download','-J',url,timeout=14)
    info=json.loads(raw); formats=info.get('formats',[]); result={}
    def size(f):
        return f.get('filesize') or f.get('filesize_approx') or ((f.get('tbr') or 0)*1000*(info.get('duration') or 0)/8) or None
    aud=[f for f in formats if f.get('vcodec')=='none' and f.get('ext')=='m4a' and f.get('acodec') not in (None,'none')]
    a=aud[-1] if aud else None
    for q in ('original','best','1080','720','480','360','audio'):
        if q=='audio': result[q]=size(a) if a else None; continue
        vs=[f for f in formats if str(f.get('vcodec','')).startswith('avc1') and f.get('ext')=='mp4' and f.get('acodec')=='none' and f.get('width') and f.get('height') and (q in ('original','best') or min(f['width'],f['height'])<=int(q))]
        v=vs[-1] if vs else None
        result[q]=(size(v)+size(a)) if v and a and size(v) and size(a) else None
    return result

def display_geometry(video):
    from fractions import Fraction
    w,h=int(video['width']),int(video['height'])
    sar=video.get('sample_aspect_ratio','1:1')
    try: ratio=Fraction(sar.replace(':','/'))
    except (ValueError,ZeroDivisionError,AttributeError): ratio=Fraction(1)
    if ratio<=0: ratio=Fraction(1)
    rotation=next((x['rotation'] for x in video.get('side_data_list',[]) if 'rotation' in x),video.get('tags',{}).get('rotate',0))
    rotation=float(rotation)%360
    if abs(rotation%90)>0.01: raise Rejected('Unsupported non-right-angle rotation; cannot safely preserve framing.')
    dw,dh=float(w*ratio),float(h)
    if round(rotation/90)%2: dw,dh=dh,dw
    return dw,dh,rotation

async def download(url,folder,quality,report=quiet_report):
    vid=video_id(url)
    if vid:
        if not youtube_allowed(vid): raise Rejected('YouTube video not approved.')
        source=folder/('source.m4a' if quality=='audio' else 'source.mp4')
        await report('Preparing YouTube download',force=True)
        await asyncio.wait_for(youtube_progress([sys.executable,'-m','yt_dlp','--ignore-config','--no-playlist','--newline','--no-colors','--progress','--progress-delta','1','--progress-template','download:PROGRESS|%(info.format_id)s|%(progress.downloaded_bytes)s|%(progress.total_bytes,progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s','--max-filesize','200M','--retries','0','--extractor-retries','0','--socket-timeout','8','-f',selector(quality),*sort_args(quality),'--merge-output-format','mp4','-o',str(source),'https://www.youtube.com/watch?v='+vid],report),180)
        if not source.exists() or source.stat().st_size>INPUT_LIMIT: raise Rejected('Download missing or too large.')
    else:
        validate(url)
        source=folder/'source.media' 
        async with session() as s:
            async with s.get(url,allow_redirects=False) as r:
                check(r); total=0; started=time.monotonic()
                with source.open('wb') as f:
                    async for chunk in r.content.iter_chunked(65536):
                        total+=len(chunk)
                        if total>INPUT_LIMIT: raise Rejected('File exceeds input limit.')
                        f.write(chunk)
                        speed=total/max(.01,time.monotonic()-started)
                        length=r.content_length
                        await report('Downloading file',f'{100*total/length:.1f}%' if length else '',f'{speed/1e6:.2f} MB/s',f'{max(0,(length-total)/speed):.0f}s' if length else 'Unknown')
    await report("Checking video dimensions", force=True)
    info=json.loads(await run('ffprobe','-v','error','-protocol_whitelist','file','-show_format','-show_streams','-of','json',str(source),timeout=20))
    duration=float(info['format'].get('duration',0))
    if not 0<duration<=3600: raise Rejected('Unsupported duration (maximum one hour).')
    if quality!='audio' and not any(s.get('codec_type')=='video' for s in info['streams']): raise Rejected('No video stream found.')
    out=folder/('video.mp3' if quality=='audio' else 'video.mp4')
    video=next((s for s in info['streams'] if s.get('codec_type')=='video'),{})
    audio=[s for s in info['streams'] if s.get('codec_type')=='audio']
    if quality!='audio':
        dw,dh,rotation=display_geometry(video)
    if quality!='audio' and rotation==0 and video.get('sample_aspect_ratio','1:1') in ('1:1','N/A',None) and (quality in {'original','best'} or min(video['width'],video['height'])<=int(quality)) and source.suffix=='.mp4' and source.stat().st_size<LIMIT and video.get('codec_name')=='h264' and all(s.get('codec_name')=='aac' for s in audio):
        return source
    if quality!='audio':
        dw,dh,rotation=display_geometry(video)
    await report('Processing media (ETA unavailable)',force=True)
    args=['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file','-threads','2','-i',str(source),'-map_metadata','-1','-map_chapters','-1']
    budget=int(45_000_000*8/duration/1000)
    if quality=='audio':
        if not any(s.get('codec_type')=='audio' for s in info['streams']): raise Rejected('No audio stream found.')
        args+=['-vn','-c:a','libmp3lame','-b:a',f'{min(128,budget)}k']
    else:
        cap=min(dw,dh) if quality in {'original','best'} else int(quality)
        factor=min(1,cap/min(dw,dh))
        width=max(2,round(dw*factor/2)*2); height=max(2,round(dh*factor/2)*2)
        bitrate=min(4000,max(64,budget-96))
        args+=['-b:v',f'{bitrate}k','-maxrate',f'{bitrate}k','-bufsize',f'{bitrate*2}k']
        # FFmpeg autorotates on decode; scale the displayed frame, not coded axes.
        args+=['-map','0:v:0','-map','0:a:0?','-vf',f'scale={width}:{height},setsar=1','-c:v','libx264','-preset','veryfast','-threads','2','-pix_fmt','yuv420p','-c:a','aac','-b:a','96k','-movflags','+faststart']
    await run(*args,'-fs',str(LIMIT+1),str(out))
    if not out.exists() or not 0<out.stat().st_size<LIMIT: raise Rejected('Output too large. Try a lower quality.')
    final=json.loads(await run('ffprobe','-v','error','-protocol_whitelist','file','-show_format','-show_streams','-of','json',str(out),timeout=20))
    if float(final['format'].get('duration',0))<duration-2: raise Rejected('Output was truncated. Try lower quality.')
    if quality!='audio':
        result=next((v for v in final['streams'] if v.get('codec_type')=='video'),None)
        if not result: raise Rejected('Output has no video stream.')
        ow,oh,_=display_geometry(result)
        if abs(ow/oh-dw/dh)/(dw/dh)>0.01 or (dw>dh and ow<oh) or (dw<dh and ow>oh):
            raise Rejected('Output orientation or aspect ratio differs from source.')
    return out


async def test_video(folder):
    out=folder/'test.mp4'
    await run('ffmpeg','-nostdin','-v','error','-f','lavfi','-i','testsrc2=size=320x240:rate=24','-t','3','-c:v','libx264','-pix_fmt','yuv420p','-movflags','+faststart',str(out),timeout=30)
    if not out.exists() or not 0<out.stat().st_size<LIMIT:
        raise Rejected('Test video generation failed.')
    return out