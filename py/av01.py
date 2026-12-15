# -*- coding: utf-8 -*-
# AV01.tv (av01.media) 爬虫插件 —— 适配 CatVodSpider 新 API 版 Python 合约
# 数据源：站点公开 JSON 接口 /api/v1/videos/... ；播放地址走 /api/v1/videos/{id}/manifest/master.m3u8
# 分类结构：固定分类 + 4 个大类（女优 / 片商 / 分类 / 专栏），大类下用「筛选」挂子分类
import json
import math
import re
import time
from urllib.parse import urlencode

from base.spider import Spider as BaseSpider

DEFAULT_SITE = "https://www.av01.media"
GEO_URL = "https://files.iw01.xyz/edge/geo.js?json"
COVER_BASE = "https://files.iw01.xyz"
FALLBACK_UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")

# 不从分类里露出的条目（名称命中即过滤，大小写不敏感）
BLOCK_KEYWORDS = ("javhd", "裸聊")


class Spider(BaseSpider):
    def init(self, extend=""):
        self.config = {}
        if extend:
            try:
                parsed = json.loads(extend)
                if isinstance(parsed, dict):
                    self.config = parsed
            except Exception:
                self.config = {"raw": extend}
        self.site_url = str(self.config.get("site_url") or DEFAULT_SITE).rstrip("/")
        self.api_base = self.site_url + "/api/v1"

        try:
            ua = self.net.getUserAgent() or ""
        except Exception:
            ua = ""
        self.ua = ua or FALLBACK_UA
        self.headers = {
            "User-Agent": self.ua,
            "Referer": self.site_url + "/",
            "Origin": self.site_url,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8",
        }
        self.page_size = int(self.config.get("page_size") or 20)
        self._geo_data = {}
        self._geo_exp = 0

        # 固定分类（type_id -> 名称）
        self.categories = [
            ("latest", "最新更新"),
            ("hottest", "热门趋势"),
            ("sub_cn", "中文字幕"),
        ]

        # 4 个大类：type_id -> (显示名, 子分类条数)
        self.groups = [
            ("actress", "女优", int(self.config.get("actress_limit") or 60)),
            ("maker", "片商", int(self.config.get("maker_limit") or 60)),
            ("tag", "分类", int(self.config.get("tag_limit") or 40)),
            ("editorial", "专栏", int(self.config.get("editorial_limit") or 24)),
        ]
        self._group_cache = None
        self._group_exp = 0

    # ---------- 网络小工具（新 API 合约：先查 error，再查 code） ----------
    def _fetch(self, url, options=None):
        """取文本；失败（网络错误/非 2xx）返回空串。"""
        opts = {"headers": self.headers, "timeout": 15000}
        if options:
            opts.update(options)
        try:
            res = self.net.req(url, opts)
        except Exception:
            return ""
        if not isinstance(res, dict) or res.get("error"):
            return ""
        if not 200 <= self._code(res) < 300:
            return ""
        content = res.get("content")
        return content if isinstance(content, str) else ""

    def _code(self, res):
        try:
            return int(res.get("code", 0))
        except Exception:
            return 0

    def _fetch_json(self, url, options=None):
        """取 JSON；失败返回 None。"""
        opts = {"headers": self.headers, "timeout": 15000}
        if options:
            opts.update(options)
        try:
            data = self.net.json(url, opts)
            if isinstance(data, (dict, list)):
                return data
        except Exception:
            pass
        # 兜底：有些宿主 net.json 不回 dict，手动 parse 一次
        text = self._fetch(url, options)
        if not text:
            return None
        try:
            return json.loads(text)
        except Exception:
            return None

    def _payload_of(self, res):
        if not isinstance(res, dict):
            return None
        content = res.get("content")
        if isinstance(content, (dict, list)):
            return content
        if isinstance(content, str) and content:
            try:
                return json.loads(content)
            except Exception:
                return None
        return None

    def _post_json(self, url, payload):
        """POST JSON。宿主的 req 选项键名各家略有差异，依次试常见写法。"""
        body = json.dumps(payload, ensure_ascii=False)
        headers = dict(self.headers)
        headers["Content-Type"] = "application/json"
        variants = (
            {"method": "POST", "data": body},
            {"method": "POST", "body": body},
            {"method": "POST", "json": payload},
            {"method": "POST", "postData": body},
            {"method": "POST", "content": body},
        )
        for extra in variants:
            opts = {"headers": headers, "timeout": 15000}
            opts.update(extra)
            try:
                res = self.net.req(url, opts)
            except Exception:
                continue
            if not isinstance(res, dict) or res.get("error"):
                continue
            if not 200 <= self._code(res) < 300:
                continue
            data = self._payload_of(res)
            if isinstance(data, dict) and not data.get("error"):
                return data
        return None

    def _api(self, path, params=None):
        url = self.api_base + path
        if params:
            url += "?" + urlencode(params)
        data = self._fetch_json(url)
        if not isinstance(data, dict):
            # 站点偶发限速：退一步歇一下再试一次
            time.sleep(1.2)
            data = self._fetch_json(url)
        return data if isinstance(data, dict) else None

    # ---------- geo / 封面 ----------
    def _geo(self):
        now = time.time()
        if self._geo_data and self._geo_exp > now + 30:
            return self._geo_data
        data = self._fetch_json(GEO_URL, {"headers": {"User-Agent": self.ua},
                                          "timeout": 10000})
        if isinstance(data, dict) and data.get("token_v2"):
            self._geo_data = data
            try:
                self._geo_exp = float(data.get("expires") or 0)
            except Exception:
                self._geo_exp = now + 300
            return data
        return self._geo_data or {}

    def _token_query(self):
        g = self._geo()
        token = g.get("token_v2") or ""
        expires = g.get("expires") or ""
        if not token or not expires:
            return ""
        q = f"token_v2={token}&expires={expires}"
        ip = g.get("ip")
        if ip:
            q += f"&ip={ip}"
        return q

    def _cover_url(self, vid):
        """封面地址：files.iw01.xyz/covers/{id}/640.jpg?token_v2=..&expires=..&ip=.."""
        q = self._token_query()
        if not q:
            return ""
        return f"{COVER_BASE}/covers/{vid}/640.jpg?{q}"

    def _signed_img(self, url):
        """给站点图片地址（专栏配图等）拼上动态令牌。"""
        if not url:
            return ""
        q = self._token_query()
        if not q:
            return url
        return url + ("&" if "?" in url else "?") + q

    # ---------- 通用小工具 ----------
    def _abs(self, url):
        if not url:
            return ""
        url = str(url).strip()
        if url.startswith("//"):
            return "https:" + url
        if url.startswith(("http://", "https://")):
            return url
        if url.startswith("/"):
            return self.site_url + url
        return self.site_url + "/" + url

    def _strip(self, text):
        if not text:
            return ""
        text = re.sub(r"<[^>]+>", " ", str(text))
        text = text.replace("&nbsp;", " ").replace("&amp;", "&")
        return re.sub(r"\s+", " ", text).strip()

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4|flv)(\?|$)", url or "", re.I))

    def manualVideoCheck(self):
        return False

    def destroy(self):
        # 只释放自己建立的资源；不要关闭共用的 self.net
        pass

    # ---------- 数据格式化 ----------
    def _tr(self, obj, field="name"):
        """取 name/title 的中文翻译，没有就回原文。"""
        if not isinstance(obj, dict):
            return ""
        tr = obj.get(field + "_translations") or {}
        if isinstance(tr, dict):
            for lang in ("cn", "tw", "hk", "en"):
                val = tr.get(lang)
                if val:
                    return str(val)
        return str(obj.get(field) or "")

    def _title(self, v):
        tr = v.get("title_translations") or {}
        if isinstance(tr, dict):
            for lang in ("cn", "tw", "hk", "en"):
                val = tr.get(lang)
                if val:
                    return self._strip(val)
        return self._strip(v.get("title") or "")

    def _desc(self, v):
        tr = v.get("description_translations") or {}
        if isinstance(tr, dict):
            for lang in ("cn", "tw", "hk", "en"):
                val = tr.get(lang)
                if val:
                    return self._strip(val)
        return self._strip(v.get("description") or "")

    def _fmt_dur(self, sec):
        try:
            sec = int(sec)
        except Exception:
            return ""
        if sec <= 0:
            return ""
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def _fmt_views(self, n):
        try:
            n = int(n)
        except Exception:
            return ""
        if n >= 10000:
            return f"{n / 10000:.1f}万"
        return str(n)

    def _names(self, arr):
        out = []
        if isinstance(arr, list):
            for it in arr:
                name = self._tr(it) if isinstance(it, dict) else str(it or "")
                if name:
                    out.append(name)
        return out

    # ---------- 黑名单 ----------
    def _blocked(self, *names):
        for n in names:
            s = str(n or "").lower()
            if not s:
                continue
            for w in BLOCK_KEYWORDS:
                if w in s:
                    return True
        return False

    # ---------- 子分类清单 ----------
    def _paged_entities(self, path, arr_key, want, per_page, blocked_extra=None):
        """分页拉实体（女优/片商/标签），返回 [(id, 显示名)]，已过滤黑名单。"""
        out, seen, page = [], set(), 1
        while len(out) < want and page <= 80:
            d = self._api(path, {"page": page, "limit": per_page})
            arr = (d or {}).get(arr_key)
            if not isinstance(arr, list) or not arr:
                break
            added = 0
            for it in arr:
                if not isinstance(it, dict):
                    continue
                iid = it.get("id")
                if iid is None:
                    continue
                name = self._tr(it) or str(it.get("name") or "")
                if not name or iid in seen:
                    continue
                cn = ((it.get("name_translations") or {}).get("cn") or "")
                if self._blocked(name, it.get("name"), cn):
                    continue
                seen.add(iid)
                out.append((iid, name))
                added += 1
                if len(out) >= want:
                    break
            pg_info = (d or {}).get("pagination") or {}
            try:
                total_pages = int(pg_info.get("totalPages") or 0)
            except Exception:
                total_pages = 0
            if total_pages and page >= total_pages:
                break
            if added == 0 and page > 1:
                break
            page += 1
        return out

    def _editorial_entities(self, want):
        """专栏子分类：最新专栏文章 [(editorial_id, 标题, 原始条目)]。"""
        d = self._api("/editorials", {"page": 1, "limit": want})
        out = []
        for it in ((d or {}).get("data") or []):
            if not isinstance(it, dict):
                continue
            eid = it.get("editorial_id")
            title = self._strip(it.get("title") or "")
            if not eid or not title:
                continue
            if self._blocked(title, it.get("summary"), it.get("dvd_id")):
                continue
            out.append((eid, title, it))
            if len(out) >= want:
                break
        return out

    def _children(self):
        """4 个大类的子分类数据（带 6 小时内存缓存，避免每次刷新首页都重拉）。"""
        now = time.time()
        if self._group_cache and self._group_exp > now:
            return self._group_cache
        data = {}
        for key, _label, want in self.groups:
            if key == "actress":
                data[key] = self._paged_entities("/actresses/by-score", "actresses", want, 100)
            elif key == "maker":
                data[key] = self._paged_entities("/makers/by-score", "makers", want, 20)
            elif key == "tag":
                data[key] = self._paged_entities("/tags/by-score", "tags", want, 20)
            elif key == "editorial":
                data[key] = self._editorial_entities(want)
        self._group_cache = data
        self._group_exp = now + 21600
        return data

    def _build_filters(self):
        """大类页面顶部的子分类筛选。"""
        ch = self._children() or {}
        filters = {}
        for key, label, _want in self.groups:
            opts = [{"n": "全部", "v": ""}]
            for ent in (ch.get(key) or []):
                if key == "editorial":
                    eid, title = ent[0], ent[1]
                    name = title if len(title) <= 26 else title[:25] + "…"
                    opts.append({"n": name, "v": f"ed:{eid}"})
                else:
                    eid, name = ent[0], ent[1]
                    opts.append({"n": name, "v": f"{key}:{eid}"})
            filters[key] = [{"key": "sub", "name": label, "value": opts}]
        return filters

    # ---------- 列表 ----------
    def _list_url(self, tid, pg):
        """按 type_id 组列表接口地址（保留给外部/调试用）。"""
        if tid == "hottest":
            path, params = "/videos/types/hottest", {"page": pg, "limit": self.page_size}
        elif tid == "sub_cn":
            path, params = "/videos/types/subtitles", {"lang": "cn", "page": pg, "limit": self.page_size}
        elif tid.startswith("tag:"):
            path, params = f"/videos/tag/{tid.split(':', 1)[1]}", {"page": pg, "limit": self.page_size}
        elif tid.startswith("actress:"):
            path, params = f"/videos/actress/{tid.split(':', 1)[1]}", {"page": pg, "limit": self.page_size}
        elif tid.startswith("maker:"):
            path, params = f"/videos/maker/{tid.split(':', 1)[1]}", {"page": pg, "limit": self.page_size}
        else:
            path, params = "/videos/types/latest", {"page": pg, "limit": self.page_size}
        return self.api_base + path + "?" + urlencode(params)

    def _search_url(self, key, pg):
        return self.api_base + "/videos/search?lang=cn"

    def _video_item(self, v):
        vid = str(v.get("id") or "")
        name = self._title(v)
        if not vid or not name:
            return None
        dur = self._fmt_dur(v.get("duration"))
        views = self._fmt_views(v.get("views"))
        remarks = dur or str(v.get("dvd_id") or "")
        if views and dur:
            remarks = f"{dur} · {views}"
        return {
            "vod_id": vid,
            "vod_name": name,
            "vod_pic": self._cover_url(vid),
            "vod_remarks": remarks,
            "style": {"type": "rect", "ratio": 1.5},
        }

    def _parse_videos(self, data):
        out = []
        if not isinstance(data, dict):
            return out
        for v in (data.get("videos") or []):
            if not isinstance(v, dict):
                continue
            item = self._video_item(v)
            if item:
                out.append(item)
        return out

    def _pagecount(self, data, pg, has_items):
        if isinstance(data, dict):
            p = data.get("pagination") or {}
            if isinstance(p, dict):
                total = p.get("totalPages") or p.get("total_pages")
                try:
                    total = int(total)
                    if total > 0:
                        return min(total, 999)
                except Exception:
                    pass
        return pg + 1 if has_items else pg

    # ---------- 专栏 ----------
    def _editorial_item(self, it):
        eid = it.get("editorial_id")
        title = self._strip(it.get("title") or "")
        if not eid or not title:
            return None
        if self._blocked(title, it.get("summary"), it.get("dvd_id")):
            return None
        pic = ""
        li = it.get("list_image")
        if isinstance(li, dict) and li.get("url"):
            pic = self._signed_img(li["url"])
        ci = it.get("cover_image")
        if not pic and isinstance(ci, dict) and ci.get("url"):
            pic = self._signed_img(ci["url"])
        return {
            "vod_id": f"ed:{eid}",
            "vod_name": title,
            "vod_pic": pic,
            "vod_remarks": str(it.get("dvd_id") or ""),
            "style": {"type": "rect", "ratio": 1.5},
        }

    def _editorial_list(self, pg):
        d = self._api("/editorials", {"page": pg, "limit": self.page_size})
        items = []
        for it in ((d or {}).get("data") or []):
            if not isinstance(it, dict):
                continue
            item = self._editorial_item(it)
            if item:
                items.append(item)
        total = 0
        try:
            total = int((d or {}).get("total") or 0)
        except Exception:
            total = 0
        if total > 0:
            pc = max(1, int(math.ceil(total / float(self.page_size))))
        else:
            pc = self._pagecount(d, pg, bool(items))
        return {"list": items, "page": pg, "pagecount": pc, "limit": self.page_size}

    def _editorial_detail(self, eid):
        d = self._fetch_json(f"{self.api_base}/editorials/{eid}")
        if not isinstance(d, dict) or not d.get("editorial_id"):
            d = self._fetch_json(f"{self.api_base}/editorials/{eid}?lang=cn")
        if not isinstance(d, dict) or not d.get("editorial_id"):
            return None

        title = self._strip(d.get("title") or "")
        summary = self._strip(d.get("summary") or "")
        cover = ""
        ci = d.get("cover_image")
        if isinstance(ci, dict) and ci.get("url"):
            cover = self._signed_img(ci["url"])

        pv = d.get("primary_videos") or []
        parts, first = [], None
        for v in pv:
            if not isinstance(v, dict) or not v.get("id"):
                continue
            vid = str(v.get("id"))
            label = str(v.get("dvd_id") or "正片")
            url = f"{self.api_base}/videos/{vid}/manifest/master.m3u8"
            parts.append(f"{label}${url}")
            if first is None:
                first = v
        play_url = "#".join(parts)

        actresses = self._names(d.get("actresses"))
        maker = self._tr({"name": d.get("maker") or "",
                          "name_translations": d.get("maker_translations") or {}})

        desc = summary
        if maker:
            desc = (desc + "\n\n" if desc else "") + f"厂商：{maker}"
        if d.get("dvd_id"):
            desc = (desc + "\n" if desc else "") + f"番号：{d.get('dvd_id')}"
        if not play_url:
            desc = (desc + "\n" if desc else "") + "该专栏暂无片源。"

        remarks = ""
        if isinstance(first, dict):
            remarks = self._fmt_dur(first.get("duration")) or ""

        return {
            "vod_id": f"ed:{d.get('editorial_id')}",
            "vod_name": title or str(d.get("dvd_id") or d.get("editorial_id")),
            "vod_pic": cover,
            "vod_remarks": remarks or str(d.get("dvd_id") or ""),
            "vod_year": str(d.get("release_date") or "")[:4],
            "vod_area": "日本",
            "vod_lang": "日语",
            "vod_actor": ",".join(actresses),
            "vod_sub": str(d.get("dvd_id") or ""),
            "vod_content": desc,
            "vod_play_from": "AV01",
            "vod_play_url": play_url,
        }

    def _editorial_videos(self, eid):
        """专栏文章对应的片源列表（primary_videos）。"""
        d = self._fetch_json(f"{self.api_base}/editorials/{eid}")
        if not isinstance(d, dict) or not d.get("editorial_id"):
            d = self._fetch_json(f"{self.api_base}/editorials/{eid}?lang=cn")
        out = []
        if isinstance(d, dict):
            for v in (d.get("primary_videos") or []):
                if isinstance(v, dict):
                    item = self._video_item(v)
                    if item:
                        out.append(item)
        return out

    # ---------- 分类清单 ----------
    def homeContent(self, filter):
        cats = [{"type_name": name, "type_id": tid} for tid, name in self.categories]
        try:
            filters = self._build_filters()
        except Exception:
            filters = {}
        # 四个大类：type_id 作为大类入口，子分类在 filters 里
        for key, label, _want in self.groups:
            cats.append({"type_name": label, "type_id": key,
                         "type_flag": label})
        return {"class": cats, "filters": filters}

    def homeVideoContent(self):
        data = self._api("/videos/types/latest", {"page": 1, "limit": self.page_size})
        return {"list": self._parse_videos(data)}

    def _extend_sub(self, extend):
        """取出筛选里选中的子分类值（如 actress:123 / ed:29878）。"""
        if isinstance(extend, str):
            try:
                extend = json.loads(extend)
            except Exception:
                extend = {}
        if not isinstance(extend, dict):
            return ""
        val = extend.get("sub") or extend.get("subtype") or ""
        return str(val or "").strip()

    def categoryContent(self, tid, pg, filter, extend):
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        if pg < 1:
            pg = 1
        tid = str(tid or "latest").strip()
        sub = self._extend_sub(extend)

        # 大类入口：按筛选值切到具体子分类
        if tid in ("actress", "maker", "tag", "editorial"):
            if sub:
                tid = sub
            elif tid == "editorial":
                return self._editorial_list(pg)
            else:
                tid = "latest"

        # 专栏文章子分类 -> 该文章关联片源
        if tid.startswith("ed:"):
            eid = tid.split(":", 1)[1]
            videos = self._editorial_videos(eid)
            return {"list": videos, "page": 1,
                    "pagecount": 1, "limit": len(videos) or 1}

        if tid == "hottest":
            data = self._api("/videos/types/hottest", {"page": pg, "limit": self.page_size})
        elif tid == "sub_cn":
            data = self._api("/videos/types/subtitles",
                             {"lang": "cn", "page": pg, "limit": self.page_size})
        elif tid.startswith("tag:"):
            data = self._api(f"/videos/tag/{tid.split(':', 1)[1]}",
                             {"page": pg, "limit": self.page_size})
        elif tid.startswith("actress:"):
            data = self._api(f"/videos/actress/{tid.split(':', 1)[1]}",
                             {"page": pg, "limit": self.page_size})
        elif tid.startswith("maker:"):
            data = self._api(f"/videos/maker/{tid.split(':', 1)[1]}",
                             {"page": pg, "limit": self.page_size})
        elif tid == "editorial":
            return self._editorial_list(pg)
        else:
            data = self._api("/videos/types/latest", {"page": pg, "limit": self.page_size})

        videos = self._parse_videos(data)
        return {
            "list": videos,
            "page": pg,
            "pagecount": self._pagecount(data, pg, bool(videos)),
            "limit": self.page_size,
        }

    def _detail_item(self, video_id):
        vid = str(video_id or "").strip()
        if vid.startswith("av01:"):
            vid = vid.split(":", 1)[1]
        if not vid:
            return None
        url = self.api_base + "/videos/" + vid + "?lang=cn"
        d = self._fetch_json(url)
        if not isinstance(d, dict) or d.get("error") or not d.get("id"):
            d = self._api("/videos/" + vid)

        if not isinstance(d, dict) or not d.get("id"):
            return {
                "vod_id": vid,
                "vod_name": "视频详情解析失败",
                "vod_pic": "",
                "vod_remarks": "",
                "vod_content": "",
                "vod_play_from": "AV01",
                "vod_play_url": "",
            }

        name = self._title(d)
        dur = self._fmt_dur(d.get("duration"))
        views = self._fmt_views(d.get("views"))
        remarks = dur
        if views:
            remarks = (dur + " · " if dur else "") + f"{views}次观看"

        tag_names = self._names(d.get("tags"))
        actresses = self._names(d.get("actresses"))
        director = self._tr({"name": d.get("director") or "",
                             "name_translations": d.get("director_translations") or {}})
        maker = self._tr({"name": d.get("maker") or "",
                          "name_translations": d.get("maker_translations") or {}})

        year = ""
        pub = str(d.get("published_time") or "")
        m = re.match(r"(\d{4})", pub)
        if m:
            year = m.group(1)

        desc = self._desc(d)
        if maker:
            desc = (desc + "\n\n" if desc else "") + f"厂商：{maker}"
        if d.get("dvd_id"):
            desc = (desc + "\n" if desc else "") + f"番号：{d.get('dvd_id')}"

        manifest = f"{self.api_base}/videos/{d.get('id')}/manifest/master.m3u8"
        play_url = f"正片${manifest}"

        return {
            "vod_id": vid,
            "vod_name": name or str(d.get("dvd_id") or vid),
            "vod_pic": self._cover_url(str(d.get("id"))),
            "vod_remarks": remarks,
            "type_name": " / ".join(tag_names[:3]),
            "vod_year": year,
            "vod_area": "日本",
            "vod_lang": "日语",
            "vod_actor": ",".join(actresses),
            "vod_director": director,
            "vod_sub": str(d.get("dvd_id") or ""),
            "vod_content": desc,
            "vod_play_from": "AV01",
            "vod_play_url": play_url,
        }

    def detailContent(self, ids):
        # 新合约：ids 是完整集合，逐条处理、保序、不去重；空集合不发请求
        if not ids:
            return {"list": []}
        items = []
        for video_id in ids:
            key = str(video_id or "").strip()
            item = None
            if key.startswith("ed:"):
                try:
                    item = self._editorial_detail(key.split(":", 1)[1])
                except Exception:
                    item = None
            if item is None:
                item = self._detail_item(video_id)
            if item:
                items.append(item)
        return {"list": items}

    def searchContent(self, key, quick, pg="1"):
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        if pg < 1:
            pg = 1
        payload = {
            "query": str(key or ""),
            "pagination": {"page": pg, "limit": self.page_size},
        }
        data = self._post_json(self._search_url(key, pg), payload)
        if not isinstance(data, dict):
            data = {}
        videos = self._parse_videos(data)
        return {
            "list": videos,
            "page": pg,
            "pagecount": self._pagecount(data, pg, bool(videos)),
            "limit": self.page_size,
        }

    # ---------- 播放令牌 ----------
    def _cdn_token(self, vid):
        """取播放 access_token（绑定请求 IP、约 1 小时有效）；失败返回空串。"""
        g = self._geo()
        if not g or not g.get("token_v2"):
            return ""
        params = {
            "token_v2": g.get("token_v2") or "",
            "expires": g.get("expires") or "",
            "ip": g.get("ip") or "",
        }
        if str(g.get("comp") or "").lower() in ("true", "1"):
            params["comp"] = "true"
        url = f"{self.api_base}/videos/{vid}/cdn-access?" + urlencode(params)
        data = self._fetch_json(url)
        if not isinstance(data, dict):
            return ""
        return str(data.get("access_token") or "")

    def _pick_variant(self, text):
        """从 master 清单里挑码率最高的子清单。"""
        lines = (text or "").replace("\\/", "/").splitlines()
        best_url, best_bw = "", -1
        for i, line in enumerate(lines):
            if line.strip().startswith("#EXT-X-STREAM-INF"):
                m = re.search(r"BANDWIDTH=(\d+)", line)
                bw = int(m.group(1)) if m else 0
                nxt = ""
                for cand in lines[i + 1:]:
                    cand = cand.strip()
                    if not cand:
                        continue
                    if cand.startswith("#"):
                        break
                    nxt = cand
                    break
                if nxt and bw > best_bw:
                    best_url, best_bw = nxt, bw
        return best_url

    def _signed_playlist(self, vid):
        """取带 access_token 的子清单地址：拿到的分片全是签名直链，能真播。"""
        tok = self._cdn_token(vid)
        if not tok:
            return ""
        master_url = f"{self.api_base}/videos/{vid}/manifest/master.m3u8"
        text = self._fetch(master_url, {"headers": self.headers})
        variant = self._pick_variant(text) if text and "#EXTM3U" in text else ""
        if not variant:
            return ""
        variant = variant.strip().lstrip("/")
        if variant.startswith(("http://", "https://")):
            base = variant
        else:
            base = f"{self.api_base}/videos/{vid}/manifest/{variant}"
        sep = "&" if "?" in base else "?"
        return f"{base}{sep}access_token={tok}&segment_path=hls"

    def playerContent(self, flag, id, vipFlags):
        play_url = str(id or "").strip()
        if "$" in play_url:
            play_url = play_url.split("$", 1)[1].strip()
        header = {"User-Agent": self.ua, "Referer": self.site_url + "/"}

        if not play_url:
            return {"parse": 0, "url": "", "header": header}

        # 纯数字 video id → 拼 master 清单；否则按普通地址补全
        vid = ""
        if play_url.isdigit():
            vid = play_url
        else:
            play_url = self._abs(play_url)
            m = re.search(r"/api/v1/videos/([0-9A-Za-z_-]+)/manifest", play_url) or \
                re.search(r"/videos/(\d+)", play_url)
            if m:
                vid = m.group(1)

        # 有 video id → 换 token，返回带签名的子清单地址（分片才不会被打成推广片）
        if vid:
            signed = self._signed_playlist(vid)
            if signed:
                return {"parse": 0, "url": signed, "header": header}
            play_url = f"{self.api_base}/videos/{vid}/manifest/master.m3u8"

        if self.isVideoFormat(play_url):
            return {"parse": 0, "url": play_url, "header": header}

        # 兼容：给的是详情页地址，抓页面找清单/直链
        html = self._fetch(play_url)
        if html:
            html = html.replace("\\/", "/")
            m = re.search(r'https?://[^\s"\'<>]+?/manifest/master\.m3u8[^\s"\'<>]*', html)
            if m:
                return {"parse": 0, "url": m.group(0), "header": header}
            direct = re.search(r'https?://[^\s"\'<>]+?\.(?:m3u8|mp4)(?:\?[^\s"\'<>]*)?', html, re.I)
            if direct:
                return {"parse": 0, "url": direct.group(0), "header": header}
        return {"parse": 1, "url": play_url, "header": header}

    def proxy(self, params):
        # 本地代理入口；本插件默认用直链，不走代理。
        return [404, "text/plain", "", None]
