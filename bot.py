import asyncio, os, time, secrets, tempfile, logging
from pathlib import Path
from collections import deque
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from dotenv import load_dotenv
from policy import Rejected, YOUTUBE_MESSAGE, authorized_export
from youtube_info import video_id, lookup
from media import metadata, download, test_video, youtube_allowed, approve_video, quality_sizes
load_dotenv()
logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
dp=Dispatcher(); queue=asyncio.Queue(maxsize=10); pending={}; rates={}; busy=set(); probes=asyncio.Semaphore(2)

def rate_limit():
    try: return max(1,int(os.getenv("DOWNLOADS_PER_HOUR","1000000")))
    except ValueError: return 1000000

def permitted(uid):
    return str(uid) in {v.strip() for v in os.getenv('ALLOWED_USERS','').split(',')}

@dp.message(Command('start','help'))
async def help(m:Message):
    await m.answer('Send a YouTube link or approved public HTTPS video file link. Confirm permission if prompted. Choose Original quality, Best, 1080p, 720p, 480p, 360p or MP3. Maximum 49 MB; configurable hourly download limit. Only download content you have permission to use. Private bot: ask the operator for access.')

@dp.message(Command('test'))
async def test(m:Message):
    if m.chat.type!='private' or not m.from_user or not permitted(m.from_user.id): return
    uid=m.from_user.id
    if uid in busy or queue.full():
        await m.answer('Busy. Try again later.'); return
    now=time.monotonic(); history=rates.setdefault(uid,deque())
    while history and now-history[0]>=3600: history.popleft()
    if len(history)>=rate_limit():
        await m.answer('Rate limit reached.'); return
    history.append(now); busy.add(uid)
    queue.put_nowait((uid,None,'best'))
    await m.answer('Generating a three-second test video locally…')

def quality_keyboard(token,sizes=None):
    sizes=sizes or {}
    def display(label,q):
        return label + (f" · ~{sizes[q]/1e6:.1f} MB" if sizes.get(q) else " · size unknown")
    keys=[InlineKeyboardButton(text=display(label,q),callback_data=f'{token}:{q}') for label,q in [('Original quality','original'),('Best','best'),('1080p','1080'),('720p','720'),('480p','480'),('360p','360'),('Audio MP3','audio')]]
    return InlineKeyboardMarkup(inline_keyboard=[keys[:2],keys[2:4],keys[4:6],keys[6:]])

async def update_sizes(uid,token,url,message):
    try:
        async with probes:
            sizes=await asyncio.wait_for(quality_sizes(url),15)
        if pending.get(uid,(None,))[0]==token:
            await message.edit_reply_markup(reply_markup=quality_keyboard(token,sizes))
    except Exception:
        logging.info('Size unavailable; quality menu stays functional')

@dp.message(F.text)
async def link(m:Message):
    if m.chat.type!='private' or not m.from_user: return
    if not permitted(m.from_user.id):
        await m.answer('Access denied. Ask the operator to approve your Telegram ID.'); return
    uid=m.from_user.id; now=time.monotonic(); history=rates.setdefault(uid,deque())
    while history and now-history[0]>=3600: history.popleft()
    if uid in busy: await m.answer('A request is already active. Please wait.'); return
    if len(history)>=rate_limit(): await m.answer('Hourly download limit reached.'); return
    busy.add(uid)
    try:
        pending.pop(uid,None)
        url=m.text.strip()
        vid=video_id(url)
        if vid:
            await m.answer('Checking YouTube metadata…')
            try:
                async with probes: info=await asyncio.wait_for(lookup(vid),8)
            except Exception:
                info=None
                logging.warning('YouTube metadata unavailable; proceeding')
            if info:
                await m.answer(f"Title: {info['title'][:500]}\nChannel: {info['author'][:200]}\nDuration: {info['duration']}\nLicense: {info['license']}\nThumbnail: {info['thumbnail'] or 'Unavailable'}")
            else: await m.answer('Public metadata unavailable.')
            if youtube_allowed(vid):
                url="https://www.youtube.com/watch?v="+vid
            else:
                url=authorized_export(vid)
            if not url:
                token=secrets.token_hex(8)
                pending[uid]=(token,'https://www.youtube.com/watch?v='+vid,time.monotonic()+300)
                await m.answer('Only continue if you have permission to download this video using this method.',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='I have permission',callback_data=f'{token}:permit')],[InlineKeyboardButton(text='Cancel',callback_data=f'{token}:cancel')]]))
                return
            await m.answer('Authorized source found. Checking file…')
        if vid and youtube_allowed(vid):
            title,size=(info['title'] if info else vid),None
        else:
            async with probes: title,size=await asyncio.wait_for(metadata(url),30)
        token=secrets.token_hex(8); pending[uid]=(token,url,time.monotonic()+300)
        menu=await m.answer(f'{title}\nSelect quality. Sizes update if available:',reply_markup=quality_keyboard(token))
        if video_id(url):
            asyncio.create_task(update_sizes(uid,token,url,menu))
    except Rejected as e: await m.answer(str(e))
    except Exception: await m.answer('Could not inspect source. Check the URL or try later.')
    finally: busy.discard(uid)

@dp.callback_query()
async def choose(c:CallbackQuery):
    uid=c.from_user.id; entry=pending.get(uid); token,_,quality=(c.data or '').partition(':')
    if not permitted(uid) or not entry or token!=entry[0] or time.monotonic()>entry[2] or quality not in {'original','best','1080','720','480','360','audio','permit','cancel'} or uid in busy or not isinstance(c.message,Message) or c.message.chat.id!=uid:
        await c.answer('Invalid or expired selection.',show_alert=True); return
    if quality=='cancel':
        pending.pop(uid,None)
        await c.answer('Cancelled'); await c.message.edit_reply_markup(reply_markup=None); return
    if quality=='permit':
        vid=video_id(entry[1])
        if not vid:
            await c.answer('Invalid video.',show_alert=True); return
        approve_video(vid)
        new_token=secrets.token_hex(8)
        pending[uid]=(new_token,entry[1],time.monotonic()+300)
        await c.answer('Permission confirmed')
        await c.message.edit_reply_markup(reply_markup=None)
        menu=await c.message.answer('Choose quality. Size estimates will appear if available:',reply_markup=quality_keyboard(new_token))
        asyncio.create_task(update_sizes(uid,new_token,entry[1],menu))
        return
    vid=video_id(entry[1])
    if vid and not youtube_allowed(vid):
        await c.answer('Confirm permission first.',show_alert=True); return
    now=time.monotonic(); history=rates.setdefault(uid,deque())
    while history and now-history[0]>=3600: history.popleft()
    if len(history)>=rate_limit(): await c.answer('Hourly download limit reached.',show_alert=True); return
    if queue.full(): await c.answer('Queue full. Try again shortly.',show_alert=True); return
    history.append(now); pending.pop(uid); busy.add(uid); queue.put_nowait((uid,entry[1],quality)); await c.answer('Queued'); await c.message.edit_reply_markup(reply_markup=None); await c.message.answer('Download queued. Please wait.')

async def worker(bot):
    while True:
        uid,url,q=await queue.get()
        update_task=None
        try:
            status=await bot.send_message(uid,'Preparing download…')
            started=time.monotonic()
            latest='Preparing download'
            async def report(stage,percent='',speed='',eta='',force=False):
                nonlocal latest
                text=stage
                if percent:
                    try:
                        n=max(0,min(100,float(str(percent).strip().rstrip('%'))))
                        filled=int(n/10)
                        text+='\n'+'█'*filled+'░'*(10-filled)+f' {n:.1f}%'
                    except (ValueError,TypeError): pass
                if speed: text+='\nSpeed: '+str(speed)
                if eta: text+='\nRemaining (current stream): '+str(eta)
                latest=text
                logging.info('Progress: %s',stage[:120])
            async def updater():
                last=''
                while True:
                    snapshot=latest+f'\nElapsed: {int(time.monotonic()-started)}s'
                    if snapshot!=last:
                        try:
                            await asyncio.wait_for(status.edit_text(snapshot),5)
                            last=snapshot
                        except Exception:
                            logging.debug('Telegram progress edit unsuccessful')
                    await asyncio.sleep(3)
            update_task=asyncio.create_task(updater())
            with tempfile.TemporaryDirectory(prefix='video-') as tmp:
                out=await asyncio.wait_for(download(url,Path(tmp),q,report) if url else test_video(Path(tmp)),330)
                await report(f'Uploading to Telegram: {out.stat().st_size/1e6:.1f} MB (elapsed shown)')
                if q=='audio': await bot.send_audio(uid,FSInputFile(out),request_timeout=180)
                else: await bot.send_video(uid,FSInputFile(out),supports_streaming=True,request_timeout=180)
                update_task.cancel()
                await asyncio.gather(update_task,return_exceptions=True)
                update_task=None
                await status.edit_text(f'Completed ✓ | {out.stat().st_size/1e6:.2f} MB | {time.monotonic()-started:.1f}s')
        except Exception as e:
            logging.exception('Media job failed')
            try: await bot.send_message(uid,str(e) if isinstance(e,Rejected) else 'Download or delivery failed. Try again later.')
            except Exception: pass
        finally:
            if update_task:
                update_task.cancel()
                await asyncio.gather(update_task,return_exceptions=True)
            busy.discard(uid)
            queue.task_done()

async def main():
    bot=Bot(os.environ['BOT_TOKEN']); workers=[asyncio.create_task(worker(bot)) for _ in range(2)]
    try: await dp.start_polling(bot,close_bot_session=False)
    finally:
        for w in workers: w.cancel()
        await asyncio.gather(*workers,return_exceptions=True); await bot.session.close()
if __name__=='__main__': asyncio.run(main())