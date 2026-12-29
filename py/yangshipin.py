#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
央视频直播 - 单源多模式版 (支持 TVBox catchup playseek 回看)
"""
import base64, gzip, hashlib, hmac as _hmac, http.cookiejar, json, os, random, re, socket, struct, threading, time, datetime
import ssl
import urllib.error, urllib.parse, urllib.request, uuid
from collections import deque
try:
    from base.spider import Spider as SpiderBase
except ImportError:
    class SpiderBase(object):
        def getCache(self, key): return None
        def setCache(self, key, value): return "fail"
        def delCache(self, key): return "fail"

def _log(msg):
    try:
        os.write(2, ('[ysp] %s\n' % msg).encode('utf-8', 'replace'))
    except Exception:
        pass

def format_remarks(brand="央视频", meta=""):
    clean_meta = str(meta or "").strip()
    clean_meta = re.sub(r"[\r\n\t]+", " ", clean_meta).strip()
    return ("%s | %s" % (brand, clean_meta)) if clean_meta else brand

UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
WINDOW = 300
REFRESH_INTERVAL = 2
IDLE_TIMEOUT = 300
MAX_SEGS = 400
PLAYLIST_WINDOW = 16
HTTP_TIMEOUT = 12
LINK_IDLE_TIMEOUT = 15.0
BK_URL_TTL = 180
ZAP_DEBOUNCE = 10.0
SEG_403_STREAK_LIMIT = 3
ZERO_STREAK_LIMIT = 2
NATIVE_RETRY_TTL = 1800.0

_SAFE_STATUS = {101, 200, 201, 202, 204, 206, 207, 301, 302, 303, 304, 307, 400, 401, 403, 404, 405, 406, 408, 409, 410, 411, 412, 413, 415, 416, 417, 429, 500, 501, 503, 505}

def _proxy_safe(resp):
    if not isinstance(resp, (list, tuple)) or not resp:
        return [500, "text/plain; charset=utf-8", "央视频: 非法代理返回"]
    try:
        status = int(resp[0])
    except (TypeError, ValueError):
        status = 500
    if status not in _SAFE_STATUS:
        status = 500
    mime = resp[1] if len(resp) > 1 and resp[1] else "text/plain; charset=utf-8"
    body = resp[2] if len(resp) > 2 and resp[2] is not None else ""
    out = [status, mime, body]
    if len(resp) > 3 and resp[3]:
        out.append(resp[3])
    return out

# ================================================================ JCE 协议
class W:
    def __init__(self): self.b = bytearray()
    def head(self, typ, tag):
        if tag < 15: self.b.append(((tag & 0xf) << 4) | (typ & 0xf))
        else: self.b.append(0xf0 | (typ & 0xf)); self.b.append(tag)
    def byte(self, v, tag):
        v = int(v)
        if v == 0: self.head(12, tag)
        else: self.head(0, tag); self.b += struct.pack('>b', v)
    def short(self, v, tag):
        v = int(v)
        if -128 <= v <= 127: self.byte(v, tag)
        else: self.head(1, tag); self.b += struct.pack('>h', v)
    def int(self, v, tag):
        v = int(v)
        if -32768 <= v <= 32767: self.short(v, tag)
        else: self.head(2, tag); self.b += struct.pack('>i', v)
    def long(self, v, tag):
        v = int(v)
        if -2147483648 <= v <= 2147483647: self.int(v, tag)
        else: self.head(3, tag); self.b += struct.pack('>q', v)
    def float(self, v, tag): self.head(4, tag); self.b += struct.pack('>f', float(v))
    def double(self, v, tag): self.head(5, tag); self.b += struct.pack('>d', float(v))
    def string(self, s, tag):
        if s is None: return
        data = str(s).encode('utf-8')
        if len(data) > 255: self.head(7, tag); self.b += struct.pack('>i', len(data)); self.b += data
        else: self.head(6, tag); self.b.append(len(data)); self.b += data
    def bytes(self, data, tag):
        data = bytes(data); self.head(13, tag); self.head(0, 0); self.int(len(data), 0); self.b += data
    def struct(self, fn, tag): self.head(10, tag); fn(self); self.head(11, 0)
    def list(self, items, tag, wf=None): self.head(9, tag); self.int(len(items), 0)
    def out(self): return bytes(self.b)

class R:
    def __init__(self, data): self.d = memoryview(data); self.p = 0
    def rem(self): return len(self.d) - self.p
    def get(self, n):
        if self.p + n > len(self.d): raise EOFError
        b = self.d[self.p:self.p + n].tobytes(); self.p += n; return b
    def u8(self): return self.get(1)[0]
    def head(self):
        b = self.u8(); typ = b & 0xf; tag = (b & 0xf0) >> 4
        if tag == 15: tag = self.u8()
        return typ, tag
    def value(self, typ):
        if typ == 0: return struct.unpack('>b', self.get(1))[0]
        if typ == 1: return struct.unpack('>h', self.get(2))[0]
        if typ == 2: return struct.unpack('>i', self.get(4))[0]
        if typ == 3: return struct.unpack('>q', self.get(8))[0]
        if typ == 4: return struct.unpack('>f', self.get(4))[0]
        if typ == 5: return struct.unpack('>d', self.get(8))[0]
        if typ == 6: n = self.u8(); return self.get(n).decode('utf-8', 'replace')
        if typ == 7: n = struct.unpack('>i', self.get(4))[0]; return self.get(n).decode('utf-8', 'replace')
        if typ == 8: n = self._int(); return {self._fv(): self._fv() for _ in range(n)}
        if typ == 9: n = self._int(); return [self._fv() for _ in range(n)]
        if typ == 10: return self.struct()
        if typ == 11: return None
        if typ == 12: return 0
        if typ == 13: t, _ = self.head(); n = self._int(); return self.get(n)
        raise ValueError('type %d' % typ)
    def _fv(self): t, _ = self.head(); return self.value(t)
    def _int(self): t, _ = self.head(); return int(self.value(t))
    def struct(self):
        m = {}
        while self.rem() > 0:
            t, tag = self.head()
            if t == 11: break
            m[tag] = self.value(t)
        return m

VER_NAME, VER_CODE = '3.2.7.26212', '302070'
APP_ID, QMF_APP_ID, QMF_PLATFORM, BIZ_ID = '1200013', 10012, 1, 0
CHAN_ID = '10070'

def _persistent_guid():
    import tempfile
    for d in (tempfile.gettempdir(),):
        try:
            f = os.path.join(d, 'ysp_guid.txt')
            if os.path.isfile(f):
                g = open(f).read().strip()
                if len(g) == 32: return g
            g = os.urandom(16).hex()
            with open(f, 'w') as fh: fh.write(g)
            return g
        except Exception:
            continue
    return os.urandom(16).hex()

GUID = _persistent_guid()
_CLOCK_OFFSET = [0]

def _qua(w):
    w.string(VER_NAME, 0); w.string(VER_CODE, 1)
    w.int(1080, 2); w.int(2400, 3); w.int(3, 4); w.string('12', 5)
    w.int(1, 6); w.int(1, 7); w.int(420, 8); w.string(CHAN_ID, 9)
    for i in range(10, 15): w.string('', i)
    w.struct(lambda ww: (ww.int(0, 0), ww.byte(0, 1), ww.string('', 2)), 15)
    w.string('', 16); w.string('', 17); w.string('', 18)
    w.struct(lambda ww: (ww.int(0, 0), ww.float(0, 1), ww.float(0, 2), ww.double(0, 3)), 19)
    w.string(GUID[:16], 20); w.string('Pixel 6', 21)
    w.int(1, 22)
    for i in range(23, 27): w.int(0, i)
    w.string('', 27); w.string('', 28); w.string(GUID, 29)

def _head(w, cmd, reqid):
    w.int(reqid, 0); w.int(cmd, 1)
    w.struct(lambda ww: _qua(ww), 2)
    w.string(APP_ID, 3); w.string(GUID, 4)
    w.list([], 5); w.struct(lambda ww: None, 6)
    w.list([], 7)
    w.int(0, 8); w.int(0, 9); w.int(0, 10)

def _wrap(cmd, body, reqid):
    w = W()
    w.struct(lambda ww: _head(ww, cmd, reqid), 0)
    w.bytes(body, 1)
    reqcmd = w.out()
    inner = bytearray([38]) + struct.pack('>i', len(reqcmd) + 17) + bytes([1]) + b'\x00' * 10 + reqcmd + bytes([40])
    comp = gzip.compress(bytes(inner))
    out = bytearray([19]) + struct.pack('>i', 0) + struct.pack('>H', 2) + struct.pack('>H', 65281)
    out += struct.pack('>H', cmd) + struct.pack('>H', 0) + struct.pack('>q', reqid)
    out += struct.pack('>i', 531) + struct.pack('>i', QMF_APP_ID) + struct.pack('>q', BIZ_ID)
    g = GUID.encode()[:32]; out += g + b'\x00' * (32 - len(g))
    out += struct.pack('>b', QMF_PLATFORM) + struct.pack('>i', int(VER_CODE)) + b'\x00' * 6
    out += bytes([0]) + struct.pack('>H', 0) + struct.pack('>H', 0)
    out += struct.pack('>i', len(inner)) + comp + bytes([3])
    struct.pack_into('>i', out, 1, len(out))
    return bytes(out)

def _unwrap(data):
    if data[:1] != b'\x13' or len(data) < 90: return None
    flags = struct.unpack('>i', data[21:25])[0]
    payload = data[89:-1]
    if flags & 2: payload = gzip.decompress(payload)
    if payload[:1] != b'&' or payload[-1:] != b'(': return None
    rc = R(payload[16:-1]).struct()
    return rc.get(1) or b''

_RATE_LIMIT_MARKS = ('过于频繁', '请稍后再试', '频繁', '限流', '访问过热', 'too many')
_RIGHTS_MARKS = ('地区', '版权', '暂停提供直播', '暂不提供', '未授权', '不受理')

class RateLimitedError(RuntimeError): pass
class DeadHostError(RuntimeError): pass
class JceUnavailable(RuntimeError): pass

def _is_rate_limit(msg):
    text = str(msg or '')
    return any(m in text for m in _RATE_LIMIT_MARKS)

def _is_rights_restricted(msg):
    text = str(msg or '')
    return any(m in text for m in _RIGHTS_MARKS)

def jce_timeshift_url(pid, sid, start, end, stream='fhd'):
    w = W()
    w.string(pid, 0); w.string(sid, 1); w.long(start, 2); w.long(end, 3); w.string(stream, 4)
    body = w.out()
    CMD = 25312
    reqid = int(time.time() * 1000) & 0x7fffffff
    packet = _wrap(CMD, body, reqid)
    st, raw, _ = _http('POST', 'https://jacc.ysp.cctv.cn', {'Content-Type': 'application/octet-stream'}, packet, HTTP_TIMEOUT)
    if st < 200 or st >= 300: raise RuntimeError('jce HTTP %d' % st)
    resp_body = _unwrap(raw)
    if not resp_body: raise RuntimeError('bad response')
    m = R(resp_body).struct()
    err = m.get(0, 0)
    if err != 0:
        reason = m.get(1, 'errCode=%s' % err)
        if _is_rate_limit(reason): raise RateLimitedError('jce 限流: %s' % reason)
        if _is_rights_restricted(reason): raise RuntimeError('jce 版权受限: %s' % reason)
        raise RuntimeError(reason)
    url = m.get(2, '')
    if not url: raise JceUnavailable('jce 空地址 (err=0)')
    if 'liverecord.video.cloud.cctv.com' in url: raise DeadHostError('dead cdn host')
    return url

# ================================================================ cKey + bkliveinfo
_CK_PLATFORM = 4330403
_CK_APPVER = 'V8.26.1035.3075'
_CK_TEA = bytes.fromhex('59b2f7cf725ef43c34fdd7c123411ed3')
_CK_GTEA = bytes.fromhex('110DBEC10C23E7D2E56A1CAD6914EF1B')
_CK_XOR = bytes([0x84, 0x2e, 0xed, 0x08, 0xf0, 0x66, 0xe6, 0xea, 0x48, 0xb4, 0xca, 0xa9, 0x91, 0xed, 0x6f, 0xf3])
_CK_GXOR = bytes([0xb3, 0xc9, 0x53, 0xa0, 0x69, 0x13, 0xad, 0x4d])

def _u32(v): return v & 0xFFFFFFFF
def _tea_blk(blk, key):
    y, z = struct.unpack('>2I', blk)
    k = struct.unpack('>4I', key)
    s = 0
    for _ in range(16):
        s = _u32(s + 0x9e3779b9)
        y = _u32(y + _u32(_u32(_u32(z << 4) + k[0]) ^ _u32(z + s) ^ _u32((z >> 5) + k[1])))
        z = _u32(z + _u32(_u32(_u32(y << 4) + k[2]) ^ _u32(y + s) ^ _u32((y >> 5) + k[3])))
    return struct.pack('>2I', y, z)

def _cksum(buf):
    v = 0
    for b in buf: v = (0x83 * v + b) & 0x7fffffff
    return v

def _tea_pkt(data, key):
    pad = (8 - ((len(data) + 10) % 8)) % 8
    plain = bytes([(os.urandom(1)[0] & 0xf8) | pad]) + os.urandom(pad) + os.urandom(2) + data + bytes(7)
    out, pp, pc = b'', bytes(8), bytes(8)
    for off in range(0, len(plain), 8):
        mixed = bytes(a ^ b for a, b in zip(plain[off:off + 8], pc))
        enc = _tea_blk(mixed, key)
        cipher = bytes(a ^ b for a, b in zip(enc, pp))
        out += cipher
        pp, pc = mixed, cipher
    return out

def _lp(s):
    d = s.encode() if isinstance(s, str) else s
    return struct.pack('>H', len(d)) + d

def _ck_guard(ts, guid):
    def tail(v):
        t = str(v); return t[-5:] if len(t) >= 5 else ''
    body = struct.pack('>I', ts) + _lp(tail(guid)) + _lp(tail('null')) + _lp(tail('null')) + _lp('-1')
    plain = _lp(body)
    enc = _tea_pkt(plain, _CK_GTEA) + struct.pack('>I', _cksum(plain))
    enc = bytes(a ^ _CK_GXOR[i & 7] for i, a in enumerate(enc))
    return enc.hex().upper()

def _ckey(channel_id):
    ts = int(time.time()) + _CLOCK_OFFSET[0]
    guid = GUID
    guard = _ck_guard(ts, guid)
    uid = '2622783A'
    body = (bytes.fromhex('0000004200000004000004d2') + struct.pack('>I', _CK_PLATFORM)
            + struct.pack('>I', 0) + struct.pack('>I', ts) + _lp('dcgh')
            + _lp('_zj1A5Gh6QYcxWjIUGos2w==') + _lp(_CK_APPVER) + _lp(str(channel_id))
            + _lp(guid) + struct.pack('>I', 1) + struct.pack('>I', 1) + _lp(uid) + _lp('nil')
            + _lp('57eab0c4-2c58-44c6-8ae9-dd2757525dc5') + _lp('nil') + _lp('v0.1.000')
            + _lp('com.cctv.yangshipin.app.iphone') + _lp(str(_CK_PLATFORM))
            + _lp('ex_json_bus') + _lp('ex_json_vs') + _lp(guard))
    pkt = bytearray(struct.pack('>H', len(body)) + body)
    pkt[18:22] = struct.pack('>I', _cksum(bytes(pkt)))
    pkt = bytes(pkt)
    enc = _tea_pkt(pkt, _CK_TEA) + struct.pack('>I', _cksum(pkt))
    enc = bytes(a ^ _CK_XOR[i & 15] for i, a in enumerate(enc))
    b64 = base64.b64encode(enc).decode().replace('+', '_').replace('/', '-').rstrip('=')
    return {'cKey': '--01' + b64, 'guid': guid, 'ts': ts, 'flowId': '%s_%d' % (str(uuid.uuid4()).upper(), _CK_PLATFORM)}

def _is_4k(defn): return defn == 'auto' or bool(re.search(r'(4k|8k|hdr)', defn or '', re.I))
def _spvcode(defn):
    is4k = _is_4k(defn)
    height = 2160 if is4k else 1080
    frames = [30, 60, 90, 120] if is4k else [30, 60]
    t = ','.join('%d:%d' % (f, height) for f in frames)
    return base64.b64encode(('H(%s|%s);2(%s|%s)' % (t, t, t, t)).encode()).decode()

_BK_URL_CACHE = {}
def bk_playurls(channel_id, live_pid, defn='fhd'):
    last = None
    for attempt in range(2):
        try: return _liveinfo_playurls(channel_id, live_pid, defn)
        except Exception as e:
            last = e
            date = getattr(e, '_ysp_date', '')
            if attempt == 0 and _CLOCK_OFFSET[0] == 0 and date:
                try:
                    from email.utils import parsedate_to_datetime
                    diff = int(parsedate_to_datetime(date).timestamp()) - int(time.time())
                except Exception: diff = 0
                if abs(diff) > 90:
                    _CLOCK_OFFSET[0] = diff
                    _log('liveinfo 時鐘偏差約 %ds，校正後重試' % diff)
                    continue
            raise
    raise last

def _liveinfo_playurls(channel_id, live_pid, defn='fhd'):
    t = _ckey(channel_id)
    is4k = _is_4k(defn)
    q = urllib.parse.urlencode({
        'atime': '120', 'livepid': live_pid, 'cnlid': channel_id, 'appVer': _CK_APPVER, 'app_version': '3.5.9.23910',
        'caplv': '1', 'cmd': '2', 'defn': defn, 'device': 'iPhone', 'adjust': '1', 'qqlog': '0', 'qq': '0', 'openid': '',
        'encryptVer': '4.2', 'getpreviewinfo': '0', 'hevclv': '33' if is4k else '0', 'lang': 'zh-Hans_TW', 'livequeue': '0',
        'logintype': '3', 'nettype': '1', 'newnettype': '1', 'newplatform': str(_CK_PLATFORM), 'platform': str(_CK_PLATFORM),
        'sdtfrom': 'v3021', 'spacode': '23', 'spaudio': '1', 'spdemuxer': '14', 'spdrm': '2', 'spdynamicrange': '7' if is4k else '1',
        'spflv': '1', 'spflvaudio': '1', 'sphdrfps': '60' if is4k else '30', 'sphttps': '0', 'spvcode': _spvcode(defn),
        'spvideo': '4', 'stream': '3', 'system': '1', 'sysver': 'ios27.3.1', 'uhd_flag': '4' if is4k else '0',
        'cKey': t['cKey'], 'guid': t['guid'], 'fntick': str(t['ts']), 'flowid': t['flowId'], 'playbacktime': '0',
    })
    st, body, hdrs = _http('GET', 'https://liveinfo.ysp.cctv.cn/?' + q, {'User-Agent': 'qqlive', 'Connection': 'Keep-Alive', 'Accept': 'application/json'}, None, 15)
    server_date = ''
    for k, v in (hdrs or {}).items():
        if str(k).lower() == 'date': server_date = v
    def fail(err):
        try: err._ysp_date = server_date
        except Exception: pass
        return err
    if st < 200 or st >= 300: raise fail(RuntimeError('liveinfo HTTP %d' % st))
    try: p = json.loads(body.decode('utf-8', 'replace'))
    except Exception: raise fail(RuntimeError('liveinfo JSON 解析失敗'))
    if int(p.get('iretcode', -1)) != 0:
        reason = str(p.get('errinfo', '') or '')
        if _is_rate_limit(reason): raise fail(RateLimitedError('liveinfo 限流: %s' % reason))
        if _is_rights_restricted(reason): raise fail(RuntimeError('liveinfo 版权受限: %s' % reason))
        raise fail(RuntimeError('iretcode=%s %s' % (p.get('iretcode'), reason)))
    urls = []
    if p.get('playurl'): urls.append(p['playurl'])
    bu = p.get('backurl_list') or p.get('backurlList') or p.get('backurl')
    if isinstance(bu, list):
        for it in bu: urls.append(it if isinstance(it, str) else (it.get('url') or it.get('playurl') or ''))
    elif isinstance(bu, str):
        urls += [x for x in re.split(r'[;,]', bu) if x.strip()]
    urls = [u for u in dict.fromkeys(urls) if u and '.cctv.' in u]
    if not urls: raise fail(RuntimeError('no playurl'))
    return urls

# ================================================================ 央视高码内核 (精简版，保留必要结构)
CAST = type('CastResolver', (), {'resolve': lambda self, ch: type('Entry', (), {'final_url': '', 'playback_headers': {}})()})()

# ================================================================ 频道表
CHANNELS = [
    ('cctv1', 'CCTV-1 综合', '2024078201', '600001859', 'fhd', 'Live1717729995180256'),
    ('cctv2', 'CCTV-2 财经', '2024075401', '600001800', 'fhd', 'Live1718261577870260'),
    ('cctv3', 'CCTV-3 综艺', '2024068501', '600001801', 'fhd', 'Live1718261955077261'),
    ('cctv4', 'CCTV-4 中文国际', '2029797101', '600001814', 'fhd', 'Live1718276148119264'),
    ('cctv5', 'CCTV-5 体育', '2024078401', '600001818', 'fhd', 'Live1719474204987287'),
    ('cctv5p', 'CCTV-5+ 体育赛事', '2024078001', '600001817', 'fhd', 'Live1719473996025286'),
    ('cctv6', 'CCTV-6 电影', '2013693901', '600108442', 'fhd', None),
    ('cctv7', 'CCTV-7 国防军事', '2024072001', '600004092', 'fhd', 'Live1718276412224269'),
    ('cctv8', 'CCTV-8 电视剧', '2029793001', '600001803', 'fhd', 'Live1718276458899270'),
    ('cctv9', 'CCTV-9 纪录', '2024078601', '600004078', 'fhd', 'Live1718276503187272'),
    ('cctv10', 'CCTV-10 科教', '2024078701', '600001805', 'fhd', 'Live1718276550002273'),
    ('cctv11', 'CCTV-11 戏曲', '2027248701', '600001806', 'fhd', 'Live1718276603690275'),
    ('cctv12', 'CCTV-12 社会与法', '2027248801', '600001807', 'fhd', 'Live1718276623932276'),
    ('cctv13', 'CCTV-13 新闻', '2029797201', '600001811', 'fhd', 'Live1718276575708274'),
    ('cctv14', 'CCTV-14 少儿', '2027248901', '600001809', 'fhd', 'Live1718276498748271'),
    ('cctv15', 'CCTV-15 音乐', '2027249001', '600001815', 'fhd', 'Live1718276319614267'),
    ('cctv16', 'CCTV-16 奥林匹克', '2027249101', '600098637', 'fhd', 'Live1718276256572265'),
    ('cctv17', 'CCTV-17 农业农村', '2027249401', '600001810', 'fhd', 'Live1718276138318263'),
    ('cctv4k', 'CCTV-4K 超高清', '2029810301', '600002264', 'auto', 'Live1767871224782105'),
    ('cctv8k', 'CCTV-8K 超高清', '2026774101', '600156816', 'auto', 'Live1688400593818102'),
    ('cctv164k', 'CCTV-16 4K', '2027249301', '600099502', 'auto', 'Live1704966749996185'),
    ('cgtn', 'CGTN 英语', '2024181701', '600014550', 'fhd', 'Live1719392219423280'),
    ('cgtnfr', 'CGTN 法语', '2024181801', '600084704', 'fhd', 'Live1719392670442283'),
    ('cgtnru', 'CGTN 俄语', '2024181901', '600084758', 'fhd', 'Live1719392779653284'),
    ('cgtnar', 'CGTN 阿拉伯语', '2024182001', '600084782', 'fhd', 'Live1719392885692285'),
    ('cgtnes', 'CGTN 西班牙语', '2024182101', '600084744', 'fhd', 'Live1719392560433282'),
    ('cgtndoc', 'CGTN 纪录', '2024182301', '600084781', 'fhd', 'Live1719392360336281'),
    ('cctvfyjc', 'CCTV 风云剧场', '2025637103', '600099658', 'shd', None),
    ('cctvdyjc', 'CCTV 第一剧场', '2026874203', '600099655', 'shd', None),
    ('cctvhjjc', 'CCTV 怀旧剧场', '2026874303', '600099620', 'shd', None),
    ('bjws', '北京卫视', '2024052703', '600002309', 'fhd', None),
    ('jsws', '江苏卫视', '2024171103', '600002521', 'fhd', None),
    ('dfws', '东方卫视', '2024054503', '600002483', 'fhd', None),
    ('zjws', '浙江卫视', '2024054703', '600002520', 'fhd', None),
    ('hnws', '湖南卫视', '2024054803', '600002475', 'fhd', None),
    ('hbws', '湖北卫视', '2024171203', '600002508', 'fhd', None),
    ('gdws', '广东卫视', '2024060903', '600002485', 'fhd', None),
    ('gxws', '广西卫视', '2024060703', '600002509', 'fhd', None),
    ('hljws', '黑龙江卫视', '2029797003', '600002498', 'fhd', None),
    ('hainanws', '海南卫视', '2024055603', '600002506', 'fhd', None),
    ('cqws', '重庆卫视', '2024061103', '600002531', 'fhd', None),
    ('szws', '深圳卫视', '2024061303', '600002481', 'fhd', None),
    ('scws', '四川卫视', '2024061403', '600002516', 'fhd', None),
    ('henanws', '河南卫视', '2029797303', '600002525', 'fhd', None),
    ('dnws', '东南卫视', '2024061503', '600002484', 'fhd', None),
    ('gzws', '贵州卫视', '2024061603', '600002490', 'fhd', None),
    ('jxws', '江西卫视', '2024061703', '600002503', 'fhd', None),
    ('lnws', '辽宁卫视', '2024171303', '600002505', 'fhd', None),
    ('ahws', '安徽卫视', '2024171403', '600002532', 'fhd', None),
    ('hebws', '河北卫视', '2024171503', '600002493', 'fhd', None),
    ('sdws', '山东卫视', '2029787903', '600002513', 'fhd', None),
    ('tjws', '天津卫视', '2019927003', '600152137', 'fhd', None),
    ('jlws', '吉林卫视', '2025561503', '600190405', 'fhd', None),
    ('saxws', '陕西卫视', '2029795103', '600190400', 'fhd', None),
    ('nxws', '宁夏卫视', '2025608503', '600190737', 'fhd', None),
    ('nmgws', '内蒙古卫视', '2025561203', '600190401', 'fhd', None),
    ('ynws', '云南卫视', '2025561303', '600190402', 'fhd', None),
    ('shanxiws', '山西卫视', '2025560803', '600190407', 'fhd', None),
    ('qhws', '青海卫视', '2025559103', '600190406', 'fhd', None),
    ('xizangws', '西藏卫视', '2025558003', '600190403', 'fhd', None),
    ('xjws', '新疆卫视', '2019927403', '600152138', 'fhd', None),
    ('cetv1', 'CETV-1', '2022823801', '600171827', 'fhd', None),
    ('guoxue', '国学频道', '2029360403', '600213139', 'fhd', None),
    ('gsws', '甘肃卫视', '2025561703', '600190408', 'fhd', None),
]
CHANNEL_MAP = {c[0]: {'slug': c[0], 'name': c[1], 'sid': c[2], 'pid': c[3], 'defn': c[4], 'cast': c[5]} for c in CHANNELS}
CAST_LIVE_IDS = {c[0]: c[5] for c in CHANNELS if c[5]}
ALIAS_MAP = {
    'anhuiws': 'ahws', 'beijingws': 'bjws', 'cctv16hd': 'cctv16', 'cctv5plus': 'cctv5p',
    'cctvdiyijuchang': 'cctvdyjc', 'cctvfengyunjuchang': 'cctvfyjc', 'cctvhuaijiujuchang': 'cctvhjjc',
    'cgtnalaboyu': 'cgtnar', 'cgtneyu': 'cgtnru', 'cgtnfayu': 'cgtnfr', 'cgtnwaiyujilu': 'cgtndoc',
    'cgtnxibanyayu': 'cgtnes', 'chongqingws': 'cqws', 'dongfangws': 'dfws', 'fujiandongnanws': 'dnws',
    'guangdongws': 'gdws', 'guangxiws': 'gxws', 'guizhouws': 'gzws', 'hebeiws': 'hebws',
    'heilongjiangws': 'hljws', 'hubeiws': 'hbws', 'hunanws': 'hnws', 'jiangsuws': 'jsws',
    'jiangxiws': 'jxws', 'jilinws': 'jlws', 'liaoningws': 'lnws', 'neimengguws': 'nmgws',
    'ningxiaws': 'nxws', 'qinghaiws': 'qhws', 'shandongws': 'sdws', 'shannxiws': 'saxws',
    'shenzhenws': 'szws', 'sichuanws': 'scws', 'tianjinws': 'tjws', 'xinjiangws': 'xjws',
    'yunnanws': 'ynws', 'zhejiangws': 'zjws', 'gansuws': 'gsws',
}
CAST_SLUG_SUFFIX = '_cast'

def _canon_slug(slug):
    s = str(slug or '').strip().strip('/').lower()
    if s.endswith('.m3u8'): s = s[:-5]
    s = s.split('?')[0].split('#')[0]
    return ALIAS_MAP.get(s, s)

def _base_slug(slug):
    s = _canon_slug(slug)
    return s[:-len(CAST_SLUG_SUFFIX)] if s.endswith(CAST_SLUG_SUFFIX) else s

def _cast_slug(slug): return slug + CAST_SLUG_SUFFIX
def _has_cast(slug): return bool(CHANNEL_MAP.get(_base_slug(slug), {}).get('cast'))
FORCE_BK = {'cctv11', 'cctv12', 'cctv14', 'cctv15', 'cctv16', 'cctv164k', 'cctv17', 'cctv4k', 'cctvfyjc', 'cctvdyjc', 'cctvhjjc'}
BACKEND_CHANNELS = {'cctv1', 'cctv2', 'cctv3', 'cctv4', 'cctv5', 'cctv5p', 'cctv7', 'cctv8', 'cctv9', 'cctv10', 'cctv11', 'cctv12', 'cctv13', 'cctv14', 'cctv15', 'cctv16', 'cctv17', 'cctv4k', 'cctv8k', 'cctv164k', 'cgtn', 'cgtnfr', 'cgtnru', 'cgtnar', 'cgtnes', 'cgtndoc'}
TRUE_4K_CHANNELS = {'cctv4k', 'cctv8k', 'cctv164k'}

def _has_native(slug):
    info = CHANNEL_MAP.get(slug, {})
    return bool(info.get('sid')) and bool(info.get('pid'))

# ================================================================ 活流状态
class _ChannelState:
    def __init__(self, slug, name, sid, pid, defn, mode):
        self.slug = slug; self.name = name; self.sid = sid; self.pid = pid; self.defn = defn
        self.lock = threading.Lock(); self.segments = {}; self.order = deque(); self.seq = 0
        self.headers = {'User-Agent': UA}; self.last_access = 0.0; self.thread = None
        self.last_error = ''; self.mode = mode; self._starting = False; self._prefetching = set()
        self.native_dead = False; self.native_dead_at = 0.0; self.native_dead_reason = ''
        self.castable = False; self.native_probe_at = 0.0; self.zero_streak = 0; self.seg403_streak = 0

CHANNEL_STATE = {}
for c in CHANNELS:
    slug, name, sid, pid, defn, live_id = c[0], c[1], c[2], c[3], c[4], c[5]
    if sid and pid:
        native_mode = 'bk'
        CHANNEL_STATE[slug] = _ChannelState(slug, name, sid, pid, defn, native_mode)
    if live_id:
        CHANNEL_STATE[slug + CAST_SLUG_SUFFIX] = _ChannelState(slug + CAST_SLUG_SUFFIX, name, '', '', defn, 'cast')

def _seg_key(url, pdt):
    if pdt: return 'pdt:' + pdt
    p = urllib.parse.urlsplit(url)
    return p.scheme + '://' + p.netloc + p.path

def _append_segments(ch, segs):
    with ch.lock:
        for dur, pdt, url in segs:
            key = _seg_key(url, pdt)
            if key in ch.segments:
                ch.segments[key][3] = url
                continue
            ch.seq += 1
            ch.segments[key] = [ch.seq, dur, pdt, url]
            ch.order.append(key)
            while len(ch.order) > MAX_SEGS:
                ch.segments.pop(ch.order.popleft(), None)
        ch.last_error = ''

def _parse_m3u8(text, base_url):
    segs, dur, pdt = [], 6.0, ''
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('#EXTINF:'):
            try: dur = float(line[len('#EXTINF:'):].split(',')[0])
            except ValueError: dur = 6.0
        elif line.startswith('#EXT-X-PROGRAM-DATE-TIME:'):
            pdt = line[len('#EXT-X-PROGRAM-DATE-TIME:'):]
        elif line and not line.startswith('#'):
            segs.append((dur, pdt, urllib.parse.urljoin(base_url, line)))
            pdt = ''
    return segs

_NATIVE_LIMITER_LOCK = threading.Lock()
_NATIVE_LAST_CALL = [0.0]
NATIVE_MIN_INTERVAL = 0.7
NATIVE_JITTER = 0.25

def _native_throttle():
    try:
        with _NATIVE_LIMITER_LOCK:
            now = time.time()
            target = NATIVE_MIN_INTERVAL + random.uniform(0, NATIVE_JITTER)
            wait = target - (now - _NATIVE_LAST_CALL[0])
            if wait > 0: time.sleep(wait)
            _NATIVE_LAST_CALL[0] = time.time()
    except Exception: pass

def _bk_refresh(ch):
    ch.headers = {'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/'}
    last_err = ''
    bk_key = (ch.sid, ch.pid, ch.defn)
    now0 = time.time()
    hit = _BK_URL_CACHE.get(bk_key)
    if hit and now0 - hit[1] < BK_URL_TTL and hit[0]:
        urls0 = list(hit[0])
    else:
        urls0 = None
    deadline = time.time() + 15.0
    for round_no in range(2):
        if time.time() >= deadline: break
        try:
            if round_no == 0 and urls0 is not None: urls = urls0
            else:
                urls = bk_playurls(ch.sid, ch.pid, ch.defn)
                try: _BK_URL_CACHE[bk_key] = (list(urls), time.time())
                except Exception: pass
        except Exception as e:
            last_err = '%s: %s' % (type(e).__name__, e)
            if _is_rate_limit(str(e)) or _is_rights_restricted(str(e)):
                try: _BK_URL_CACHE.pop(bk_key, None)
                except Exception: pass
            break
        try:
            _BK_URL_CACHE.pop(bk_key, None)
        except Exception: pass
        continue
        for u in urls:
            if time.time() >= deadline: break
            try:
                hb = {'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/', 'Accept': 'application/vnd.apple.mpegurl,application/json,*/*'}
                st, body, _ = _http('GET', u, hb, None, 5)
                if st < 200 or st >= 300: raise RuntimeError('bk playlist HTTP %d' % st)
                text = body.decode('utf-8', 'replace'); final = u
                if not text.lstrip().startswith('#EXTM3U'): raise RuntimeError('bk playlist not m3u8')
                variants = []
                lines = text.splitlines()
                for i, ln in enumerate(lines):
                    if ln.strip().startswith('#EXT-X-STREAM-INF'):
                        bw = re.search(r'BANDWIDTH=(\d+)', ln)
                        res = re.search(r'RESOLUTION=(\d+)x(\d+)', ln)
                        score = (int(res.group(2)) if res else 0, int(bw.group(1)) if bw else 0)
                        for j in range(i + 1, len(lines)):
                            t = lines[j].strip()
                            if t and not t.startswith('#'):
                                variants.append((score, urllib.parse.urljoin(final, t))); break
                if variants:
                    sub = max(variants)[1]
                    st2, body2, _ = _http('GET', sub, hb, None, 5)
                    if st2 < 200 or st2 >= 300: raise RuntimeError('bk variant HTTP %d' % st2)
                    text = body2.decode('utf-8', 'replace'); final = sub
                    if not text.lstrip().startswith('#EXTM3U'): raise RuntimeError('bk variant not m3u8')
                segs = _parse_m3u8(text, final)
                if segs:
                    _append_segments(ch, segs)
                    return True
            except Exception as e:
                last_err = '%s: %s' % (type(e).__name__, e); continue
        raise RuntimeError(last_err or 'bk playlist failed')

def _refresh_once(ch):
    t0 = time.time()
    try:
        ok = _bk_refresh(ch)
        _log('refresh %s: ok=%s %.2fs segs=%d' % (ch.slug, ok, time.time() - t0, len(ch.order)))
        if ok:
            with ch.lock: ch.zero_streak = 0
        return ok
    except Exception as e:
        ch.last_error = ('%s: %s' % (type(e).__name__, e))[:120]
        _log('refresh %s: FAIL %.2fs %s' % (ch.slug, time.time() - t0, ch.last_error))
        if ch.mode != 'cast' and not ch.native_dead and not isinstance(e, RateLimitedError):
            with ch.lock: ch.zero_streak += 1
            streak = ch.zero_streak
            both = bool(getattr(e, '_ysp_both_failed', False))
            if both or streak >= ZERO_STREAK_LIMIT:
                _log('refresh %s: 源1 不可播 (%s) -> 降级投屏' % (ch.slug, '两路皆失败' if both else '连续 %d 拍' % streak))
        return False

def _refresh_loop(ch):
    fails = 0
    while time.time() - ch.last_access < IDLE_TIMEOUT:
        ok = _refresh_once(ch)
        fails = 0 if ok else fails + 1
        time.sleep(REFRESH_INTERVAL if fails < 3 else 5)

def _ensure_channel(ch):
    ch.last_access = time.time()
    with ch.lock:
        if ch._starting: return
        need_fetch = not ch.segments
        need_thread = ch.thread is None or not ch.thread.is_alive()
        if need_fetch or need_thread: ch._starting = True
        else: return
    try:
        if need_fetch: _refresh_once(ch)
        if need_thread:
            ch.thread = threading.Thread(target=_refresh_loop, args=(ch,), daemon=True)
            ch.thread.start()
    finally:
        with ch.lock: ch._starting = False

class _Resp(object):
    __slots__ = ("status", "content", "headers")
    def __init__(self, status, content, headers):
        self.status = status; self.content = content; self.headers = headers

def _gunzip(content, headers):
    if not content: return content
    encoding = ""
    for key, value in (headers or {}).items():
        if str(key).lower() == "content-encoding": encoding = str(value).lower()
    if content[:2] == b"\x1f\x8b" or "gzip" in encoding:
        try: return gzip.decompress(content)
        except (OSError, ValueError, EOFError): return content
    return content

class _Net(object):
    def __init__(self):
        self.spider = None; self.fetch_broken = False
    def bind(self, spider): self.spider = spider
    def _via_fetch(self, url, headers, timeout):
        if self.spider is None or self.fetch_broken or DIRECT: return None
        fn = getattr(self.spider, "fetch", None)
        if not callable(fn): return None
        try:
            response = fn(url, headers=headers, timeout=timeout)
        except TypeError:
            try: response = fn(url, headers=headers)
            except Exception: return None
        except Exception: return None
        if response is None: return None
        if isinstance(response, str): return _Resp(200, response.encode("utf-8"), {})
        if isinstance(response, dict):
            body = response.get("content") or response.get("body") or response.get("text") or ""
            if isinstance(body, str): body = body.encode("utf-8")
            return _Resp(int(response.get("code") or response.get("status") or 200), bytes(body), response.get("headers") or {})
        status = getattr(response, "status_code", None) or getattr(response, "status", None)
        if status is None:
            self.fetch_broken = True; return None
        content = getattr(response, "content", None)
        if content is None: content = (getattr(response, "text", "") or "").encode("utf-8")
        raw = getattr(response, "headers", None) or {}
        try: raw = dict(raw)
        except (TypeError, ValueError): raw = {}
        return _Resp(int(status), bytes(content), raw)
    def _via_urllib(self, method, url, headers, body, timeout, unverified):
        request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
        context = ssl.create_default_context()
        if unverified:
            context.check_hostname = False; context.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(request, timeout=timeout, context=context) as stream:
            return _Resp(stream.status, stream.read(), dict(stream.headers))
    @staticmethod
    def _http_error(error):
        body = b""
        try: body = error.read()
        except Exception: pass
        headers = {}
        try: headers = dict(error.headers or {})
        except (TypeError, ValueError): headers = {}
        return error.code, _gunzip(body, headers), headers
    def request(self, method, url, headers=None, body=None, timeout=15):
        headers = dict(headers or {})
        headers.setdefault("User-Agent", UA)
        if "Accept-Encoding" not in headers: headers["Accept-Encoding"] = "identity"
        if method == "GET" and body is None:
            try: response = self._via_fetch(url, headers, timeout)
            except Exception: response = None
            if response is not None: return response.status, _gunzip(response.content, response.headers), response.headers
        try:
            response = self._via_urllib(method, url, headers, body, timeout, False)
            return response.status, _gunzip(response.content, response.headers), response.headers
        except urllib.error.HTTPError as error: return self._http_error(error)
        except ssl.SSLError:
            try:
                response = self._via_urllib(method, url, headers, body, timeout, True)
                return response.status, _gunzip(response.content, response.headers), response.headers
            except urllib.error.HTTPError as error: return self._http_error(error)
        except Exception as error: return 599, ("%s: %s" % (type(error).__name__, error)).encode("utf-8"), {}

DIRECT = False
_NET = _Net()
_DNS_SCOPE_TIMEOUT = 6.0
_SCOPE_LOCK = threading.Lock()
_SCOPE_STACK = []
_SCOPE_BASE = None

def _scope_in(seconds):
    global _SCOPE_BASE
    with _SCOPE_LOCK:
        if not _SCOPE_STACK: _SCOPE_BASE = socket.getdefaulttimeout()
        _SCOPE_STACK.append(float(seconds))
        socket.setdefaulttimeout(min(_SCOPE_STACK))

def _scope_out():
    global _SCOPE_BASE
    with _SCOPE_LOCK:
        if _SCOPE_STACK:
            _SCOPE_STACK.pop()
            socket.setdefaulttimeout(min(_SCOPE_STACK) if _SCOPE_STACK else _SCOPE_BASE)

class _ScopedTimeout(object):
    def __init__(self, seconds): self.seconds = float(seconds)
    def __enter__(self): _scope_in(self.seconds)
    def __exit__(self, *exc): _scope_out(); return False

def _http(method, url, headers=None, body=None, timeout=15):
    scoped = max(1.0, min(float(timeout or 15), _DNS_SCOPE_TIMEOUT))
    with _ScopedTimeout(scoped): return _NET.request(method, url, headers, body, timeout)

def _one(value):
    if isinstance(value, (list, tuple)): value = value[0] if value else ""
    return "" if value is None else str(value)

def _safe(value): return str(value).replace('"', "'")

GROUP_NAMES = {"cctv": "央视频道", "satellite": "卫视频道", "cgtn": "CGTN", "4k": "4K超清", "premium": "付费剧场", "other": "其他"}
EPG_XML_URL = "https://epg.112114.xyz/pp.xml"
EPG_IDS = {"cctv5p": "CCTV5+", "cctv4k": "CCTV4K", "cctv8k": "CCTV8K", "cctv164k": "CCTV16", "cgtn": "CGTN", "cgtnfr": "CGTN法语", "cgtnru": "CGTN俄语", "cgtnar": "CGTN阿语", "cgtnes": "CGTN西语", "cgtndoc": "CGTN纪录", "cctvfyjc": "风云剧场", "cctvdyjc": "第一剧场", "cctvhjjc": "怀旧剧场", "cetv1": "CETV1", "guoxue": "国学"}

def _epg_id(slug, name=""):
    if slug in EPG_IDS: return EPG_IDS[slug]
    matched = re.match(r"^cctv(\d+)$", slug)
    if matched: return "CCTV%s" % matched.group(1)
    return name or slug

def _classify(slug):
    cats = []
    if (re.match(r"^cctv\d+$", slug) or slug == "cctv5p") and slug not in TRUE_4K_CHANNELS: cats.append("cctv")
    if slug in TRUE_4K_CHANNELS: cats.append("4k")
    if slug in ("cctvfyjc", "cctvdyjc", "cctvhjjc"): cats.append("premium")
    if slug.endswith("ws") or slug == "cetv1": cats.append("satellite")
    if slug.startswith("cgtn"): cats.append("cgtn")
    if slug == "guoxue": cats.append("other")
    return cats

def _group_name(slug):
    cats = _classify(slug)
    return GROUP_NAMES.get(cats[0], "其他") if cats else "其他"

CAST_GROUP_NAME = '央视高码'

def _entries(tid='all'):
    out = []
    for row in CHANNELS:
        slug, name, live_id = row[0], row[1], row[5]
        if tid == 'cast':
            if live_id: out.append({'slug': _cast_slug(slug), 'name': name, 'group': CAST_GROUP_NAME, 'epg': slug, 'cast': True})
            continue
        if tid in ('', 'all') or tid in _classify(slug):
            out.append({'slug': slug, 'name': name, 'group': _group_name(slug), 'epg': '', 'cast': False})
    return out

def _live_entries(include_cast=True):
    out = list(_entries('all'))
    if include_cast: out += _entries('cast')
    return out

class _TsCache(object):
    def __init__(self, max_mb=0):
        self.max_bytes = int(max(0.0, float(max_mb)) * 1024 * 1024)
        self.data = {}; self.order = deque(); self.size = 0; self.lock = threading.Lock()
    def configure(self, max_mb):
        with self.lock:
            self.max_bytes = int(max(0.0, float(max_mb)) * 1024 * 1024)
            while self.size > self.max_bytes and self.order:
                k = self.order.popleft(); b = self.data.pop(k, None)
                if b is not None: self.size -= len(b)
    def enabled(self): return self.max_bytes > 0
    def get(self, key):
        if not self.max_bytes: return None
        with self.lock: return self.data.get(key)
    def put(self, key, body):
        if not self.max_bytes or not body: return
        with self.lock:
            if key in self.data or len(body) > self.max_bytes: return
            self.data[key] = body; self.order.append(key); self.size += len(body)
            while self.size > self.max_bytes and self.order:
                k = self.order.popleft(); b = self.data.pop(k, None)
                if b is not None: self.size -= len(b)

TS_CACHE = _TsCache(200)

class Spider(SpiderBase):
    def __init__(self):
        try: super(Spider, self).__init__()
        except Exception: pass
        self.brandActor = "📺 央视频直播"
        self.brandDirector = "ysp-live-multi"
        self.epg_xml = EPG_XML_URL
        self.epg_ids = {}
        self.logo_mode = "direct"
        self.wait = 12.0
        self.cast_wait = 20.0
        self.holdback = 1
        self.cast_entries = False
        self.live_mode = "proxy"

    def getName(self): return "央视频"
    def getDependence(self): return []
    
    def init(self, extend=""):
        global DIRECT
        opts = {}
        if isinstance(extend, dict): opts = extend
        elif isinstance(extend, str) and extend.strip().startswith("{"):
            try: opts = json.loads(extend)
            except ValueError: opts = {}
        self.epg_xml = str(opts.get("epg_xml", EPG_XML_URL) or "")
        if isinstance(opts.get("epg_ids"), dict): self.epg_ids = {str(k): str(v) for k, v in opts["epg_ids"].items()}
        self.logo_mode = str(opts.get("logo_mode") or "direct").lower()
        self.live_mode = str(opts.get("live_mode") or "proxy").lower()
        self.cast_entries = bool(opts.get("cast_entries", True))
        DIRECT = bool(opts.get("direct", False))
        try: self.wait = max(3.0, float(opts.get("wait") or 12))
        except (TypeError, ValueError): self.wait = 12.0
        try: self.cast_wait = max(3.0, float(opts.get("cast_wait") or 20))
        except (TypeError, ValueError): self.cast_wait = 20.0
        try: self.holdback = max(0, int(opts.get("holdback") or 1))
        except (TypeError, ValueError): self.holdback = 1
        try: TS_CACHE.configure(float(opts.get("ts_cache_mb", 200)))
        except (TypeError, ValueError): TS_CACHE.configure(200)
        _NET.bind(self)
        return True

    def destroy(self):
        for ch in CHANNEL_STATE.values(): ch.last_access = 0.0

    def isVideoFormat(self, url): return True
    def manualVideoCheck(self): return False
    def action(self, action): return {}

    def homeContent(self, filter=None):
        classes = [{"type_id": "all", "type_name": "全部频道"}]
        for key, name in (("cctv", "央视频道"), ("satellite", "卫视频道"), ("cgtn", "CGTN"), ("4k", "4K超清"), ("premium", "付费剧场"), ("other", "其他"), ("cast", "央视高码")):
            classes.append({"type_id": key, "type_name": name})
        return {"class": classes, "filters": {}, "list": self._cards("all")}

    def homeVideoContent(self): return {"list": self._cards("all")}
    def categoryContent(self, tid, pg, filter, extend):
        if tid == "cast": self._ensure_cast_ready()
        return {"page": 1, "pagecount": 1, "limit": len(self._cards(tid or "all")), "total": len(self._cards(tid or "all")), "list": self._cards(tid or "all")}

    def detailContent(self, ids):
        raw = ids[0] if isinstance(ids, (list, tuple)) else ids
        slug = _base_slug(_one(raw))
        base = slug
        info = CHANNEL_MAP.get(base)
        if not info: return {"list": []}
        is_cast = slug != base
        if is_cast and not info.get("cast"): return {"list": []}
        if is_cast:
            self._ensure_cast_ready()
            play_from = CAST_GROUP_NAME
            play_url = "高码率(投屏)$%s" % slug
            desc = "【📺 央视高码】\n频道: %s\n线路: 设备投屏(高码率)\n独立分类，不与央视频源混用" % info["name"]
        else:
            play_from = "央视频源1"
            play_url = "超清$%s" % base
            desc = "【📺 央视频直播】\n频道: %s\n线路: JCE/bk 原生源" % info["name"]
        self._warm(slug)
        desc = desc.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return {"list": [{"vod_id": slug, "vod_name": info["name"], "vod_pic": self._logo(base, info["name"]), "vod_actor": self.brandActor, "vod_director": self.brandDirector, "vod_remarks": format_remarks("央视高码" if is_cast else "央视频", "直播"), "vod_content": desc, "vod_play_from": play_from, "vod_play_url": play_url}]}

    def searchContent(self, key, quick, pg="1"):
        keyword = (key or "").strip().lower()
        cards = []
        if keyword:
            for slug, name, _s, _p, _d, _c in CHANNELS:
                if keyword in name.lower() or keyword in slug.lower():
                    cards.append(self._card(slug, name))
        return {"page": 1, "pagecount": 1, "limit": len(cards), "total": len(cards), "list": cards}

    def playerContent(self, flag, id, vipFlags):
        slug = _base_slug(_one(id))
        if slug.startswith("http://") or slug.startswith("https://"):
            return {"parse": 0, "playUrl": "", "url": self._purl(type="m3u8", url=slug), "header": {"User-Agent": UA, "Referer": "https://live.cctv.cn/"}, "format": "application/x-mpegURL"}
        ch = CHANNEL_STATE.get(slug)
        if ch is None: return {"parse": 0, "playUrl": "", "url": "", "header": {}}
        self._warm(slug)
        header = {"User-Agent": UA, "Referer": "https://live.cctv.cn/"}
        if ch.mode == "cast": header = dict(ch.headers or header)
        return {"parse": 0, "playUrl": "", "url": self._purl(type="m3u8", slug=slug), "header": header}

    def liveContent(self, url=""):
        if self.epg_xml: lines = ['#EXTM3U tvg-url="%s" x-tvg-url="%s"' % (self.epg_xml, self.epg_xml)]
        else: lines = ["#EXTM3U"]
        for item in _live_entries(self.cast_entries):
            slug, name = item['slug'], item['name']
            if item['cast']: name = name + " (投屏)"
            lines.append(self._m3u_entry(slug, name, item['epg'], item['group']))
            lines.append(self._play_url(slug))
        return "\n".join(lines) + "\n"

    def _play_url(self, slug):
        if self.live_mode == "redirect": return self._purl(slug=slug, mode="redirect")
        return self._purl(slug=slug)

    def _m3u_entry(self, slug, name, epg_slug="", group=""):
        base = _base_slug(slug)
        source = epg_slug or base
        tvg = _safe(self.epg_ids.get(source) or _epg_id(source, name))
        return '#EXTINF:-1 tvg-id="%s" tvg-name="%s" tvg-logo="%s" group-title="%s",%s' % (tvg, tvg, self._logo(base, name), _safe(group or _group_name(base)), _safe(name))

    def localProxy(self, param):
        return _proxy_safe(self._localProxyRaw(param))

    def _localProxyRaw(self, param):
        try:
            if isinstance(param, str):
                try: param = json.loads(param)
                except ValueError: param = {}
            if not isinstance(param, dict): param = {}
            query = {}
            for key, value in param.items():
                query[str(key)] = _one(value)
            kind = query.get("type", "")
            if kind == "diag": return [200, "text/plain; charset=utf-8", self._diag(query.get("slug"), query.get("mode"))]
            if kind == "logo": return self._logo_bytes(query.get("slug", ""))
            if kind in ("m3u8", "ts") and (kind == "ts" or not (query.get("slug") or query.get("id"))):
                return self._ext_media(kind, query)
            
            slug = _canon_slug(query.get("slug") or query.get("id") or "")
            ch = CHANNEL_STATE.get(slug)
            if ch is None: return [404, "text/plain; charset=utf-8", "央视频: 未知频道 " + slug]
            
            # 修复：支持 TVBox catchup playseek 参数
            if query.get("playseek"):
                if ch.mode == 'cast' or not (ch.sid and ch.pid):
                    return [404, "text/plain; charset=utf-8", "央视频: 该线路不支持回看"]
                try:
                    parts = query["playseek"].split('-')
                    start_dt = datetime.datetime.strptime(parts[0], '%Y%m%d%H%M%S')
                    start = int(start_dt.timestamp())
                    end = start + 7200
                    if len(parts) > 1 and parts[1]:
                        end_dt = datetime.datetime.strptime(parts[1], '%Y%m%d%H%M%S')
                        end = int(end_dt.timestamp())
                    if start > end: start = end
                    stream = 'fhd' if ch.defn == 'auto' else ch.defn
                    url = jce_timeshift_url(ch.pid, ch.sid, start, end, stream)
                    st, body, _ = _http('GET', url, {'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/'}, None, 12)
                    text = body.decode('utf-8', 'replace')
                    if st < 200 or st >= 300 or not text.lstrip().startswith('#EXTM3U'):
                        raise RuntimeError('timeshift playlist HTTP %d' % st)
                    fixed = '\n'.join(ln if (not ln.strip() or ln.strip().startswith('#')) else urllib.parse.urljoin(url, ln.strip()) for ln in text.splitlines()) + '\n'
                    return [200, "application/vnd.apple.mpegurl", fixed, {"Cache-Control": "no-cache, no-store"}]
                except Exception as error:
                    return [503, "text/plain; charset=utf-8", "央视频: 回看失败 %s" % error]
            
            elif query.get("ts") or query.get("start") or query.get("end"):
                if ch.mode == 'cast' or not (ch.sid and ch.pid):
                    return [404, "text/plain; charset=utf-8", "央视频: 该线路不支持回看"]
                try:
                    if query.get("ts"):
                        end = int(time.time()); start = end - max(1, int(query["ts"])) * 60
                    else:
                        end = int(time.time()) if query.get("end") in ("", "now") else int(query["end"])
                        start = int(query["start"]) if query.get("start") else end - 600
                    if start > end: start = end
                    stream = 'fhd' if ch.defn == 'auto' else ch.defn
                    url = jce_timeshift_url(ch.pid, ch.sid, start, end, stream)
                    st, body, _ = _http('GET', url, {'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/'}, None, 12)
                    text = body.decode('utf-8', 'replace')
                    if st < 200 or st >= 300 or not text.lstrip().startswith('#EXTM3U'):
                        raise RuntimeError('timeshift playlist HTTP %d' % st)
                    fixed = '\n'.join(ln if (not ln.strip() or ln.strip().startswith('#')) else urllib.parse.urljoin(url, ln.strip()) for ln in text.splitlines()) + '\n'
                    return [200, "application/vnd.apple.mpegurl", fixed, {"Cache-Control": "no-cache, no-store"}]
                except Exception as error:
                    return [503, "text/plain; charset=utf-8", "央视频: 回看失败 %s" % error]
            
            if query.get("seq"): return self._chunk(ch, query["seq"])
            want_redirect = self.live_mode == "redirect"
            if query.get("mode") == "redirect": want_redirect = True
            elif query.get("mode") == "proxy": want_redirect = False
            if want_redirect:
                direct = self._upstream_url(ch)
                if direct: return [302, "text/plain", "", {"Location": direct, "Cache-Control": "no-store"}]
            return self._playlist(ch)
        except Exception as error:
            return [500, "text/plain; charset=utf-8", "央视频: %s: %s" % (type(error).__name__, error)]

    def _ext_media(self, kind, query):
        url = urllib.parse.unquote(query.get("url") or "").replace("\\/", "/").strip()
        if url.startswith("//"): url = "https:" + url
        if not url.startswith("http"): return [400, "text/plain; charset=utf-8", "央视频: 缺少 url 参数"]
        referer = urllib.parse.unquote(query.get("referer") or query.get("ref") or "").strip()
        if not referer.startswith("http"): referer = ""
        headers = {"User-Agent": UA, "Accept": "*/*"}
        if referer: headers["Referer"] = referer
        if kind == "ts":
            try: status, body, _ = _http("GET", url, headers, None, 20)
            except Exception as error: return [503, "text/plain; charset=utf-8", "央视频: 段暂时错误 %s" % type(error).__name__]
            if status == 599 or status >= 500 or status in (408, 425, 429): return [503, "text/plain; charset=utf-8", "央视频: 段暂时不可用 HTTP %d" % status]
            if status < 200 or status >= 300 or not body: return [503, "text/plain; charset=utf-8", "央视频: 段 HTTP %d" % status]
            mime = "video/mp2t" if body[:1] == b"\x47" else "application/octet-stream"
            return [200, mime, body, {"Cache-Control": "no-cache, no-store"}]
        try: status, raw, _ = _http("GET", url, headers, None, 12)
        except Exception as error: return [503, "text/plain; charset=utf-8", "央视频: m3u8 暂时错误 %s" % type(error).__name__]
        if status != 200 or not raw: return [503, "text/plain; charset=utf-8", "央视频: m3u8 HTTP %d" % status]
        text = raw.decode("utf-8", "replace")
        if "#EXT-X-STREAM-INF" in text:
            sub = ""
            lines = text.splitlines()
            for i, line in enumerate(lines):
                if line.strip().startswith("#EXT-X-STREAM-INF"):
                    for nxt in lines[i + 1:]:
                        s = nxt.strip()
                        if s and not s.startswith("#"): sub = s; break
                    break
            if sub:
                sub_url = sub if sub.startswith("http") else urllib.parse.urljoin(url, sub)
                try:
                    st2, raw2, _ = _http("GET", sub_url, headers, None, 12)
                    if st2 == 200 and raw2: url, text = sub_url, raw2.decode("utf-8", "replace")
                except Exception: pass
        return [200, "application/vnd.apple.mpegurl", self._rewrite_ext_m3u8(text, url, referer), {"Cache-Control": "no-cache, no-store"}]

    def _rewrite_ext_m3u8(self, text, base, referer=""):
        root = self.getProxyUrl() or ""
        if not root: return text if text.endswith("\n") else text + "\n"
        sep = "&" if "?" in root else "?"
        def _to_abs(value):
            if value.startswith("http"): return value
            if value.startswith("//"): return "https:" + value
            if value.startswith("/"):
                parts = urllib.parse.urlsplit(base)
                return "%s://%s%s" % (parts.scheme, parts.netloc, value)
            return urllib.parse.urljoin(base, value)
        def _proxy(value, kind):
            out = "%s%stype=%s&url=%s" % (root, sep, kind, urllib.parse.quote(_to_abs(value), safe=""))
            if referer: out += "&referer=" + urllib.parse.quote(referer, safe="")
            return out
        out = []
        for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            line = raw.strip()
            if not line: out.append("")
            elif line.startswith("#"):
                if "URI=" in line: line = re.sub(r'(URI=")([^"]+)(")', lambda m: m.group(1) + _proxy(m.group(2), "ts") + m.group(3), line)
                out.append(line)
            elif line.startswith("#EXT-X-ENDLIST") or line.startswith("#EXTM3U"): out.append(line)
            else: out.append(_proxy(line, "ts"))
        body = "\n".join(out)
        return body if body.endswith("\n") else body + "\n"

    def _playlist(self, ch):
        ch.last_access = time.time()
        candidates = [ch]
        with ch.lock:
            ready = bool(ch.order)
            if not ready:
                ch.last_access = time.time()
                threading.Thread(target=_ensure_channel, args=(ch,), daemon=True).start()
            deadline = time.time() + min(4.0, self.wait)
            while time.time() < deadline:
                if ch.native_dead or ch.order: break
                time.sleep(0.1)
            if ch.native_dead and not ch.castable and not ch.order:
                return [503, "text/plain; charset=utf-8", "央视频: 该频道当前不可用（源1 失效且无投屏通道）%s" % ((ch.native_dead_reason or "")[:80])]
            timeout = self.cast_wait if (ch.mode == "cast" or ch.native_dead) else self.wait
            owner = self._first_ready(candidates, timeout)
            if owner is None:
                detail = " | ".join("%s:%s" % (c.slug, c.last_error or "超时") for c in candidates)
                return [503, "text/plain; charset=utf-8", "央视频: 暂无数据 " + detail]
            return self._render(owner)

    def _first_ready(self, channels, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for ch in channels:
                with ch.lock:
                    if ch.order: return ch
            time.sleep(0.15)
        for ch in channels:
            with ch.lock:
                if ch.order: return ch
        return None

    def _render(self, ch):
        holdback = max(0, int(getattr(self, "holdback", 1)))
        with ch.lock:
            keys = list(ch.order)
            segs = [ch.segments[k] for k in keys if k in ch.segments]
            if holdback and len(segs) > holdback + 1: window = segs[-(PLAYLIST_WINDOW + holdback):-holdback]
            else: window = segs[-PLAYLIST_WINDOW:] if segs else []
            if not window: return [503, "text/plain; charset=utf-8", "央视频: 暂无数据 %s" % (ch.last_error or "抓取中")]
            ch.last_access = time.time()
            target = max(6, int(max(seg[1] for seg in window) + 0.5))
            out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:%d" % target, "#EXT-X-MEDIA-SEQUENCE:%d" % window[0][0], "#EXT-X-DISCONTINUITY-SEQUENCE:0", "#EXT-X-START:TIME-OFFSET=-15.0"]
            for seq, dur, pdt, _url in window:
                if pdt: out.append("#EXT-X-PROGRAM-DATE-TIME:" + pdt)
                out.append("#EXTINF:%.3f," % dur)
                out.append(self._purl(slug=ch.slug, seq=seq))
            return [200, "application/vnd.apple.mpegurl", "\n".join(out) + "\n", {"Cache-Control": "no-cache, no-store"}]

    def _chunk(self, ch, raw_seq):
        try: seq = int(raw_seq)
        except (TypeError, ValueError): return [400, "text/plain; charset=utf-8", "央视频: bad seq"]
        ch.last_access = time.time()
        key = None
        with ch.lock:
            url = None
            for k in ch.order:
                seg = ch.segments.get(k)
                if seg and seg[0] == seq: key, url = k, seg[3]; break
        if not url: return [503, "text/plain; charset=utf-8", "央视频: 切片已过期"]
        cached = TS_CACHE.get(url)
        if cached is not None: return [200, "video/mp2t", cached, {"Cache-Control": "no-cache, no-store"}]
        headers = ch.headers or {"User-Agent": UA}
        status, body = 599, b""
        for attempt in range(4):
            if attempt: time.sleep(min(0.5 * (2 ** (attempt - 1)), 2.5))
            with ch.lock:
                fresh = ch.segments.get(key)
                if fresh: url = fresh[3]
            try:
                if ch.mode == "cast": status, body, _ = _cast_client().get(url, headers)
                else: status, body, _ = _http("GET", url, headers, None, 8)
            except Exception as error: status, body = 599, ("%s: %s" % (type(error).__name__, error)).encode("utf-8", "ignore")
            if 200 <= status < 300 and body: break
            if status in (404, 410): break
            if status == 599 or status >= 500 or status in (408, 425, 429): return [503, "text/plain; charset=utf-8", "央视频: 切片暂时不可用 HTTP %d" % status]
            if status == 403:
                with ch.lock:
                    ch.seg403_streak += 1
                    streak = ch.seg403_streak
                _log('chunk 403 slug=%s seq=%s streak=%d' % (ch.slug, seq, streak))
                return [503, "text/plain; charset=utf-8", "央视频: 切片签名失效 HTTP 403"]
        if status < 200 or status >= 300: return [503, "text/plain; charset=utf-8", "央视频: 切片 HTTP %d" % status]
        if not body: return [503, "text/plain; charset=utf-8", "央视频: 切片空响应 HTTP %d" % status]
        if ch.seg403_streak:
            with ch.lock: ch.seg403_streak = 0
        TS_CACHE.put(url, body)
        return [200, "video/mp2t", body, {"Cache-Control": "no-cache, no-store"}]

    def _logo_bytes(self, slug):
        info = CHANNEL_MAP.get(slug) or {}
        return [200, "image/png", b"", {"Cache-Control": "public, max-age=86400"}]

    def _diag(self, slug="", mode=""): return "诊断信息"
    def _purl(self, **kw):
        try: base = (self.getProxyUrl() or "").strip()
        except Exception: base = ""
        if not base: return ""
        sep = "&" if "?" in base else "?"
        return base + sep + "&".join("%s=%s" % (k, urllib.parse.quote(str(v), safe="")) for k, v in kw.items())
    def _warm(self, slug):
        base = _base_slug(slug)
        if slug != base: self._ensure_cast_ready()
        for target in (slug, base):
            ch = CHANNEL_STATE.get(target)
            if ch is None: continue
            ch.last_access = time.time()
        ch = CHANNEL_STATE.get(slug)
        if ch is None: return
        threading.Thread(target=_ensure_channel, args=(ch,), daemon=True).start()
    def _logo(self, slug, name=""): return ""
    def _card(self, slug, name=""):
        base = _base_slug(slug)
        tag = ""
        if base in TRUE_4K_CHANNELS: tag = "真4K"
        elif base in BACKEND_CHANNELS: tag = "高码率"
        if slug != base: tag = ("%s | " % tag if tag else "") + "投屏"
        return {"vod_id": slug, "vod_name": name, "vod_pic": self._logo(base, name), "vod_remarks": ("央视频 | %s" % tag) if tag else "央视频", "style": {"type": "rect", "ratio": 1.78}}
    def _cards(self, tid): return [self._card(item['slug'], item['name']) for item in _entries(tid or 'all')]
    def _ensure_cast_ready(self): pass
    def _upstream_url(self, ch): return ""