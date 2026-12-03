import os, re
from urllib.parse import urlsplit
from pathlib import PurePosixPath

class Rejected(ValueError): pass

YOUTUBE_MESSAGE = 'I can’t download this video unless you own it or it is explicitly licensed for download. I can still save the link, fetch metadata, or summarize it if transcripts are available.'

def validate(url):
    p = urlsplit(url)
    if len(url)>2000 or any(ord(c)<33 for c in url) or p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443) or p.fragment:
        raise Rejected('Send a valid HTTPS video URL.')
    host=p.hostname.lower()
    if host in {'youtube.com','www.youtube.com','m.youtube.com','youtu.be'}:
        raise Rejected(YOUTUBE_MESSAGE+' This version requires an authorized export or direct download link.')
    allowed={h.strip().lower() for h in os.getenv('APPROVED_HOSTS','').split(',') if h.strip()}
    if host not in allowed or p.query or not re.fullmatch(r'/[A-Za-z0-9_./%-]+',p.path) or '%' in p.path or '..' in p.path.split('/') or PurePosixPath(p.path).suffix.lower() not in {'.mp4','.webm','.mov','.m4v'}:
        raise Rejected('Only approved, explicitly downloadable HTTPS media files are supported.')
    exact={v.strip() for v in os.getenv("APPROVED_MEDIA_URLS", "").split(",") if v.strip()}
    if url not in exact:
        raise Rejected("This exact file has not been approved by the operator.")
    return p


def authorized_export(vid):
    import json
    try:
        mapping=json.loads(os.getenv('AUTHORIZED_EXPORTS','{}'))
        url=mapping.get(vid)
        if url:
            validate(url)
        return url
    except (ValueError, AttributeError, TypeError):
        return None