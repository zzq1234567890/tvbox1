# -*- coding: utf-8 -*-
"""Lvmao视频 py 源（blue92 导航收录） - FongMi/CatVodSpider 新式 net.req 形态。

2026-12-15 慢测可用：与 5x5x 同模板静态站，入口跳转当前域名，/category/ 分类、/vd/{id}/ 详情、m3u8 直链。域名会轮换，ext.host 可改；搜索路径未验证。
不绕过挑战/登录/付费：检测到挑战返回 blocked_by_waf，忘川弹
「打开浏览器验证」，手动验证后 clearance 由宿主注入 net.req。
解析器通用形态：MacCMS /vodtype//voddetail//vodplay/、静态站
/category/N/ + /vd/{id}/（含无引号属性）、根路径数字 ID 等。
成人源，默认隐藏、慢测限速。
ext 可配：{"host": "https://域名",
           "categories": [{"type_id": "/vodtype/1.html", "type_name": "电影"}],
           "search_path": "/vodsearch/{key}----------1---.html"}
type_id 直接填分类页路径即可。
"""
import json
import re
from html import unescape
from urllib.parse import quote, urljoin, urlparse

from base.spider import Spider as BaseSpider

_WAF_MARKERS = ("正在验证", "浏览器安全检测", "正在检测浏览器安全", "__cdnlah_pow_config",
                "工作量验证", "just a moment", "attention required",
                "cf-chl", "challenge-platform", "_cf_chl_opt")


class Spider(BaseSpider):
    # 类属性默认值：不依赖 init 先行（旧宿主 1.5.6 基类无 _page 等 helper）
    host = "https://www.lanzmdr.com"
    categories = [{'type_id': '/category/1/', 'type_name': '大陆'}, {'type_id': '/category/2/', 'type_name': '日韩'}, {'type_id': '/category/3/', 'type_name': '欧美'}, {'type_id': '/category/4/', 'type_name': '动画'}, {'type_id': '/category/5/', 'type_name': '三级'}]
    search_path = "/search/?keyword={key}"
    _headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
                "Referer": "https://www.lanzmdr.com/"}

    @staticmethod
    def _page(pg):
        try:
            return max(1, int(str(pg).strip()))
        except Exception:
            return 1

    def getName(self):
        return "Lvmao视频"

    def init(self, extend=""):
        cfg = {}
        if isinstance(extend, dict):
            cfg = extend
        elif isinstance(extend, str) and extend.strip():
            if extend.strip().startswith("http"):
                cfg = {"host": extend.strip()}
            else:
                try:
                    cfg = json.loads(extend)
                except Exception:
                    cfg = {}
        if isinstance(cfg, dict):
            if cfg.get("host"):
                self.host = str(cfg["host"]).rstrip("/")
            if cfg.get("search_path"):
                self.search_path = str(cfg["search_path"])
            cats = cfg.get("categories")
            if isinstance(cats, list) and cats:
                self.categories = [
                    {"type_id": str(c.get("type_id", "")), "type_name": str(c.get("type_name", ""))}
                    for c in cats if isinstance(c, dict) and c.get("type_id") is not None
                ]
        self._headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
            "Referer": self.host + "/",
        }
        return None

    # ---------- network ----------
    def _get(self, path):
        url = path if path.startswith("http") else self.host + (path if path.startswith("/") else "/" + path)
        resp = self.net.req(url, {"headers": dict(self._headers), "timeout": 15000, "cookie": True})
        code = resp.get("code", 0)
        content = resp.get("content") or ""
        if isinstance(content, bytes):
            content = content.decode("utf-8", "ignore")
        low = content.lower()
        if code in (403, 492) or any(m in low for m in _WAF_MARKERS):
            raise RuntimeError("blocked_by_waf: %s 挑战需要可见浏览器或站点授权接口"
                               % urlparse(url).netloc)
        if code != 200:
            raise RuntimeError("http_%s" % code)
        return content

    # ---------- parsing ----------
    @staticmethod
    def _clean(text):
        return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()

    _DETAIL_RE = re.compile(
        r'<a[^>]+href=(?:["\'])?([^\s"\'>]*(?:/voddetail/|/detail/|/video/|/movie/|/vod/|/vd/|/play/)\d+[^\s"\'>]*|/\d{4,}(?:\.html)?)(?:["\'])?[^>]*>(.*?)</a>',
        re.S | re.I)

    def _parse_list(self, html):
        items, seen = [], set()
        for m in self._DETAIL_RE.finditer(html):
            href, inner = unescape(m.group(1)), m.group(2)
            vid = urljoin(self.host + "/", href)
            if vid in seen:
                continue
            img = re.search(r'<img[^>]+(?:data-src|data-original|src)=(?:["\'])?([^\s"\'>]+)', inner, re.I)
            alt = re.search(r'<img[^>]+alt=["\']([^"\']*)', inner, re.I)
            title_attr = re.search(r'title=["\']([^"\']+)', m.group(0), re.I)
            title = self._clean(alt.group(1)) if alt and alt.group(1).strip() else \
                self._clean(title_attr.group(1)) if title_attr else self._clean(inner)
            if not title:
                continue
            seen.add(vid)
            items.append({
                "vod_id": vid,
                "vod_name": title,
                "vod_pic": urljoin(self.host + "/", unescape(img.group(1))) if img else "",
                "vod_remarks": "",
            })
        return items

    def _parse_categories(self, html):
        cats, seen = [], set()
        for m in re.finditer(
                r'<a[^>]+href=(?:["\'])?([^\s"\'>]*(?:/vodtype/|/type/|/category/|/c/|/p/)\d+[^\s"\'>]*)(?:["\'])?[^>]*>(.*?)</a>',
                html, re.S | re.I):
            path, name = unescape(m.group(1)), self._clean(m.group(2))
            if not name or len(name) > 12 or path in seen:
                continue
            seen.add(path)
            cats.append({"type_id": path, "type_name": name})
        return cats[:30]

    def _list_result(self, path, pg):
        try:
            html = self._get(path)
        except Exception as e:
            return {"page": pg, "pagecount": 0, "limit": 0, "total": 0, "list": [], "msg": str(e)}
        lst = self._parse_list(html)
        return {"page": pg, "pagecount": pg + 1 if lst else pg,
                "limit": len(lst), "total": 0, "list": lst}

    @staticmethod
    def _media_urls(html):
        text = html.replace("\\/", "/")
        text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
        urls = re.findall(r'https?://[^\s"\'<>\\]+?\.(?:m3u8|mp4)(?:\?[^\s"\'<>\\]*)?', text, re.I)
        return [unescape(u) for u in dict.fromkeys(urls)]

    # ---------- spider API ----------
    def homeContent(self, filter=False):
        cats = list(self.categories)
        try:
            found = self._parse_categories(self._get("/"))
            if found:
                cats = found
        except Exception:
            pass
        return {"class": cats, "filters": {}, "list": []}

    def homeVideoContent(self):
        result = self._list_result("/", 1)
        return {"list": result["list"], **({"msg": result["msg"]} if result.get("msg") else {})}

    def categoryContent(self, tid, pg, filter, extend):
        pg = self._page(pg)
        path = str(tid or "/")
        if pg > 1:
            if re.search(r"\d+\.html$", path):
                path = re.sub(r"(\d+)(\.html)$", r"\g<1>-%d\g<2>" % pg, path)
            else:
                path += ("&" if "?" in path else "?") + "page=%d" % pg
        return self._list_result(path, pg)

    def detailContent(self, ids):
        out = []
        for vid in ids or []:
            vid = str(vid).strip()
            url = vid if vid.startswith("http") else urljoin(self.host + "/", vid)
            try:
                html = self._get(url)
            except Exception as e:
                out.append({"vod_id": vid, "vod_name": "", "vod_pic": "",
                            "vod_play_from": "Lvmao视频", "vod_play_url": "",
                            "vod_content": str(e)})
                continue
            title_m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
            title = self._clean(title_m.group(1)).split("-")[0].split("_")[0].strip() if title_m else vid
            pic_m = re.search(r'property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html, re.I)
            # 播放页链接（集数）：/vodplay/ /play/ 等
            eps, seen = [], set()
            for m in re.finditer(r'<a[^>]+href=(?:["\'])?([^\s"\'>]*(?:/vodplay/|/play/)\d+[^\s"\'>]*)(?:["\'])?[^>]*>(.*?)</a>',
                                 html, re.S | re.I):
                ep_url = urljoin(self.host + "/", unescape(m.group(1)))
                name = self._clean(m.group(2)) or "播放"
                if ep_url in seen or len(name) > 30:
                    continue
                seen.add(ep_url)
                eps.append("%s$%s" % (name, ep_url))
            if not eps:
                eps = ["播放$%s" % url]
            out.append({
                "vod_id": vid,
                "vod_name": title,
                "vod_pic": unescape(pic_m.group(1)) if pic_m else "",
                "vod_remarks": "",
                "vod_content": "",
                "vod_play_from": "Lvmao视频",
                "vod_play_url": "#".join(eps),
            })
        return {"list": out}

    def searchContent(self, key, quick, pg="1"):
        pg = self._page(pg)
        path = self.search_path.replace("{key}", quote(str(key))).replace("{pg}", str(pg))
        return self._list_result(path, pg)

    def playerContent(self, flag, id, vipFlags):
        vid = str(id).strip()
        if re.search(r"\.(m3u8|mp4)(\?|$)", vid, re.I):
            return {"parse": 0, "playUrl": "", "url": vid, "header": dict(self._headers)}
        url = vid if vid.startswith("http") else urljoin(self.host + "/", vid)
        try:
            html = self._get(url)
        except Exception as e:
            return {"parse": 0, "playUrl": "", "url": "", "header": {}, "msg": str(e)}
        urls = self._media_urls(html)
        if urls:
            return {"parse": 0, "playUrl": "", "url": urls[0], "header": dict(self._headers)}
        return {"parse": 1, "playUrl": "", "url": url,
                "header": dict(self._headers), "msg": "未找到直链，交给网页嗅探"}

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4)(\?|$)", str(url), re.I))

    def manualVideoCheck(self):
        return True
