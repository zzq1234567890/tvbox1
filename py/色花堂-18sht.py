# -*- coding: utf-8 -*-
# 色花堂 18sht：中转站 https://wbdtnzgdq.cc/ 每次打开抓最新主站域名自动替换
import base64, html as _html, json, re, time, urllib.parse, urllib.request
try:
    from base.spider import Spider as _Base
except Exception:
    _Base = object

TRANSITS = ["https://wbdtnzgdq.cc", "https://18sht.pages.dev", "https://18sht-com.github.io/18sht_com"]
FALLBACK = ["https://21dd.rjuaeavb.cc", "https://18sht.com"]
UA = "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36"
CATS = [
    ("video", "色花堂视频", "/video/"),
    ("new", "最近更新", "/video/new-update/"),
    ("hot", "本月最热", "/video/now-month-hot/"),
    ("duanju", "成人短剧", "/duanju/"),
    ("av", "日本AV", "/av/"),
    ("heiliao", "黑料吃瓜", "/heiliao-chigua/"),
    ("moviesets", "精选合集", "/moviesets/"),
    ("anime", "成人动漫", "/tag/%E5%8A%A8%E6%BC%AB/"),
]
CAT_PATH = {c[0]: c[2] for c in CATS}
ITEM_RE = re.compile(r'href="(/video/(?:av/)?\d+/|/heiliao-chigua/\d+/|/duanju/drama-\d+/|/moviesets/[A-Za-z0-9_-]+/)"')
BLOCK_NAME = ("萝莉", "幼女", "少女", "未成年", "小学生", "初中生")

def _clean(s):
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())

# 封面图 AES-CBC 加密（站点 crypto-worker 同款参数），纯 Python 后备
_EXP=[0]*512;_LOG=[0]*256;_x=1
for _i in range(255):
    _EXP[_i]=_x;_LOG[_x]=_i;_x^=((_x<<1)^(0x1b if _x&0x80 else 0))&0xff;_x&=0xff
for _i in range(255,512):_EXP[_i]=_EXP[_i-255]
def _gmul(a,b):return 0 if a==0 or b==0 else _EXP[_LOG[a]+_LOG[b]]
_SBOX=[0]*256;_ISBOX=[0]*256
for _i in range(256):
    _inv=0 if _i==0 else _EXP[255-_LOG[_i]];_s=_inv
    for _k in range(4):
        _inv=((_inv<<1)|(_inv>>7))&0xff;_s^=_inv
    _SBOX[_i]=(_s^0x63)&0xff;_ISBOX[_SBOX[_i]]=_i
_RCON=[1,2,4,8,16,32,64,128,27,54,108,216,171,77]
def _expand(key):
    nk=len(key)//4;nr=nk+6;w=[list(key[i*4:i*4+4]) for i in range(nk)]
    for i in range(nk,4*(nr+1)):
        t=list(w[i-1])
        if i%nk==0:t=[_SBOX[t[1]]^_RCON[i//nk-1],_SBOX[t[2]],_SBOX[t[3]],_SBOX[t[0]]]
        elif nk>6 and i%nk==4:t=[_SBOX[c] for c in t]
        w.append([w[i-nk][j]^t[j] for j in range(4)])
    return w,nr
_IMG_KEY=b"f5d965df75336270";_IMG_IV=b"97b60394abc2fbe1"
_W,_NR=_expand(_IMG_KEY)
def _dec_img(data):
    data=data[:len(data)//16*16]
    try:
        from Crypto.Cipher import AES
        return AES.new(_IMG_KEY,AES.MODE_CBC,_IMG_IV).decrypt(data)
    except Exception:pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
        c=Cipher(algorithms.AES(_IMG_KEY),modes.CBC(_IMG_IV)).decryptor()
        return c.update(data)+c.finalize()
    except Exception:pass
    out=bytearray();prev=_IMG_IV
    for off in range(0,len(data),16):
        blk=data[off:off+16]
        st=[[blk[c*4+r] for c in range(4)] for r in range(4)]
        for r in range(4):
            for c in range(4):st[r][c]^=_W[_NR*4+c][r]
        for rnd in range(_NR-1,-1,-1):
            for r in range(4):
                st[r]=st[r][-r:]+st[r][:-r] if r else st[r]
                for c in range(4):st[r][c]=_ISBOX[st[r][c]]
            for r in range(4):
                for c in range(4):st[r][c]^=_W[rnd*4+c][r]
            if rnd>0:
                for c in range(4):
                    a=[st[r][c] for r in range(4)]
                    st[0][c]=_gmul(a[0],14)^_gmul(a[1],11)^_gmul(a[2],13)^_gmul(a[3],9)
                    st[1][c]=_gmul(a[0],9)^_gmul(a[1],14)^_gmul(a[2],11)^_gmul(a[3],13)
                    st[2][c]=_gmul(a[0],13)^_gmul(a[1],9)^_gmul(a[2],14)^_gmul(a[3],11)
                    st[3][c]=_gmul(a[0],11)^_gmul(a[1],13)^_gmul(a[2],9)^_gmul(a[3],14)
        dec=bytes(st[r][c] for c in range(4) for r in range(4))
        out+=bytes(a^b for a,b in zip(dec,prev));prev=blk
    return bytes(out)

class Spider(_Base):
    def __init__(self):
        self._host = None; self._host_ts = 0
    def init(self, extend=""):
        return True
    def getName(self):
        return "色花堂"
    def isVideoFormat(self, url):
        return ".m3u8" in str(url) or ".mp4" in str(url)
    def manualVideoCheck(self):
        return False
    def _proxy_base(self):
        try:
            url = self.getProxyUrl() or ""
        except Exception:
            url = ""
        return url if str(url).startswith("http") else ""
    def _pic(self, pic):
        base = self._proxy_base()
        if not pic or not base:
            return pic
        sep = "&" if "?" in base else "?"
        return base + sep + ("" if "do=" in base else "do=py&") + "type=img&u=" + urllib.parse.quote(
            base64.urlsafe_b64encode(pic.encode()).decode(), safe="")
    def localProxy(self, param):
        p = param or {}
        if isinstance(p, str):
            t = p.strip()
            if t.startswith("{"):
                try: p = json.loads(t)
                except Exception: p = {}
            else:
                p = dict(urllib.parse.parse_qsl(t.lstrip("?")))
        if isinstance(p, dict):
            p = {k: (v[0] if isinstance(v, list) and v else "" if isinstance(v, list) else v)
                 for k, v in p.items()}
        if str(p.get("type") or "") != "img":
            return [404, "text/plain", b""]
        u = str(p.get("u") or "")
        try:
            url = base64.urlsafe_b64decode((u + "=" * (-len(u) % 4)).encode()).decode()
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read()
            if body[:3] == b"\xff\xd8\xff" or body[:4] == b"\x89PNG" or body[:4] == b"GIF8" or body[8:12] == b"WEBP":
                return [200, "image/jpeg", body, {"Cache-Control": "max-age=86400"}]
            dec = _dec_img(body)
            if dec and dec[-1] <= 16:
                dec = dec[:-dec[-1]] if dec[-dec[-1]:] == bytes([dec[-1]]) * dec[-1] else dec
            mime = "image/webp" if dec[8:12] == b"WEBP" else "image/jpeg"
            return [200, mime, dec, {"Cache-Control": "max-age=86400"}]
        except Exception as e:
            return [502, "text/plain", ("img proxy failed %s" % e).encode(), {}]

    def _fetch(self, url, referer=None, timeout=20):
        headers = {"User-Agent": UA, "Accept-Encoding": "identity",
                   "Accept-Language": "zh-CN,zh;q=0.9"}
        if referer:
            headers["Referer"] = referer
        try:
            import requests
            r = requests.get(url, headers=headers, timeout=timeout)
            r.raise_for_status()
            return r.text
        except ImportError:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "ignore")

    def _resolve_host(self, force=False):
        # 每次打开（实例新建/缓存过期/失败）先抓中转站，取最新主站域名
        if self._host and not force and time.time() - self._host_ts < 1800:
            return self._host
        for t in TRANSITS:
            try:
                page = self._fetch(t + "/", timeout=15)
            except Exception:
                continue
            hosts = []
            # 「进入主站」链接优先，其次分类链接的域名
            for m in re.finditer(r'href="(https?://[^"/]+)(?:/[^"]*)?"[^>]*>(.*?)</a>', page, re.S):
                host, txt = m.group(1), _clean(m.group(2))
                if any(k in host for k in ("pages.dev", "github", "18sht.com", "t.me", "googletagmanager", "schema.org", "jiyunvpn")):
                    continue
                if "进入主站" in txt:
                    hosts.insert(0, host)
                elif host not in hosts:
                    hosts.append(host)
            for host in hosts:
                try:
                    probe = self._fetch(host + "/video/", referer=t + "/", timeout=15)
                    if "video-item" in probe or "/video/" in probe:
                        self._host, self._host_ts = host, time.time()
                        return host
                except Exception:
                    continue
        for host in FALLBACK:
            try:
                self._fetch(host + "/video/", timeout=15)
                self._host, self._host_ts = host, time.time()
                return host
            except Exception:
                continue
        self._host = FALLBACK[0]; self._host_ts = time.time()
        return self._host

    def _get(self, path):
        host = self._resolve_host()
        try:
            return self._fetch(host + path, referer=host + "/")
        except Exception:
            host = self._resolve_host(force=True)  # 域名可能已换，重新抓中转站再试
            return self._fetch(host + path, referer=host + "/")

    def _parse_list(self, page):
        out, seen = [], set()
        for m in ITEM_RE.finditer(page):
            path = m.group(1)
            if path in seen:
                continue
            seg = page[m.start():m.start() + 1600]
            img = re.search(r'<img[^>]+>', seg)
            name = pic = ""
            if img:
                tag = img.group(0)
                a = re.search(r'alt="([^"]*)"', tag)
                name = _clean(a.group(1)) if a else ""
                d = re.search(r'data-src="([^"]+)"', tag) or re.search(r'src="(https?://[^"]+)"', tag)
                pic = _html.unescape(d.group(1)) if d else ""
            if not name:
                t = re.search(r'line-clamp-2[^>]*>([^<]+)<', seg) or \
                    re.search(r'post-item-title[^>]*>([^<]+)<', seg)
                name = _clean(t.group(1)) if t else ""
            if not pic:
                d = re.search(r'data-src="(https?://[^"]+)"', seg)
                pic = _html.unescape(d.group(1)) if d else ""
            if not name or any(k in name for k in BLOCK_NAME):
                continue
            dur = re.search(r'bg-black[^>]*>([\d:]+)<', seg)
            seen.add(path)
            out.append({"vod_id": path, "vod_name": name, "vod_pic": self._pic(pic),
                        "vod_remarks": dur.group(1) if dur else ""})
        return out

    def homeContent(self, filter=False):
        page = self._get("/video/")
        return {"class": [{"type_id": c[0], "type_name": c[1]} for c in CATS],
                "list": self._parse_list(page)[:30]}
    def homeVideoContent(self):
        return {"list": self._parse_list(self._get("/video/"))[:30]}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        base = CAT_PATH.get(str(tid), "/video/")
        pg = max(1, int(pg or 1))
        path = base if pg == 1 else base + "page/%d/" % pg
        try:
            items = self._parse_list(self._get(path))
            if str(tid) == "moviesets":
                items = [i for i in items if i["vod_id"].startswith("/moviesets/")]
        except Exception:
            items = []
        return {"page": pg, "pagecount": pg + 1 if items else pg,
                "limit": len(items), "total": 9999, "list": items}

    def detailContent(self, ids):
        out = []
        for vid in ids:
            path = str(vid)
            if not path.startswith("/"):
                path = "/" + path
            page = self._get(path)
            title = re.search(r"<title>([^<]+)</title>", page)
            name = _clean(title.group(1)).split(" - ")[0].strip() if title else path
            pic_m = re.search(r'og:image" content="([^"]+)"', page)
            pic = _html.unescape(pic_m.group(1)) if pic_m else ""
            desc_m = re.search(r'og:description" content="([^"]*)"', page)
            desc = _clean(desc_m.group(1)) if desc_m else ""
            eps = []
            if "/duanju/drama-" in path:
                seen = set()
                for m in re.finditer(r'href="(' + re.escape(path) + r'(\d+)/)"', page):
                    if m.group(1) not in seen:
                        seen.add(m.group(1))
                        eps.append((int(m.group(2)), m.group(1)))
                eps.sort()
            if path.startswith("/moviesets/"):
                items = [i for i in self._parse_list(page)
                         if i["vod_id"].startswith("/video/")]
                play = "#".join("%s$%s|hevc" % (
                    i["vod_name"][:24].replace("#", " ").replace("$", " "), i["vod_id"])
                    for i in items)
                out.append({"vod_id": path, "vod_name": name, "vod_pic": self._pic(pic),
                            "vod_content": desc, "vod_play_from": "合集",
                            "vod_play_url": play})
            elif eps:
                play = "#".join("第%d集$%s" % (n, p) for n, p in eps)
                out.append({"vod_id": path, "vod_name": name, "vod_pic": self._pic(pic),
                            "vod_content": desc, "vod_play_from": "色花堂",
                            "vod_play_url": play})
            else:
                out.append({"vod_id": path, "vod_name": name, "vod_pic": self._pic(pic),
                            "vod_content": desc, "vod_play_from": "HEVC高清$$$高清",
                            "vod_play_url": "播放$%s|hevc$$$播放$%s|sd" % (path, path)})
        return {"list": out}

    def playerContent(self, flag, id, vipFlags=None):
        raw = str(id)
        path, _, kind = raw.partition("|")
        page = self._get(path)
        hevc = re.search(r'data-url-hevc="([^"]+)"', page)
        main = re.search(r'data-url="([^"]+)"', page)
        url = ""
        if kind == "hevc" and hevc:
            url = _html.unescape(hevc.group(1))
        elif main:
            url = _html.unescape(main.group(1))
        elif hevc:
            url = _html.unescape(hevc.group(1))
        if not url:
            m = re.search(r'"contentUrl"\s*:\s*"(https?://[^"]+\.m3u8[^"]*)"', page)
            if not m:
                m = re.search(r'(https?://[^"\'\s]+\.m3u8[^"\'\s]*)', page)
            url = _html.unescape(m.group(1)) if m else ""
        if url:
            return {"parse": 0, "playUrl": "", "url": url, "format": "hls",
                    "header": {"User-Agent": UA, "Referer": self._resolve_host() + "/"}}
        return {"parse": 1, "playUrl": "", "url": self._resolve_host() + path,
                "header": {"User-Agent": UA}}

    def searchContent(self, key, quick=False, pg=1):
        path = "/video/search/%s/" % urllib.parse.quote(str(key))
        try:
            items = self._parse_list(self._get(path))
        except Exception:
            items = []
        return {"list": items, "page": 1, "pagecount": 1, "limit": len(items), "total": len(items)}
