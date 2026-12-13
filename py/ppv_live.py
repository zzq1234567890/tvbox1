# coding=utf-8
#!/usr/bin/env python3
"""
PPV.st 体育直播本地代理版
适用宿主：影音 App / OK影视 / 影视仓（Chaquopy Python 3.8 / 3.10+）及 PC 独立运行

核心特性：
1. 零第三方强依赖：
   - 自动优先使用 PyCryptodome ChaCha20-Poly1305，缺失时无缝回退内置纯 Python RFC 8439 实现
   - 自动优先使用 requests 连接池，缺失时回退标准库 urllib
2. 动态自动追随 PPV embed 源站：
   - 自动从 /api/streams 返回的 iframe 字段提取最新 embed 域名（如 https://taifood-blog.asia），
     同时支持通过 ext 显式覆盖
3. 真流式本机 HTTP 代理 + localProxy 双模式：
   - 默认在 127.0.0.1 启动轻量多线程流式代理（64KB 分块透传，零 7MB 整段缓冲卡顿）
   - 实时剥离 WebP (RIFF/VP8L)、PNG (IEND)、JPEG/GIF 等伪装头并强制输出 video/mp2t
   - 同时完整实现 TVBox 标准 localProxy(param) 接口（ext 设 {"mode": "localProxy"} 可切换，
     或端口绑定失败时自动兜底）
4. 一鱼三吃：
   - 直播区 (lives, type: 3)：liveContent() 输出完整 M3U（含 Basketball/Football 优先排序、
     PPV 原生赛事海报图标、3.5小时回看至次日赛程过滤、多子线路展开）
   - 点播区 (sites, type: 3)：支持按分类浏览赛事卡片、关键词搜索球队/赛事、单场多线路切换
   - 电脑独立运行：python ppv_live.py --serve --port 3458（提供 /ppv.m3u、/?id=...、/healthz）
"""

import base64
import datetime
import hashlib
import hmac
import http.server
import json
import re
import secrets
import socketserver
import ssl
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request

try:
    import requests as _requests
    try:
        import urllib3 as _urllib3
        _urllib3.disable_warnings(_urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        pass
except Exception:
    _requests = None

try:
    from Crypto.Cipher import ChaCha20_Poly1305 as _PyCryptoChaCha
    _HAS_PYCRYPTO_CHACHA = True
except Exception:
    _PyCryptoChaCha = None
    _HAS_PYCRYPTO_CHACHA = False

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        def getDependence(self):
            return []

        def init(self, extend=""):
            pass

        def isVideoFormat(self, url):
            return False

        def manualVideoCheck(self):
            return False

        def localProxy(self, param):
            return None

        def liveContent(self, url):
            return ""

        def getProxyUrl(self, local=True):
            return "http://127.0.0.1:9978/proxy?do=py"


# ===================== 纯 Python RFC 8439 ChaCha20-Poly1305 =====================

def _rotl32(v, c):
    return ((v << c) & 0xFFFFFFFF) | (v >> (32 - c))


def _chacha20_block(key, counter, nonce):
    st = list(
        struct.unpack("<4I", b"expand 32-byte k")
        + struct.unpack("<8I", key)
        + (counter & 0xFFFFFFFF,)
        + struct.unpack("<3I", nonce)
    )
    w = list(st)
    for _ in range(10):
        for a, b, c, d in (
            (0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
            (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14),
        ):
            w[a] = (w[a] + w[b]) & 0xFFFFFFFF
            w[d] = _rotl32(w[d] ^ w[a], 16)
            w[c] = (w[c] + w[d]) & 0xFFFFFFFF
            w[b] = _rotl32(w[b] ^ w[c], 12)
            w[a] = (w[a] + w[b]) & 0xFFFFFFFF
            w[d] = _rotl32(w[d] ^ w[a], 8)
            w[c] = (w[c] + w[d]) & 0xFFFFFFFF
            w[b] = _rotl32(w[b] ^ w[c], 7)
    return struct.pack("<16I", *((w[i] + st[i]) & 0xFFFFFFFF for i in range(16)))


def _poly1305_mac(otk, msg):
    r = int.from_bytes(otk[:16], "little") & 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    s = int.from_bytes(otk[16:32], "little")
    p = (1 << 130) - 5
    acc = 0
    for i in range(0, len(msg), 16):
        blk = msg[i:i + 16]
        acc = ((acc + int.from_bytes(blk + b"\x01", "little")) * r) % p
    return ((acc + s) & ((1 << 128) - 1)).to_bytes(16, "little")


def _chacha20_poly1305_open(key, nonce, ct_and_tag, aad=b""):
    if len(key) != 32 or len(nonce) != 12 or len(ct_and_tag) < 16:
        raise ValueError("bad chacha20-poly1305 input")
    ct, tag = ct_and_tag[:-16], ct_and_tag[-16:]
    if _HAS_PYCRYPTO_CHACHA and _PyCryptoChaCha is not None:
        cipher = _PyCryptoChaCha.new(key=key, nonce=nonce)
        if aad:
            cipher.update(aad)
        return cipher.decrypt_and_verify(ct, tag)
    otk = _chacha20_block(key, 0, nonce)[:32]
    pad1 = b"\x00" * ((-len(aad)) % 16)
    pad2 = b"\x00" * ((-len(ct)) % 16)
    mac_data = aad + pad1 + ct + pad2 + struct.pack("<QQ", len(aad), len(ct))
    calc = _poly1305_mac(otk, mac_data)
    if not hmac.compare_digest(calc, tag):
        raise ValueError("bad tag")
    out = bytearray()
    ctr = 1
    for i in range(0, len(ct), 64):
        ks = _chacha20_block(key, ctr, nonce)
        ctr += 1
        chunk = ct[i:i + 64]
        out.extend(chunk[j] ^ ks[j] for j in range(len(chunk)))
    return bytes(out)


# ===================== Protobuf (wire type 2) & Payload =====================

def _enc_varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n == 0:
            out.append(b)
            return bytes(out)
        out.append(b | 0x80)


def _pb_put(field, value):
    return _enc_varint((field << 3) | 2) + _enc_varint(len(value)) + value


def _pb_read(buf):
    out = {}
    i = 0
    n = len(buf)
    while i < n:
        tag = 0
        shift = 0
        while i < n:
            b = buf[i]
            i += 1
            tag |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
            if shift > 63:
                raise ValueError("bad varint")
        if (tag & 7) != 2:
            raise ValueError("bad wire")
        ln = 0
        shift = 0
        while i < n:
            b = buf[i]
            i += 1
            ln |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
            if shift > 63:
                raise ValueError("bad varint")
        if i + ln > n:
            raise ValueError("short field")
        out[tag >> 3] = buf[i:i + ln]
        i += ln
    return out


def _shift_payload(s):
    s = (s or "").strip()
    out = []
    for ch in s:
        o = ord(ch)
        if 33 <= o <= 126:
            out.append(chr((o - 33 + 71) % 94 + 33))
        else:
            out.append(ch)
    return "".join(out)


def _open_payload(payload, island):
    shifted = _shift_payload(payload)
    # 兼容缺失 padding
    rem = len(shifted) % 4
    if rem:
        shifted += "=" * (4 - rem)
    packed = base64.b64decode(shifted)
    if len(packed) < 28:
        raise ValueError("bad payload")
    nonce = packed[:12]
    box = packed[12:]
    key = (island.encode("utf-8")[:32]).ljust(32, b"\x00")
    plain = _chacha20_poly1305_open(key, nonce, box, b"")
    return plain.decode("utf-8")


# ===================== TS 伪装头剥离（支持 WebP / PNG / JPEG / 任意前缀） =====================

def _ts_payload_offset(data):
    ln = len(data)
    if ln < 188 * 3:
        return 0
    # 1. 本身就是标准裸 MPEG-TS
    if data[0] == 0x47 and data[188] == 0x47 and data[376] == 0x47:
        return 0
    # 2. PNG 伪装：IEND + 4字节CRC
    if ln >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        idx = data.find(b"IEND")
        if idx >= 0:
            cand = idx + 8
            if (
                cand + 188 * 3 <= ln
                and data[cand] == 0x47
                and data[cand + 188] == 0x47
                and data[cand + 376] == 0x47
            ):
                return cand
    # 3. WebP 伪装（RIFF....WEBP，当前 PPV 实测 33 字节前缀）快速扫描
    if ln >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        limit = min(ln - 188 * 3, 4096)
        pos = 12
        while pos <= limit:
            pos = data.find(b"\x47", pos, limit + 1)
            if pos < 0:
                break
            if data[pos + 188] == 0x47 and data[pos + 376] == 0x47:
                if pos + 188 * 4 >= ln or data[pos + 188 * 4] == 0x47:
                    return pos
            pos += 1
    # 4. 通用兜底：扫描首个连续 5 包 188 字节对齐的 0x47
    max_scan = ln - 188 * 5
    pos = 0
    while pos <= max_scan:
        pos = data.find(b"\x47", pos, max_scan + 1)
        if pos < 0:
            break
        if (
            data[pos + 188] == 0x47
            and data[pos + 376] == 0x47
            and data[pos + 564] == 0x47
            and data[pos + 752] == 0x47
        ):
            return pos
        pos += 1
    return 0


# ===================== URL / M3U8 处理工具 =====================

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
_BW_RE = re.compile(r"BANDWIDTH=(\d+)")
_RES_RE = re.compile(r"RESOLUTION=(\d+)x(\d+)")
_URI_RE = re.compile(r'URI="([^"]+)"')


def _b64url_encode(text):
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _b64url_decode(text):
    pad = "=" * ((-len(text)) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii")).decode("utf-8")


def _url_join(base, ref):
    ref = (ref or "").strip()
    if not ref or _SCHEME_RE.match(ref):
        return ref
    return urllib.parse.urljoin(base, ref)


def _maybe_m3u8(u):
    try:
        path = urllib.parse.urlparse(u).path or ""
        if path:
            return ".m3u8" in path.lower()
    except Exception:
        pass
    return ".m3u8" in (u or "").lower()


def _stream_score(line):
    score = 0
    m = _BW_RE.search(line)
    if m:
        score += int(m.group(1))
    m = _RES_RE.search(line)
    if m:
        score += int(m.group(1)) * int(m.group(2)) * 10
    return score


def _m3u8_refs(text, base):
    refs = []
    pending = 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        t = line.strip()
        if not t:
            continue
        if t.startswith("#"):
            if t.startswith("#EXT-X-STREAM-INF"):
                pending = _stream_score(t)
            if 'URI="' in line:
                for m in _URI_RE.finditer(line):
                    uri_val = m.group(1)
                    if _maybe_m3u8(uri_val):
                        ab = _url_join(base, uri_val)
                        rank = 0 if "I-FRAME" in t else 1
                        refs.append((rank, _stream_score(t), ab))
            continue
        if _maybe_m3u8(t):
            ab = _url_join(base, t)
            rank = 3 if pending > 0 else 2
            refs.append((rank, pending, ab))
        pending = 0
    refs.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [r[2] for r in refs]


def _secure_until(u, token_margin=90):
    try:
        parts = urllib.parse.urlparse(u).path.split("/")
        for i, seg in enumerate(parts):
            if seg == "secure" and i + 3 < len(parts):
                exp = int(parts[i + 3])
                return exp - token_margin
    except Exception:
        pass
    return None


def _embed_ref_path(slug):
    return "/".join(urllib.parse.quote(p, safe="") for p in slug.split("/"))


# ===================== 队名简化与工具 =====================

_BJ_TZ = datetime.timezone(datetime.timedelta(hours=8))

_DOUBLE_WORD_CITIES = (
    "Golden State", "New York", "New Orleans",
    "San Antonio", "Los Angeles", "Oklahoma City",
)


def _simplify_name(team_name):
    team_name = (team_name or "").strip()
    words = team_name.split()
    if len(words) <= 1:
        return team_name
    if len(words) >= 2 and (words[-2] + " " + words[-1]).lower() == "trail blazers":
        return "Trail Blazers"
    joined = " ".join(words).lower()
    for city in _DOUBLE_WORD_CITIES:
        if city.lower() in joined:
            return words[-1]
    return words[-1]


def _simplify_team_name(name):
    bracket = ""
    m = re.search(r"\(([^)]+)\)", name)
    if m:
        bracket = f" ({m.group(1)})"
        name = re.sub(r"\s*\([^)]+\)", "", name)
    parts = re.split(r"\s+vs\.?\s+", name, flags=re.IGNORECASE)
    if len(parts) == 2:
        return f"{_simplify_name(parts[0])} vs {_simplify_name(parts[1])}{bracket}"
    return name.strip() + bracket


def _extract_origin(url_str):
    if not url_str:
        return ""
    try:
        p = urllib.parse.urlparse(url_str)
        if p.scheme in ("http", "https") and p.netloc:
            return f"{p.scheme}://{p.netloc}".rstrip("/")
    except Exception:
        pass
    return ""


# ===================== 内置多线程流式本地 HTTP 代理 =====================

class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_handler(spider):
    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self):
            self._handle(head_only=True)

        def do_GET(self):
            self._handle(head_only=False)

        def _send_simple(self, code, mime, body, extra_headers=None, head_only=False):
            raw = body.encode("utf-8") if isinstance(body, str) else (body or b"")
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            if extra_headers:
                for k, v in extra_headers.items():
                    if k.lower() not in ("content-type", "content-length", "access-control-allow-origin"):
                        self.send_header(k, v)
            self.end_headers()
            if not head_only and raw:
                try:
                    self.wfile.write(raw)
                except Exception:
                    pass

        def _handle(self, head_only=False):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path or "/"
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            params = {k: v[0] for k, v in qs.items() if v}

            if path == "/healthz":
                self._send_simple(200, "text/plain; charset=utf-8", "ok", head_only=head_only)
                return

            if path in ("/ppv.m3u", "/live.m3u", "/m3u"):
                host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
                base = f"http://{host}/"
                proxy_override = params.get("proxy")
                m3u = spider.build_m3u(proxy_base=base, proxy_override=proxy_override)
                self._send_simple(
                    200,
                    "audio/x-mpegurl; charset=utf-8",
                    m3u,
                    {"Cache-Control": "no-store"},
                    head_only=head_only,
                )
                return

            # 流式切片 / KEY 代理（核心：64KB 分块直传，边剥伪装头边输出，低内存秒起播）
            for kind in ("ts", "key"):
                enc = params.get(kind, "").strip()
                if enc:
                    slug = params.get("slug", "")
                    sig = params.get("sig", "")
                    if not spider._verify_sig(enc, slug, kind, sig):
                        self._send_simple(403, "text/plain; charset=utf-8", "bad sig", head_only=head_only)
                        return
                    try:
                        target = _b64url_decode(enc)
                    except Exception:
                        self._send_simple(400, "text/plain; charset=utf-8", "bad url", head_only=head_only)
                        return
                    if not target.lower().startswith(("http://", "https://")):
                        self._send_simple(400, "text/plain; charset=utf-8", "bad url", head_only=head_only)
                        return
                    spider._stream_segment_to_handler(self, target, slug, force_ts=(kind == "ts"), head_only=head_only)
                    return

            # M3U8 入口
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
            self_base = f"http://{host}/"
            status, mime, body, headers = spider._handle_m3u8_request(params, self_base)
            self._send_simple(status, mime, body, headers, head_only=head_only)

    return _Handler


# ===================== TVBox / 影音 / OK影视 统一 Spider =====================

class Spider(BaseSpider):
    PPV_STREAMS_API = "https://api.ppv.st/api/streams"
    FALLBACK_EMBED_ORIGIN = "https://taifood-blog.asia"
    BROWSER_UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
    )
    STREAMS_TTL = 180
    SOURCE_TTL = 300
    TOKEN_MARGIN = 90
    FETCH_TIMEOUT = 18
    TS_TIMEOUT = 30
    LOOKBACK_SECONDS = 3 * 3600 + 30 * 60

    def __init__(self):
        if getattr(self, "_ppv_ready", False):
            return
        super().__init__()
        self._ppv_ready = True
        self._lock = threading.Lock()
        self._proxy_secret = secrets.token_bytes(32)
        self._ssl_ctx = ssl.create_default_context()
        self._ssl_ctx.check_hostname = False
        self._ssl_ctx.verify_mode = ssl.CERT_NONE
        self._session = None
        if _requests is not None:
            self._session = _requests.Session()
            try:
                adapter = _requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=64)
                self._session.mount("http://", adapter)
                self._session.mount("https://", adapter)
            except Exception:
                pass

        # 配置默认值（可通过 ext JSON 覆盖）
        self._cfg = {
            "proxy": True,               # 默认切片走本地流式代理（必须剥 WebP/PNG 伪装头供 ExoPlayer/Media3 播放）
            "mode": "http",              # "http" = 内置 127.0.0.1 流式代理（推荐）；"localProxy" = 走宿主 /proxy?do=py
            "port": 0,                   # http 模式监听端口，0 表示自动分配空闲端口（避免热更新端口冲突）
            "embed_origin": "",          # 留空则自动从 /api/streams 的 iframe 提取最新源站
            "expand_substreams": True,
            "substream_allow_locales": [],
            "source_tag_in_name": True,
            "priority_categories": ["Basketball", "Football"],
            "excluded_categories": ["24/7 Streams"],
            "lookback_seconds": self.LOOKBACK_SECONDS,
            "base64_ts": False,          # 仅在 localProxy 模式下、极老旧壳子不支持 bytes 返回时设为 true
        }

        # 内存缓存
        self._streams_cache = None       # (data, expire_ts)
        self._room_index = {}            # id/uri_name -> (slug, origin)
        self._slug_origins = {}          # slug -> embed_origin
        self._detected_origin = self.FALLBACK_EMBED_ORIGIN
        self._source_cache = {}          # slug -> (source_url, final_url, expire_ts)

        # 本地流式 HTTP 服务
        self._httpd = None
        self._http_thread = None
        self._http_port = 0

    def getName(self):
        return "PPV体育直播"

    def getDependence(self):
        return []

    def action(self, action):
        return ""

    def isVideoFormat(self, url):
        lower = (url or "").lower().split("?", 1)[0]
        return any(lower.endswith(ext) for ext in (".m3u8", ".ts", ".mp4"))

    def manualVideoCheck(self):
        return False

    def init(self, extend=""):
        self.extend = extend or ""
        cfg_patch = {}
        if isinstance(extend, dict):
            cfg_patch = extend
        elif isinstance(extend, str) and extend.strip():
            s = extend.strip()
            if s.startswith("{"):
                try:
                    parsed = json.loads(s)
                    if isinstance(parsed, dict):
                        cfg_patch = parsed
                except Exception:
                    pass
            elif "=" in s:
                for pair in s.split("&"):
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                        cfg_patch[k.strip()] = v.strip()

        for k, v in cfg_patch.items():
            if k in ("proxy", "expand_substreams", "source_tag_in_name", "base64_ts"):
                if isinstance(v, bool):
                    self._cfg[k] = v
                else:
                    self._cfg[k] = str(v).strip().lower() not in ("0", "false", "no", "off", "")
            elif k in ("port", "lookback_seconds"):
                try:
                    self._cfg[k] = int(v)
                except Exception:
                    pass
            elif k in ("mode", "embed_origin"):
                self._cfg[k] = str(v).strip().rstrip("/")
            elif k in ("priority_categories", "excluded_categories", "substream_allow_locales"):
                if isinstance(v, list):
                    self._cfg[k] = [str(x).strip() for x in v if str(x).strip()]
                elif isinstance(v, str):
                    self._cfg[k] = [x.strip() for x in v.split(",") if x.strip()]

        if self._cfg["embed_origin"]:
            self._detected_origin = self._cfg["embed_origin"]

        # 若启用内置流式代理，尽早启动（几毫秒，不阻塞）
        if self._cfg["mode"] != "localProxy":
            self._ensure_http_server()

    def destroy(self):
        srv = self._httpd
        self._httpd = None
        self._http_port = 0
        if srv is not None:
            def _stop():
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
            threading.Thread(target=_stop, daemon=True).start()

    # ===================== 内置本地 HTTP 服务管理 =====================

    def _ensure_http_server(self):
        if self._httpd is not None and self._http_port > 0:
            return self._http_port
        with self._lock:
            if self._httpd is not None and self._http_port > 0:
                return self._http_port
            handler_cls = _make_handler(self)
            want_port = int(self._cfg.get("port") or 0)
            srv = None
            for p in ([want_port, 0] if want_port > 0 else [0]):
                try:
                    srv = _ThreadingHTTPServer(("127.0.0.1", p), handler_cls)
                    break
                except Exception:
                    srv = None
            if srv is None:
                return 0
            self._httpd = srv
            self._http_port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
            t.start()
            self._http_thread = t
            return self._http_port

    def _get_proxy_base_url(self):
        if self._cfg.get("mode") != "localProxy":
            port = self._ensure_http_server()
            if port > 0:
                return f"http://127.0.0.1:{port}/"
        # 回退到宿主 TVBox / OK影视 /proxy?do=py
        raw = ""
        try:
            raw = self.getProxyUrl(True) or ""
        except Exception:
            raw = "http://127.0.0.1:9978/proxy?do=py"
        if not raw:
            raw = "http://127.0.0.1:9978/proxy?do=py"
        if "do=" not in raw:
            sep = "&" if "?" in raw else "?"
            raw = raw + sep + "do=py"
        sk = getattr(self, "siteKey", "") or ""
        if sk and "siteKey=" not in raw:
            raw = raw + "&siteKey=" + urllib.parse.quote(str(sk), safe="")
        return raw

    @staticmethod
    def _join_query(base, query_dict):
        qs = urllib.parse.urlencode(query_dict)
        sep = "&" if "?" in base else "?"
        return base + sep + qs

    # ===================== 签名 =====================

    def _sign(self, enc, slug, kind):
        msg = f"{enc}|{slug}|{kind}".encode("utf-8")
        return hmac.new(self._proxy_secret, msg, hashlib.sha256).hexdigest()[:24]

    def _verify_sig(self, enc, slug, kind, got):
        if not got:
            return False
        return hmac.compare_digest(self._sign(enc, slug, kind), got)

    # ===================== 上游 HTTP =====================

    def _http_call(self, method, url, body=None, headers=None, timeout=None):
        timeout = timeout or self.FETCH_TIMEOUT
        req_headers = {"User-Agent": self.BROWSER_UA}
        if headers:
            req_headers.update(headers)

        if self._session is not None:
            resp = self._session.request(
                method,
                url,
                data=body,
                headers=req_headers,
                timeout=timeout,
                verify=False,
            )
            if resp.status_code < 200 or resp.status_code >= 300:
                raise RuntimeError(f"http {resp.status_code}")
            return resp.content, resp.headers

        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout, context=self._ssl_ctx) as r:
            raw = r.read()
            if r.status < 200 or r.status >= 300:
                raise RuntimeError(f"http {r.status}")
            return raw, r.headers

    def _embed_origin_for(self, slug):
        if self._cfg.get("embed_origin"):
            return self._cfg["embed_origin"]
        if slug in self._slug_origins:
            return self._slug_origins[slug]
        return self._detected_origin or self.FALLBACK_EMBED_ORIGIN

    def _embed_headers(self, slug, origin=None):
        orig = (origin or self._embed_origin_for(slug)).rstrip("/")
        return {
            "Origin": orig,
            "Referer": f"{orig}/embed/{_embed_ref_path(slug)}",
            "Accept": "*/*",
        }

    # ===================== 节目列表缓存 =====================

    def _fetch_streams_data(self, force=False):
        now = time.time()
        if not force and self._streams_cache is not None:
            cached_data, exp = self._streams_cache
            if now < exp:
                return cached_data

        raw, _ = self._http_call("GET", self.PPV_STREAMS_API, timeout=15)
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
            raise RuntimeError("bad streams json")

        room_idx = {}
        slug_orig = {}
        latest_orig = ""
        for cat in data["streams"]:
            for st in (cat.get("streams") or []):
                if not isinstance(st, dict):
                    continue
                self._index_one_stream(st, room_idx, slug_orig)
                o = _extract_origin(st.get("iframe"))
                if o and not latest_orig:
                    latest_orig = o
                for sub in (st.get("substreams") or []):
                    if isinstance(sub, dict):
                        self._index_one_stream(sub, room_idx, slug_orig)
                        o2 = _extract_origin(sub.get("iframe"))
                        if o2 and not latest_orig:
                            latest_orig = o2

        with self._lock:
            self._streams_cache = (data, now + self.STREAMS_TTL)
            self._room_index = room_idx
            self._slug_origins.update(slug_orig)
            if latest_orig and not self._cfg.get("embed_origin"):
                self._detected_origin = latest_orig
        return data

    @staticmethod
    def _index_one_stream(item, room_idx, slug_orig):
        slug = str(item.get("uri_name") or "").strip().strip("/")
        if not slug:
            return
        orig = _extract_origin(item.get("iframe"))
        if orig:
            slug_orig[slug] = orig
        num = str(item.get("id") or "").strip()
        if num:
            room_idx[num] = (slug, orig)
            room_idx[f"ppv-{num}"] = (slug, orig)
        room_idx[slug] = (slug, orig)

    def _resolve_slug(self, raw_id):
        raw_id = (raw_id or "").strip()
        if not raw_id:
            raise ValueError("empty id")
        if "/" in raw_id:
            slug = raw_id.strip("/")
            # 若尚未拿到动态 origin，先快速刷新一次列表获取最新 embed_origin
            if not self._cfg.get("embed_origin") and slug not in self._slug_origins and self._streams_cache is None:
                try:
                    self._fetch_streams_data()
                except Exception:
                    pass
            return slug
        stripped = raw_id[4:] if raw_id.startswith("ppv-") else raw_id
        hit = self._room_index.get(raw_id) or self._room_index.get(stripped)
        if hit:
            return hit[0]
        self._fetch_streams_data(force=True)
        hit = self._room_index.get(raw_id) or self._room_index.get(stripped)
        if hit:
            return hit[0]
        # 找不到时直接当成 slug 尝试（如 nfl-network / rally-tv）
        return raw_id

    # ===================== PPV 流解析 =====================

    def _fresh_url(self, slug):
        orig = self._embed_origin_for(slug)
        body = _pb_put(1, slug.encode("utf-8"))
        hdrs = self._embed_headers(slug, orig)
        hdrs["Content-Type"] = "application/octet-stream"
        try:
            raw, rh = self._http_call("POST", f"{orig}/fetch", body=body, headers=hdrs)
        except Exception:
            # 若原域名失效，强制刷新一次 /api/streams 重探最新 iframe origin
            if not self._cfg.get("embed_origin"):
                self._fetch_streams_data(force=True)
                new_orig = self._embed_origin_for(slug)
                if new_orig != orig:
                    hdrs = self._embed_headers(slug, new_orig)
                    hdrs["Content-Type"] = "application/octet-stream"
                    raw, rh = self._http_call("POST", f"{new_orig}/fetch", body=body, headers=hdrs)
                else:
                    raise
            else:
                raise

        island = rh.get("Island") or rh.get("island") or ""
        if not island:
            raise RuntimeError("no island header")
        fields = _pb_read(raw)
        pl = fields.get(1)
        if not pl:
            raise RuntimeError("no payload field")
        return _open_payload(pl.decode("utf-8"), island)

    def _hls_get(self, u, slug):
        raw, _ = self._http_call("GET", u, headers=self._embed_headers(slug))
        text = raw.decode("utf-8", errors="replace")
        if not text.lstrip(" \t\r\n").startswith("#EXTM3U"):
            raise RuntimeError("not m3u8")
        return text

    def _final_m3u8(self, start_url, slug):
        seen = set()
        u = start_url
        for _ in range(8):
            if u in seen:
                raise RuntimeError("m3u8 loop")
            seen.add(u)
            text = self._hls_get(u, slug)
            refs = _m3u8_refs(text, u)
            if not refs:
                return text, u
            u = refs[0]
        raise RuntimeError("m3u8 too deep")

    def _live_m3u8(self, slug):
        now = time.time()
        cached = self._source_cache.get(slug)
        if cached and now < cached[2]:
            _, final_u, _ = cached
            try:
                t = self._hls_get(final_u, slug)
                if not _m3u8_refs(t, final_u):
                    return t, final_u, "HIT"
            except Exception:
                pass

        src_u = self._fresh_url(slug)
        text, final_u = self._final_m3u8(src_u, slug)

        until = now + self.SOURCE_TTL
        for cand in (src_u, final_u):
            end = _secure_until(cand, self.TOKEN_MARGIN)
            if end is not None and end < until:
                until = end
        if until < now + 20:
            until = now + 20
        self._source_cache[slug] = (src_u, final_u, until)
        return text, final_u, "MISS"

    def _rewrite_m3u8(self, text, base, self_base, slug, use_proxy):
        def _wrap(kind, raw_ref):
            ab = _url_join(base, raw_ref)
            if not use_proxy:
                return ab
            enc = _b64url_encode(ab)
            sig = self._sign(enc, slug, kind)
            return self._join_query(self_base, {kind: enc, "slug": slug, "sig": sig})

        out = []
        for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            t = line.strip()
            if not t:
                out.append(line)
            elif t.startswith("#"):
                if 'URI="' in line:
                    out.append(_URI_RE.sub(lambda m: f'URI="{_wrap("key", m.group(1))}"', line))
                else:
                    out.append(line)
            else:
                if _maybe_m3u8(t):
                    out.append(_url_join(base, t))
                else:
                    out.append(_wrap("ts", t))
        return "\n".join(out).rstrip("\n") + "\n"

    def _handle_m3u8_request(self, params, self_base):
        raw_id = (params.get("id") or "").strip() or "nfl-network"
        proxy_flag = params.get("proxy")
        if proxy_flag is None or proxy_flag == "":
            use_proxy = bool(self._cfg.get("proxy", True))
        else:
            use_proxy = str(proxy_flag).strip() not in ("0", "false", "False")

        try:
            slug = self._resolve_slug(raw_id)
            text, final_u, cache_hit = self._live_m3u8(slug)
            m3u8_body = self._rewrite_m3u8(text, final_u, self_base, slug, use_proxy)
            return (
                200,
                "application/vnd.apple.mpegurl; charset=utf-8",
                m3u8_body,
                {
                    "Cache-Control": "no-store",
                    "Access-Control-Allow-Origin": "*",
                    "X-PPV-Cache": cache_hit,
                },
            )
        except Exception as e:
            return (502, "text/plain; charset=utf-8", f"PPV resolve failed: {e}", {})

    # ===================== 切片流式代理（HTTPServer 用） & 缓冲代理（localProxy 兜底用） =====================

    def _stream_segment_to_handler(self, handler, target, slug, force_ts=True, head_only=False):
        hdrs = self._embed_headers(slug)
        hdrs["User-Agent"] = self.BROWSER_UA

        resp = None
        ur = None
        try:
            if self._session is not None:
                resp = self._session.get(target, headers=hdrs, timeout=self.TS_TIMEOUT, verify=False, stream=True)
                status = resp.status_code
                resp_hdrs = resp.headers
                if status < 200 or status >= 300:
                    handler._send_simple(502, "text/plain; charset=utf-8", f"upstream {status}", head_only=head_only)
                    return
                stream_iter = resp.iter_content(chunk_size=65536)
            else:
                req = urllib.request.Request(target, headers=hdrs, method="GET")
                ur = urllib.request.urlopen(req, timeout=self.TS_TIMEOUT, context=self._ssl_ctx)
                status = ur.status
                resp_hdrs = ur.headers
                if status < 200 or status >= 300:
                    handler._send_simple(502, "text/plain; charset=utf-8", f"upstream {status}", head_only=head_only)
                    return

                def _uiter():
                    while True:
                        blk = ur.read(65536)
                        if not blk:
                            break
                        yield blk

                stream_iter = _uiter()

            if not force_ts:
                ct = resp_hdrs.get("Content-Type") or "application/octet-stream"
                cl = resp_hdrs.get("Content-Length")
                handler.send_response(200)
                handler.send_header("Content-Type", ct)
                handler.send_header("Access-Control-Allow-Origin", "*")
                handler.send_header("Cache-Control", "no-cache")
                if cl and str(cl).isdigit():
                    handler.send_header("Content-Length", str(cl))
                handler.end_headers()
                if not head_only:
                    for chunk in stream_iter:
                        if chunk:
                            handler.wfile.write(chunk)
                return

            # TS：只缓冲开头 <= 16KB 嗅探并剥除 WebP/PNG 等伪装头，剩余部分全流式透传
            sniff_buf = bytearray()
            for chunk in stream_iter:
                if not chunk:
                    continue
                sniff_buf.extend(chunk)
                if len(sniff_buf) >= 16384:
                    break

            offset = _ts_payload_offset(bytes(sniff_buf)) if sniff_buf else 0
            first_out = bytes(sniff_buf[offset:]) if offset < len(sniff_buf) else b""

            cl_raw = resp_hdrs.get("Content-Length")
            adj_cl = None
            if cl_raw and str(cl_raw).isdigit():
                val = int(cl_raw) - offset
                if val >= 0:
                    adj_cl = val

            handler.send_response(200)
            handler.send_header("Content-Type", "video/mp2t")
            handler.send_header("Access-Control-Allow-Origin", "*")
            handler.send_header("Cache-Control", "no-cache")
            if adj_cl is not None:
                handler.send_header("Content-Length", str(adj_cl))
            handler.end_headers()

            if not head_only:
                if first_out:
                    handler.wfile.write(first_out)
                for chunk in stream_iter:
                    if chunk:
                        handler.wfile.write(chunk)
        except Exception:
            try:
                handler._send_simple(502, "text/plain; charset=utf-8", "segment proxy failed", head_only=head_only)
            except Exception:
                pass
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            if ur is not None:
                try:
                    ur.close()
                except Exception:
                    pass

    def _fetch_segment_bytes(self, target, slug, force_ts=True):
        raw, rh = self._http_call("GET", target, headers=self._embed_headers(slug), timeout=self.TS_TIMEOUT)
        if not force_ts:
            ct = rh.get("Content-Type") or "application/octet-stream"
            return 200, ct, raw
        offset = _ts_payload_offset(raw[:16384]) if raw else 0
        cleaned = raw[offset:] if offset > 0 else raw
        return 200, "video/mp2t", cleaned

    # ===================== 赛程整理（同时服务直播 M3U 与点播 VOD） =====================

    def _collect_filtered_categories(self):
        data = self._fetch_streams_data()
        now_ts = int(time.time())
        lookback = int(self._cfg.get("lookback_seconds") or self.LOOKBACK_SECONDS)
        range_start = now_ts - lookback

        now_bj = datetime.datetime.now(_BJ_TZ)
        tomorrow_end_bj = datetime.datetime(
            now_bj.year, now_bj.month, now_bj.day, 23, 59, 59, tzinfo=_BJ_TZ
        ) + datetime.timedelta(days=1)
        range_end = int(tomorrow_end_bj.timestamp()) + 1

        excluded = set(self._cfg.get("excluded_categories") or [])
        priority_list = list(self._cfg.get("priority_categories") or [])

        priority_map = {}
        others = []
        for cat in data.get("streams") or []:
            cname = str(cat.get("category") or "").strip()
            if not cname or cname in excluded:
                continue
            if cname in priority_list:
                priority_map[cname] = cat
            else:
                others.append(cat)

        sorted_cats = [priority_map[c] for c in priority_list if c in priority_map] + others
        result = []
        for cat in sorted_cats:
            cname = str(cat.get("category") or "").strip()
            valid = []
            for st in cat.get("streams") or []:
                if not isinstance(st, dict) or not st.get("uri_name"):
                    continue
                starts_at = int(st.get("starts_at") or 0)
                is_channel = bool(st.get("always_live")) or starts_at <= 0
                if not is_channel and (starts_at < range_start or starts_at >= range_end):
                    continue
                valid.append(st)
            valid.sort(key=lambda x: int(x.get("starts_at") or 0))
            if valid:
                result.append((cname, valid))
        return result

    def _expand_sources(self, stream):
        main_poster = str(stream.get("poster") or "")
        sources = [
            {
                "id": str(stream.get("id") or ""),
                "uri_name": str(stream.get("uri_name") or "").strip().strip("/"),
                "source_tag": str(stream.get("source_tag") or "").strip(),
                "poster": main_poster,
                "is_sub": False,
            }
        ]
        if self._cfg.get("expand_substreams", True):
            allow_locales = set(self._cfg.get("substream_allow_locales") or [])
            for sub in stream.get("substreams") or []:
                if not isinstance(sub, dict) or not sub.get("uri_name"):
                    continue
                if allow_locales and str(sub.get("locale") or "") not in allow_locales:
                    continue
                sources.append(
                    {
                        "id": str(sub.get("id") or stream.get("id") or ""),
                        "uri_name": str(sub.get("uri_name") or "").strip().strip("/"),
                        "source_tag": str(sub.get("source_tag") or "").strip(),
                        "poster": str(sub.get("poster") or main_poster),
                        "is_sub": True,
                    }
                )
        return sources

    def _format_channel_title(self, stream, category_name):
        name = str(stream.get("name") or "").strip()
        starts_at = int(stream.get("starts_at") or 0)
        is_channel = bool(stream.get("always_live")) or starts_at <= 0
        if is_channel:
            time_str = "LIVE"
        else:
            dt = datetime.datetime.fromtimestamp(starts_at, _BJ_TZ)
            time_str = dt.strftime("%m/%d %H:%M")
        display = _simplify_team_name(name) if category_name == "Basketball" else name
        return time_str, display

    def build_m3u(self, proxy_base=None, proxy_override=None):
        base = proxy_base or self._get_proxy_base_url()
        if proxy_override in ("0", "1"):
            proxy_val = proxy_override
        else:
            proxy_val = "1" if self._cfg.get("proxy", True) else "0"

        cats = self._collect_filtered_categories()
        lines = ["#EXTM3U"]
        tag_in_name = bool(self._cfg.get("source_tag_in_name", True))

        for cname, valid_streams in cats:
            for st in valid_streams:
                time_str, display = self._format_channel_title(st, cname)
                sources = self._expand_sources(st)
                has_multi = len(sources) > 1
                prefix = "🔴 LIVE" if time_str == "LIVE" else time_str

                for src in sources:
                    logo = src["poster"]
                    full_name = f"{prefix} {display}"
                    if has_multi and tag_in_name and src["source_tag"]:
                        full_name += f"-[{src['source_tag']}]"
                    full_name = full_name.replace(",", " ")
                    play_url = self._join_query(base, {"id": src["uri_name"], "proxy": proxy_val})
                    lines.append(
                        f'#EXTINF:-1 tvg-id="{src["id"]}" tvg-name="{src["id"]}" '
                        f'tvg-logo="{logo}" group-title="{cname}",{full_name}'
                    )
                    lines.append(play_url)
        return "\n".join(lines) + "\n"

    # ===================== TVBox / 影音 / OK影视 直播与代理标准接口 =====================

    def liveContent(self, url):
        try:
            return self.build_m3u()
        except Exception as e:
            return f"#EXTM3U\n# PPV error: {e}\n"

    def localProxy(self, param):
        params = param if isinstance(param, dict) else {}
        # 1. 切片 / KEY 代理
        for kind in ("ts", "key"):
            enc = (params.get(kind) or "").strip()
            if enc:
                slug = params.get("slug", "")
                sig = params.get("sig", "")
                if not self._verify_sig(enc, slug, kind, sig):
                    return [403, "text/plain; charset=utf-8", "bad sig"]
                try:
                    target = _b64url_decode(enc)
                    code, mime, body_bytes = self._fetch_segment_bytes(target, slug, force_ts=(kind == "ts"))
                    hdrs = {"Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"}
                    if self._cfg.get("base64_ts"):
                        return [code, mime, base64.b64encode(body_bytes).decode("ascii"), hdrs, 1]
                    return [code, mime, body_bytes, hdrs]
                except Exception as e:
                    return [502, "text/plain; charset=utf-8", str(e)]

        # 2. 直播 M3U 列表入口
        if params.get("m3u") == "1":
            m3u = self.build_m3u(proxy_override=params.get("proxy"))
            return [200, "audio/x-mpegurl; charset=utf-8", m3u, {"Cache-Control": "no-store"}]

        # 3. 单频道 M3U8 入口
        self_base = self._get_proxy_base_url()
        status, mime, body, headers = self._handle_m3u8_request(params, self_base)
        return [status, mime, body, headers]

    # ===================== TVBox 点播区兼容接口（sites 也可直接挂载浏览/搜索） =====================

    def _to_vod_card(self, st, cname):
        time_str, display = self._format_channel_title(st, cname)
        logo = str(st.get("poster") or "")
        sub_cnt = len(self._expand_sources(st))
        remarks = f"{time_str} · {sub_cnt}线" if sub_cnt > 1 else time_str
        return {
            "vod_id": f"{cname}@@{st['uri_name']}",
            "vod_name": display,
            "vod_pic": logo,
            "vod_remarks": remarks,
        }

    def homeContent(self, filter):
        cats = self._collect_filtered_categories()
        classes = [{"type_name": cname, "type_id": cname} for cname, _ in cats]
        home_list = []
        for cname, items in cats:
            for st in items:
                home_list.append(self._to_vod_card(st, cname))
                if len(home_list) >= 30:
                    break
            if len(home_list) >= 30:
                break
        return {"class": classes, "list": home_list}

    def homeVideoContent(self):
        return {"list": self.homeContent(False).get("list", [])}

    def categoryContent(self, tid, pg, filter, extend):
        page = max(1, int(str(pg or "1")))
        cats = self._collect_filtered_categories()
        items = []
        for cname, sts in cats:
            if not tid or cname == tid:
                items.extend(self._to_vod_card(st, cname) for st in sts)
        limit = 30
        start = (page - 1) * limit
        page_items = items[start:start + limit]
        pagecount = max(1, (len(items) + limit - 1) // limit)
        return {
            "list": page_items,
            "page": page,
            "pagecount": pagecount,
            "limit": limit,
            "total": len(items),
        }

    def detailContent(self, ids):
        if not ids or not ids[0]:
            return {"list": []}
        raw_id = str(ids[0]).strip()
        want_cat, want_uri = ("", raw_id)
        if "@@" in raw_id:
            want_cat, want_uri = raw_id.split("@@", 1)

        cats = self._collect_filtered_categories()
        target_st, target_cat = None, want_cat
        for cname, sts in cats:
            for st in sts:
                if str(st.get("uri_name") or "").strip().strip("/") == want_uri.strip("/"):
                    target_st, target_cat = st, cname
                    break
            if target_st is not None:
                break

        if target_st is None:
            return {"list": []}

        time_str, display = self._format_channel_title(target_st, target_cat)
        logo = str(target_st.get("poster") or "")
        sources = self._expand_sources(target_st)
        eps = []
        for idx, src in enumerate(sources):
            label = src["source_tag"] or ("主线路" if idx == 0 else f"线路{idx + 1}")
            label = label.replace("$", "").replace("#", "")
            eps.append(f"{label}${src['uri_name']}")

        detail = {
            "vod_id": raw_id,
            "vod_name": display,
            "vod_pic": logo,
            "type_name": target_cat,
            "vod_remarks": time_str,
            "vod_content": f"分类：{target_cat} | 赛程时间（北京）：{time_str} | 可选线路：{len(eps)} 条",
            "vod_play_from": "PPV本地代理",
            "vod_play_url": "#".join(eps),
        }
        return {"list": [detail]}

    def searchContent(self, key, quick, pg="1"):
        kw = (key or "").strip().lower()
        videos = []
        if kw:
            for cname, sts in self._collect_filtered_categories():
                for st in sts:
                    hay = f"{cname} {st.get('name', '')} {st.get('uri_name', '')} {st.get('tag', '')}".lower()
                    if kw in hay:
                        videos.append(self._to_vod_card(st, cname))
        return {
            "list": videos,
            "page": 1,
            "pagecount": 1,
            "limit": max(30, len(videos)),
            "total": len(videos),
        }

    def playerContent(self, flag, id, vipFlags):
        slug = str(id or "").strip()
        if not slug:
            return {"parse": 0, "playUrl": "", "url": ""}
        base = self._get_proxy_base_url()
        proxy_val = "1" if self._cfg.get("proxy", True) else "0"
        play_url = self._join_query(base, {"id": slug, "proxy": proxy_val})
        return {
            "parse": 0,
            "playUrl": "",
            "url": play_url,
            "header": {"User-Agent": self.BROWSER_UA},
        }


# ===================== CLI 自测 & 独立本地代理模式 =====================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="PPV.st 本地代理（影音/OK影视 Spider + 独立代理）")
    parser.add_argument("--serve", action="store_true", help="启动独立本地 HTTP 服务")
    parser.add_argument("--port", type=int, default=3458, help="独立服务监听端口（默认 3458）")
    parser.add_argument("--proxy", type=int, choices=(0, 1), default=1, help="切片是否走本地代理剥伪装头（默认 1）")
    args = parser.parse_args()

    sp = Spider()
    if args.serve:
        sp.init({"port": args.port, "proxy": bool(args.proxy), "mode": "http"})
        actual_port = sp._ensure_http_server()
        print(f"PPV 本地流式代理已启动: http://127.0.0.1:{actual_port}/")
        print(f"  直播 M3U 列表: http://127.0.0.1:{actual_port}/ppv.m3u")
        print(f"  单频道测试:   http://127.0.0.1:{actual_port}/?id=nfl-network&proxy={args.proxy}")
        print(f"  健康检查:     http://127.0.0.1:{actual_port}/healthz")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            sp.destroy()
        sys.exit(0)

    # 端到端自测（同时测内置流式 HTTP 模式 + TVBox localProxy 模式）
    sp.init({"proxy": True, "mode": "http"})
    print(f"Crypto backend: {'pycryptodome' if _HAS_PYCRYPTO_CHACHA else 'pure-python'}, port={sp._http_port}")
    m3u = sp.liveContent("")
    ch_urls = [ln.strip() for ln in m3u.splitlines() if ln.strip().startswith("http://127.0.0.1:")]
    print(f"liveContent: detected_origin={sp._detected_origin}, channels={len(ch_urls)}")
    for ln in m3u.splitlines()[:9]:
        print(" ", ln[:140])

    # 用首个常驻/有效频道跑通 本地代理 M3U8 -> 本地代理 TS 剥头 -> 0x47 MPEG-TS 校验
    test_url = next((u for u in ch_urls if "nfl-network" in u), ch_urls[0] if ch_urls else "")
    print(f"\n[HTTP Streaming Proxy] GET {test_url}")
    with urllib.request.urlopen(test_url, timeout=20) as r:
        sub_m3u8 = r.read().decode("utf-8", errors="replace")
        print(f"  M3U8 HTTP {r.status}, CT={r.headers.get('Content-Type')}, X-PPV-Cache={r.headers.get('X-PPV-Cache')}")
        seg_url = next((ln.strip() for ln in sub_m3u8.splitlines() if ln.strip() and not ln.startswith("#")), "")
        print(f"  first proxied TS url={seg_url[:120]}")
    if seg_url:
        t0 = time.time()
        with urllib.request.urlopen(seg_url, timeout=25) as sr:
            head = sr.read(564)
            dt = (time.time() - t0) * 1000
            sync_ok = len(head) >= 564 and head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47
            print(
                f"  TS HTTP {sr.status}, CT={sr.headers.get('Content-Type')}, "
                f"CL={sr.headers.get('Content-Length')}, first_byte_ms={dt:.0f}, "
                f"sync_3pkt={sync_ok}, head8={head[:8].hex()}"
            )

    # 点播模式自测
    home = sp.homeContent(False)
    print(f"\n[VOD Mode] classes={len(home['class'])}, home_list={len(home['list'])}")
    if home["list"]:
        det = sp.detailContent([home["list"][0]["vod_id"]])
        v = det["list"][0]
        print(f"  detail({v['vod_name']}): from={v['vod_play_from']}, eps={len(v['vod_play_url'].split('#'))}")
    sp.destroy()
