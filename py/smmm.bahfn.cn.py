#!/usr/bin/python
# -*- coding: utf-8 -*-
import base64
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import quote, unquote, urljoin

import requests
from base.spider import Spider


class Spider(Spider):
    # (type_id, name, kind) kind: show=分页列表 zhuti=主题合集
    CATS = [
        ("9", "推荐v6", "zhuti"),
        ("149", "最新", "show"),
        ("109", "颜值女神", "show"),
        ("110", "抖淫风", "show"),
        ("112", "学生", "show"),
        ("111", "明星", "show"),
        ("113", "潮喷", "show"),
        ("114", "自慰", "show"),
        ("115", "巨乳", "show"),
        ("116", "丝袜", "show"),
        ("117", "日本AV", "show"),
        ("118", "欧美", "show"),
        ("119", "颜射", "show"),
        ("108", "成人综艺", "zhuti"),
    ]
    API_HOSTS = [
        "https://smmm.bahfn.cn/jbapi",
        "https://pjygzwwgem3.com/jbapi",
        "https://ugtvhjjysc1.com/jbapi",
        "https://wjpqzwvooo2.com/jbapi",
    ]
    IMG_XOR_KEY = b"2019ysapp7527"

    def getName(self):
        return "SM涩漫"

    def init(self, extend=""):
        self.api_hosts = list(self.API_HOSTS)
        self.token = ""
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
            "Referer": "https://pjygzwwgem3.com/h5/",
        }
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self._zhuti_cache = {}
        self._img_cache = self._shared_img
        self._movie_cache = self._shared_movie
        self._hls_cache = self._shared_hls
        cfg = {}
        if extend:
            try:
                cfg = json.loads(extend) if isinstance(extend, str) else dict(extend)
            except Exception:
                cfg = {}
        if cfg.get("api"):
            self.api_hosts = [str(cfg["api"]).rstrip("/")] + self.api_hosts
        if cfg.get("token"):
            self.token = str(cfg["token"])
        proxy = cfg.get("proxy")
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})

    # ---------- API ----------
    @staticmethod
    def _decode(data):
        if not isinstance(data, str):
            return data
        try:
            inner = base64.b64decode(data).decode("utf-8")
            return json.loads(base64.b64decode(inner[::-1]).decode("utf-8"))
        except Exception:
            return data

    def _api(self, path, payload=None):
        last = None
        for host in self.api_hosts:
            try:
                if payload is None:
                    r = self.session.get(host + path, timeout=20)
                else:
                    headers = dict(self.headers)
                    headers["Content-Type"] = "application/json"
                    headers["token"] = self.token or "false"
                    r = self.session.post(host + path, data=json.dumps(payload),
                                          headers=headers, timeout=20)
                r.raise_for_status()
                j = r.json()
                if j.get("code") == 200:
                    if host != self.api_hosts[0]:
                        self.api_hosts.remove(host)
                        self.api_hosts.insert(0, host)
                    return self._decode(j.get("data"))
                last = j
            except Exception as e:
                last = e
        raise RuntimeError("api failed {}: {}".format(path, last))

    # ---------- cover / local proxy ----------
    # 真机教训：长 base64 url 参数在 ANT TV 封面加载不可靠，改 av01 已验证的
    # id 短参数形式；播放清单/key/分片同样走 localProxy 同会话拉取，
    # 避免播放器另开连接被 CDN 按 UA/IP/出口拦截或拖慢。
    # 类级共享缓存：ANT 可能每请求新建实例，实例缓存不共享
    _shared_img = {}
    _shared_movie = {}
    _shared_hls = {}
    _shared_datauri = {}

    def _pic(self, url, vid=""):
        if vid and url:
            self._shared_img[str(vid)] = url
        if not url and not vid:
            return ""
        try:
            proxy = self.getProxyUrl()
        except Exception:
            proxy = ""
        if not proxy:
            return url
        # v3：URL 形态逐字对齐 av01（该用户 ANT 封面正常）：
        # proxy + "&<参数>=<值>&type=img"，type 在最后、值全编码无斜杠裸露。
        # 封面路径带在参数里，localProxy 一次取图；只带 id 时新实例要先调
        # 详情接口再取图，真机 12 张并行必超时占位。
        m = re.match(r"https?://cdnr2\.bahfn\.cn/([\w./-]+)$", url or "")
        if m:
            return proxy + "&p=" + quote(m.group(1), safe="") + "&type=img"
        if vid:
            return proxy + "&id=" + str(vid) + "&type=img"
        encoded = quote(base64.b64encode(url.encode("utf-8")).decode("utf-8"), safe="")
        return proxy + "&url=" + encoded + "&type=img"

    @staticmethod
    def _img_mime(b):
        if b[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            return "image/webp"
        if b[:3] == b"GIF":
            return "image/gif"
        return ""

    def _ensure(self):
        if not hasattr(self, "session"):
            self.init("")

    def _movie(self, vid, force=False):
        self._ensure()
        vid = str(vid)
        if not force and vid in self._movie_cache:
            return self._movie_cache[vid]
        data = self._api("/movie/data/v2/1/{}/hjm.ojbk".format(vid)) or {}
        movie = data.get("movie") or {}
        if movie.get("imgurl"):
            self._img_cache[vid] = movie["imgurl"]
        if movie.get("movieurl"):
            self._movie_cache[vid] = movie
        return movie

    def _fetch(self, url, timeout=25):
        self._ensure()
        last = None
        for _ in range(2):
            try:
                r = self.session.get(url, headers=self.headers, timeout=timeout)
                if r.status_code == 200 and r.content:
                    return r
                last = r
            except Exception as e:
                last = e
        return last if hasattr(last, "status_code") else None

    def _cover(self, param):
        url = ""
        path = unquote(str(param.get("p") or ""))
        if path and re.fullmatch(r"[\w./-]+", path) and ".." not in path:
            url = "https://cdnr2.bahfn.cn/" + path.lstrip("/")
        vid = str(param.get("id") or "")
        if vid and not url:
            url = self._img_cache.get(vid) or ""
            if not url:
                url = str(self._movie(vid).get("imgurl") or "")
        if not url:
            raw = unquote(str(param.get("url") or ""))
            if raw.startswith("http"):
                url = raw
            elif raw:
                try:
                    url = base64.b64decode(raw).decode("utf-8")
                except Exception:
                    url = ""
        if not url.startswith("http"):
            return [404, "text/plain", "", {}]
        r = self._fetch(url, timeout=20)
        if r is None or r.status_code != 200:
            return [502, "text/plain", "", {}]
        data = r.content
        mime = self._img_mime(data)
        if not mime:
            # v4 真因：封面只有文件头前 100 字节被 XOR 混淆，其余是明文。
            # 前三轮整文件 XOR 把图片解坏（魔数对、内容烂），ANT 只能占位；
            # 只解前 100 字节实测 72/72 可正常解码（jpg/png/gif/webp）。
            key = self.IMG_XOR_KEY
            n = min(100, len(data))
            dec = bytes(data[i] ^ key[i % len(key)] for i in range(n)) + data[n:]
            mime = self._img_mime(dec)
            if mime:
                data = dec
        if not mime:
            return [502, "text/plain", "", {}]
        # 原图普遍 0.2-6MB（1920x1080 起），有 PIL 时统一压成 360 宽小 JPEG，
        # 真机慢网加载快；无 PIL 则返回修正后的原图，仍是有效图片。
        try:
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(data))
            im.seek(0)
            im = im.convert("RGB")
            im.thumbnail((360, 540))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=75)
            data, mime = buf.getvalue(), "image/jpeg"
        except Exception:
            pass
        return [200, mime, data, {"Cache-Control": "max-age=86400"}]

    def _hls(self, vid, force=False):
        self._ensure()
        vid = str(vid)
        if not force and vid in self._hls_cache:
            return self._hls_cache[vid]
        movie = self._movie(vid, force=force)
        url = str(movie.get("movieurl") or "")
        # movieurlSk 是约 15 秒试看，绝不下发；只认全片 movieurl
        if not url or url == str(movie.get("movieurlSk") or "") or "_0001.m3u8" in url:
            return None
        r = self._fetch(url, timeout=20)
        if r is None or "#EXTM3U" not in r.text[:64]:
            return None
        proxy = self.getProxyUrl()
        out = []
        for line in r.text.splitlines():
            s = line.strip()
            if s.startswith("#EXT-X-KEY"):
                m = re.search(r'URI="([^"]+)"', s)
                if m:
                    key_url = urljoin(url, m.group(1))
                    repl = "{}&type=key&id={}".format(proxy, vid)
                    line = s[:m.start(1)] + repl + s[m.end(1):]
                    self._hls_cache.setdefault(vid, {})["key_url"] = key_url
                out.append(line)
            elif s and not s.startswith("#"):
                fname = s.split("?")[0].rstrip("/").split("/")[-1]
                out.append("{}&type=seg&id={}&f={}".format(
                    proxy, vid, quote(fname, safe="")))
            else:
                out.append(line)
        ent = self._hls_cache.get(vid) or {}
        ent.update({"text": "\n".join(out) + "\n", "movieurl": url})
        self._hls_cache[vid] = ent
        return ent

    def localProxy(self, param):
        try:
            if not isinstance(param, dict):
                return [404, "text/plain", "", {}]
            self._ensure()
            ptype = str(param.get("type") or "img")
            vid = str(param.get("id") or "")
            if ptype == "img":
                return self._cover(param)
            if ptype == "hls":
                ent = self._hls(vid) or self._hls(vid, force=True)
                if not ent:
                    return [502, "text/plain", "", {}]
                return [200, "application/vnd.apple.mpegurl", ent["text"], {}]
            if ptype == "key":
                for force in (False, True):
                    ent = self._hls(vid, force=force)
                    if not ent:
                        continue
                    key_url = ent.get("key_url") or urljoin(ent["movieurl"], "/encrypt.key")
                    r = self._fetch(key_url, timeout=20)
                    if r is not None and len(r.content) == 16:
                        return [200, "application/octet-stream", r.content,
                                {"Cache-Control": "max-age=3600"}]
                return [502, "text/plain", "", {}]
            if ptype == "seg":
                fname = unquote(str(param.get("f") or ""))
                if not re.fullmatch(r"[\w.\-]+", fname):
                    return [404, "text/plain", "", {}]
                for force in (False, True):
                    ent = self._hls(vid, force=force)
                    if not ent:
                        continue
                    seg_url = urljoin(ent["movieurl"], fname)
                    r = self._fetch(seg_url, timeout=60)
                    if r is not None and r.status_code == 200 and len(r.content) > 10000:
                        return [200, "video/mp2t", r.content,
                                {"Cache-Control": "max-age=3600"}]
                return [502, "text/plain", "", {}]
            return [404, "text/plain", "", {}]
        except Exception:
            return [502, "text/plain", "", {}]

    def proxyPic(self, params):
        return self.localProxy(params)[:3]

    # ---------- vod ----------

    def _data_uri(self, url):
        """v6：封面 data URI 内嵌，但绝不拖死列表（v5 并发抓 24 张原图，
        手机 4G+VPN 列表骨架屏出不来）。单张超时 3 秒、压 240 宽低质量
        小图（目标 5-8KB）；总预算由 _embed 控制，超时回退代理 URL。"""
        if not url:
            return ""
        if url in self._shared_datauri:
            return self._shared_datauri[url]
        try:
            r = requests.get(url, headers=self.headers, timeout=3)
            if r.status_code != 200 or not r.content or len(r.content) > 8 * 1024 * 1024:
                return ""
            data = r.content
            mime = self._img_mime(data)
            if not mime:
                key = self.IMG_XOR_KEY
                n = min(100, len(data))
                dec = bytes(data[i] ^ key[i % len(key)] for i in range(n)) + data[n:]
                mime = self._img_mime(dec)
                if mime:
                    data = dec
            if not mime:
                return ""
            try:
                import io
                from PIL import Image
                im = Image.open(io.BytesIO(data))
                im.seek(0)
                im = im.convert("RGB")
                im.thumbnail((240, 360))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=55)
                data, mime = buf.getvalue(), "image/jpeg"
            except ImportError:
                if len(data) > 60 * 1024:
                    return ""
            uri = "data:{};base64,{}".format(
                mime, base64.b64encode(data).decode("utf-8"))
            if len(self._shared_datauri) > 300:
                self._shared_datauri.clear()
            self._shared_datauri[url] = uri
            return uri
        except Exception:
            return ""

    def _embed(self, cards, budget=2.0, limit=12):
        """只内嵌首屏约 12 张，总等待上限 budget 秒：预算内抓完的内嵌，
        没抓完的保留代理 URL，列表绝不被封面阻塞。未完成的后台线程继续
        抓并写入类级缓存，翻回来命中。复制卡片避免污染 zhuti 缓存。"""
        cards = [dict(c) for c in cards]
        todo = [c for c in cards[:limit] if c.get("_img")]
        # 缓存命中立即内嵌，不占预算
        pending = []
        for c in todo:
            uri = self._shared_datauri.get(c["_img"])
            if uri:
                c["vod_pic"] = uri
            else:
                pending.append(c)
        if pending:
            ex = ThreadPoolExecutor(max_workers=12)
            futs = {ex.submit(self._data_uri, c["_img"]): c for c in pending}
            done, _ = wait(futs, timeout=budget)
            for fut in done:
                try:
                    uri = fut.result()
                except Exception:
                    uri = ""
                if uri:
                    futs[fut]["vod_pic"] = uri
            try:
                ex.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                ex.shutdown(wait=False)
        for c in cards:
            c.pop("_img", None)
        return cards

    def _vod(self, movie):
        if not movie or not movie.get("id") or not movie.get("title"):
            return None
        if not movie.get("movieurl"):
            return None
        return {
            "vod_id": str(movie["id"]),
            "vod_name": str(movie["title"]).strip(),
            "vod_pic": self._pic(movie.get("imgurl") or "", movie.get("id")),
            "vod_remarks": str(movie.get("duration") or ""),
            "_img": movie.get("imgurl") or "",
        }

    def _cards(self, items):
        out, seen = [], set()
        for it in items or []:
            movie = it.get("movie") if isinstance(it, dict) else None
            v = self._vod(movie or it)
            if v and v["vod_id"] not in seen:
                seen.add(v["vod_id"])
                out.append(v)
        return out

    def _zhuti_movies(self, cat_id):
        if cat_id in self._zhuti_cache:
            return self._zhuti_cache[cat_id]
        data = self._api("/movie/fengleidata/{}/hjm.ojbk".format(cat_id)) or {}
        movies = []
        for group in data.get("movieList") or []:
            movies.extend(group.get("list") or [])
        cards = self._cards(movies)
        self._zhuti_cache[cat_id] = cards
        return cards

    # ---------- interfaces ----------
    def homeContent(self, filter):
        result = {"class": [{"type_id": i, "type_name": n} for i, n, _ in self.CATS]}
        if filter:
            sort_filter = [{
                "key": "sort", "name": "排序",
                "value": [{"n": "最新作品", "v": "0"}, {"n": "最多观看", "v": "1"},
                          {"n": "最多收藏", "v": "2"}],
            }]
            result["filters"] = {i: sort_filter for i, _, k in self.CATS if k == "show"}
        return result

    def homeVideoContent(self):
        return {"list": self._embed(self._zhuti_movies("9")[:24])}

    def categoryContent(self, tid, pg, filter, extend):
        pg = max(1, int(pg or 1))
        kind = next((k for i, _, k in self.CATS if i == str(tid)), "show")
        if kind == "zhuti":
            cards = self._zhuti_movies(str(tid))
            size = 24
            pages = max(1, (len(cards) + size - 1) // size)
            return {"page": pg, "pagecount": pages, "limit": size,
                    "total": len(cards), "list": self._embed(cards[(pg - 1) * size:pg * size])}
        sort = "0"
        if isinstance(extend, dict) and str(extend.get("sort", "")) in ("0", "1", "2"):
            sort = str(extend["sort"])
        data = self._api("/movie/fengleidataShow/{}/{}/24/{}/hjm.ojbk".format(tid, pg, sort)) or {}
        page = data.get("moviePage") or {}
        return {
            "page": int(page.get("current") or pg),
            "pagecount": int(page.get("pages") or 1),
            "limit": int(page.get("size") or 24),
            "total": int(page.get("total") or 0),
            "list": self._embed(self._cards(data.get("movieList"))),
        }

    def detailContent(self, ids):
        vid = str(ids[0]) if ids else ""
        data = self._api("/movie/data/v2/1/{}/hjm.ojbk".format(vid)) or {}
        movie = data.get("movie") or {}
        if not movie.get("movieurl"):
            return {"list": []}
        marks = movie.get("marks") or ""
        try:
            tags = " ".join(json.loads(marks)) if isinstance(marks, str) else ""
        except Exception:
            tags = ""
        user = data.get("movieUser") or {}
        self._ensure()
        self._movie_cache[vid] = movie
        vod = {
            "vod_id": vid,
            "vod_name": str(movie.get("title") or "").strip(),
            "vod_pic": self._pic(movie.get("imgurl") or "", vid),
            "vod_remarks": str(movie.get("duration") or ""),
            "vod_year": str(movie.get("creatTime") or "")[:4],
            "vod_area": "",
            "vod_actor": str(user.get("name") or ""),
            "vod_director": "",
            "vod_content": str(movie.get("miaoshu") or tags),
            "vod_play_from": "全片",
            "vod_play_url": "全片${}".format(vid),
        }
        vod["_img"] = movie.get("imgurl") or ""
        return {"list": self._embed([vod])}

    def searchContent(self, key, quick, pg="1"):
        key = (key or "").strip()
        if not key:
            return {"list": [], "page": 1, "pagecount": 1, "limit": 24, "total": 0}
        # 站点搜索需登录；有 token 时走官方搜索，否则在最新+推荐里本地过滤
        if self.token:
            try:
                data = self._api("/movie/searchv2/{}/24/time".format(max(1, int(pg or 1))),
                                 {"name": key}) or {}
                records = data.get("records") or []
                return {"list": self._embed(self._cards(records)), "page": int(pg or 1),
                        "pagecount": int(data.get("pages") or 1), "limit": 24,
                        "total": int(data.get("total") or len(records))}
            except Exception:
                pass
        pool = []
        try:
            for p in (1, 2, 3):
                data = self._api("/movie/fengleidataShow/149/{}/24/0/hjm.ojbk".format(p)) or {}
                pool.extend(data.get("movieList") or [])
        except Exception:
            pass
        try:
            data = self._api("/movie/fengleidata/9/hjm.ojbk") or {}
            for group in data.get("movieList") or []:
                pool.extend(group.get("list") or [])
        except Exception:
            pass
        hits, seen = [], set()
        for it in pool:
            movie = it.get("movie") if isinstance(it, dict) else it
            if not movie:
                continue
            hay = str(movie.get("title") or "") + str(movie.get("marks") or "")
            if key.lower() in hay.lower():
                v = self._vod(movie)
                if v and v["vod_id"] not in seen:
                    seen.add(v["vod_id"])
                    hits.append(v)
        return {"list": self._embed(hits[:24]), "page": 1, "pagecount": 1, "limit": 24, "total": len(hits)}

    def playerContent(self, flag, id, vipFlags):
        header = json.dumps(self.headers, ensure_ascii=False)
        vid = str(id or "").strip()
        try:
            ent = self._hls(vid) or self._hls(vid, force=True)
            if not ent:
                return {"parse": 1, "url": "", "header": header}
            url = "{}&type=hls&id={}".format(self.getProxyUrl(), vid)
            return {"parse": 0, "url": url, "header": header}
        except Exception:
            return {"parse": 1, "url": "", "header": header}
