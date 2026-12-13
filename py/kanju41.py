# coding: utf-8
# 看剧AI (kanju41.com) TVBox .py 站源
# 站型: React SPA + JSON API /v1/ (非 MacCMS,无 HTML 可抓)
# 认证: 每请求 HMAC-SHA256 签名 (key 见 _SIGN_KEY; 消息 METHOD\npath?query\n毫秒时间戳\n32位hex nonce)
#   签名算法从前端 JS (movie-card-runtime) 还原并实测通过; 无签名返回 401 invalid_request_signature
# 分类: /v1/browse/catalog?kind=... ; 筛选来自 /v1/runtime/bootstrap 的 catalog_ui (已实测)
# 详情: /v1/catalog/<variant_id>; 播放: /v1/playback/resolve/<episode_token> 取线路,
#   直链 (resolve_mode=direct) 是 m3u8 直出 parse:0; 解析线 (resolve_mode=parse) 是 resolve:// 票据,
#   需 /v1/playback/resolve/line?ticket=... 换真地址 (见 playerContent)
# 联调状态: 2026-12-07 实测 —— 首页/分类/筛选/详情/搜索/直链播放均通; 4K 解析线换票据一步
#   在本沙盒验证失败 (沙盒出口 IP 每次请求都变,票据疑似绑定 IP,服务端回 invalid_public_playback_id),
#   playerContent 已按"现取现换"实现 (resolve 与换票据同一次播放调用内完成,同设备同 IP),
#   需在用户 TVBox 上实测 4K 线; 直链线不受影响
# 4K 置顶: 线路按"含 4K 的 label 优先, 再按 preference_weight 降序"排序
from base.spider import Spider as BaseSpider
import base64
import hashlib
import hmac
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

_SIGN_KEY = "557d0e4ae929f438da6bd84412374e6086b8af09b3fed54bf22601d5bf8c54a0"
_BASE = "https://kanju41.com"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

# 地区筛选: 显示名 -> API 参数值 (来自 catalog_ui,大陆/香港/台湾有映射)
_AREA_MAP = {"大陆": "中国大陆", "香港": "中国香港", "台湾": "中国台湾",
             "日本": "日本", "韩国": "韩国", "欧美": "欧美", "英国": "英国",
             "泰国": "泰国", "其它": "其它"}
_GENRES = {
    "movie": ["喜剧", "爱情", "动作", "犯罪", "科幻", "奇幻", "冒险", "灾难", "恐怖",
              "惊悚", "剧情", "战争", "歌舞", "经典", "悬疑", "动画", "同性", "网络电影"],
    "series": ["偶像", "爱情", "言情", "古装", "历史", "玄幻", "谍战", "历险", "都市",
               "科幻", "军旅", "喜剧", "武侠", "江湖", "罪案", "青春", "家庭", "战争",
               "悬疑", "穿越", "宫廷", "神话", "商战", "警匪", "动作", "惊悚", "剧情",
               "同性", "奇幻"],
    "anime": ["热血", "格斗", "机战", "少女", "竞技", "科幻", "魔幻", "爆笑", "推理",
              "冒险", "恋爱", "校园", "治愈", "泡面", "穿越", "灵异", "耽美", "剧场版", "其它"],
    "variety": ["真人秀", "选秀", "网综", "脱口秀", "搞笑", "竞技", "情感", "访谈",
                "演唱会", "晚会", "其它"],
    "short_drama": ["真人剧", "comic", "偶像", "爱情", "言情", "古装", "历史", "玄幻",
                    "谍战", "都市", "历险", "科幻", "军旅", "喜剧", "武侠", "江湖", "罪案",
                    "青春", "家庭", "战争", "悬疑", "穿越", "宫廷", "神话", "商战", "警匪",
                    "动作", "惊悚", "剧情", "同性", "奇幻", "女性", "系统", "逆袭", "无敌",
                    "乡村", "古风", "赘婿", "萌宝", "种田", "犯罪", "年代", "志怪", "战神",
                    "婚姻", "现言", "宫斗", "友情", "职场", "民国", "法律", "抗战", "时空",
                    "反转", "仙侠", "末世", "体育", "刑侦", "成长", "游戏", "脑洞", "冒险",
                    "恐怖", "古代", "医疗", "推理", "灾难", "搞笑", "玄学", "轻喜剧", "家族",
                    "超凡", "日常", "伦理", "重生", "经营", "温情", "横屏", "竖屏"],
}
_LANGS = ["国语", "粤语", "英语", "韩语", "日语", "西班牙语", "法语", "德语",
          "意大利语", "泰国语", "其它"]
_AREAS = ["大陆", "香港", "台湾", "日本", "韩国", "欧美", "英国", "泰国", "其它"]
_MAX_LINES = 25  # 详情播放树最多线路数 (4K 优先, 其余按权重)


class Spider(BaseSpider):
    def getName(self):
        return "看剧AI"

    def getDependence(self):
        return []

    def setExtendInfo(self, extend):
        return None

    def init(self, extend=""):
        return None

    # ---------------- 内部工具 ----------------
    def _headers(self, method, path_query):
        import secrets
        ts = str(int(time.time() * 1000))
        nonce = secrets.token_hex(16)
        msg = "%s\n%s\n%s\n%s" % (method, path_query, ts, nonce)
        sig = hmac.new(_SIGN_KEY.encode("utf-8"), msg.encode("utf-8"),
                       hashlib.sha256).hexdigest()
        return {
            "User-Agent": _UA,
            "Accept": "application/json",
            "x-ai-movie-timestamp": ts,
            "x-ai-movie-nonce": nonce,
            "x-ai-movie-signature": sig,
        }

    def _get_json(self, path, params=None, retries=2):
        """唯一取数入口: urllib + HMAC 签名 + gzip + 重试, 返回解析后的 dict 或 None"""
        if params:
            qs = urllib.parse.urlencode(params)
            pq = path + "?" + qs
        else:
            pq = path
        last_err = None
        for _ in range(retries + 1):
            try:
                req = urllib.request.Request(
                    _BASE + pq, headers=self._headers("GET", pq))
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                try:
                    with urllib.request.urlopen(req, timeout=25,
                                                context=ctx) as r:
                        raw = r.read()
                except ssl.SSLError:
                    with urllib.request.urlopen(req, timeout=25) as r:
                        raw = r.read()
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8", "ignore"))
            except Exception as e:
                last_err = e
                time.sleep(0.5)
        return None

    @staticmethod
    def _pack(vid, name="", pic="", remark=""):
        try:
            j = json.dumps({"id": vid, "name": name, "pic": pic,
                            "remark": remark}, ensure_ascii=False)
            return "kj:" + base64.urlsafe_b64encode(
                j.encode("utf-8")).decode("ascii")
        except Exception:
            return vid

    @staticmethod
    def _unpack(vid):
        """返回 (variant_id, 打包的 name/pic/remark dict)"""
        if isinstance(vid, str) and vid.startswith("kj:"):
            try:
                j = base64.urlsafe_b64decode(
                    vid[3:].encode("ascii")).decode("utf-8")
                d = json.loads(j)
                return d.get("id", ""), d
            except Exception:
                return vid, {}
        return vid, {}

    @staticmethod
    def _card(card):
        if not isinstance(card, dict):
            return None
        vid = card.get("id") or card.get("variant_id") or ""
        name = (card.get("title") or "").strip()
        if not vid or not name:
            return None
        pic = card.get("poster_url") or card.get("carousel_url") or ""
        return {
            "vod_id": Spider._pack(vid, name, pic,
                                   card.get("remarks") or ""),
            "vod_name": name,
            "vod_pic": pic,
            "vod_year": str(card.get("year") or ""),
            "vod_area": card.get("area") or "",
            "vod_lang": card.get("language") or "",
            "vod_remarks": card.get("remarks") or "",
            "vod_actor": ", ".join(card.get("actors") or []),
            "vod_director": ", ".join(card.get("directors") or []),
            "vod_class": ", ".join(card.get("genres") or []),
            "type_name": {"movie": "电影", "series": "电视剧", "anime": "动漫",
                          "variety": "综艺", "short_drama": "短剧",
                          "documentary": "纪录片", "sports": "体育"}.get(
                              card.get("content_kind") or "", ""),
        }

    @staticmethod
    def _year_options():
        y = time.localtime().tm_year
        return [
            {"n": "全部", "v": ""},
            {"n": "今年", "v": str(y)},
            {"n": "去年", "v": str(y - 1)},
            {"n": "更早", "v": "lte:%d" % (y - 2)},
            {"n": "90年代", "v": "1990-1999"},
            {"n": "80年代", "v": "1980-1989"},
            {"n": "1980年以前", "v": "lte:1979"},
        ]

    def _filters_for(self, kind):
        """每个 kind 的筛选组: genre / area / language / year / sort"""
        def grp(key, name, opts):
            return {"key": key, "name": name,
                    "value": [{"n": "全部", "v": ""}] + opts}
        g = grp("genre", "分类",
                [{"n": x, "v": x} for x in _GENRES.get(kind, [])])
        a = grp("area", "地区",
                [{"n": x, "v": _AREA_MAP.get(x, x)} for x in _AREAS])
        l = grp("language", "语言",
                [{"n": x, "v": x} for x in _LANGS])
        y = {"key": "year", "name": "年份",
             "value": self._year_options()}
        s = {"key": "sort", "name": "排序",
             "value": [{"n": "全部", "v": ""},
                       {"n": "最新", "v": "updated_desc"},
                       {"n": "最热", "v": "heat_desc"}]}
        return [g, a, l, y, s]

    def _apply_extend(self, params, extend):
        """把 TVBox extend 映射成 browse/catalog 的查询参数"""
        if not isinstance(extend, dict):
            return params
        for k in ("genre", "area", "language", "sort"):
            v = (extend.get(k) or "").strip()
            if v:
                params[k] = v
        yv = (extend.get("year") or "").strip()
        if yv:
            if yv.startswith("lte:"):
                params["year_lte"] = yv[4:]
            elif "-" in yv and re.match(r"^\d{4}-\d{4}$", yv):
                a, b = yv.split("-")
                params["year_gte"] = a
                params["year_lte"] = b
            else:
                params["year"] = yv
        return params

    # ---------------- 六方法 ----------------
    def homeContent(self, filter):
        classes = [
            {"type_id": "movie", "type_name": "电影"},
            {"type_id": "series", "type_name": "电视剧"},
            {"type_id": "anime", "type_name": "动漫"},
            {"type_id": "variety", "type_name": "综艺"},
            {"type_id": "short_drama", "type_name": "短剧"},
            {"type_id": "updates", "type_name": "最近更新"},
        ]
        filters = {}
        if filter:
            for c in classes:
                tid = c["type_id"]
                filters[tid] = (self._filters_for(tid)
                                if tid != "updates" else [])
        return {"class": classes, "filters": filters}

    def homeVideoContent(self):
        try:
            d = self._get_json("/v1/feed/home")
            lst = []
            if isinstance(d, dict):
                for sec in d.get("sections") or []:
                    for card in sec.get("cards") or []:
                        v = self._card(card)
                        if v:
                            lst.append(v)
            if lst:
                return {"list": lst}
        except Exception:
            pass
        # 首页为空走分类兜底: 电影第 1 页
        try:
            return self.categoryContent("movie", "1", True, {})
        except Exception:
            return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        try:
            pg = int(pg or 1)
        except Exception:
            pg = 1
        params = {"page": str(pg), "limit": "20"}
        if tid == "updates":
            params["intent"] = "latest_catalog"
        else:
            params["kind"] = tid
        params = self._apply_extend(params, extend)
        # 默认排序显式传 heat_desc: 不传 sort 时服务端默认排序在页边界有 1 条重叠,
        # 显式 heat_desc 实测 p1/p2 零重叠 (与 catalog_ui 的 default_sort 一致)
        if tid != "updates" and not params.get("sort"):
            params["sort"] = "heat_desc"
        d = self._get_json("/v1/browse/catalog", params)
        lst = []
        pagecount = pg
        if isinstance(d, dict):
            for card in d.get("cards") or []:
                v = self._card(card)
                if v:
                    lst.append(v)
            p = d.get("pagination") or {}
            if p.get("has_more"):
                pagecount = pg + 1
            elif p.get("next_page"):
                try:
                    pagecount = int(p["next_page"])
                except Exception:
                    pagecount = pg
        return {"list": lst, "page": pg, "pagecount": pagecount,
                "limit": 20, "total": 1000}

    def detailContent(self, ids):
        vid, packed = self._unpack(ids[0] if ids else "")
        name = packed.get("name", "")
        pic = packed.get("pic", "")
        remark = packed.get("remark", "")
        vod = {
            "vod_id": ids[0] if ids else vid,
            "vod_name": name,
            "vod_pic": pic,
            "vod_remarks": remark,
            "vod_play_from": "",
            "vod_play_url": "",
        }
        if not vid:
            return {"list": [vod]}
        try:
            d = self._get_json("/v1/catalog/" + urllib.parse.quote(vid))
        except Exception:
            d = None
        if not isinstance(d, dict) or d.get("object") != "catalog.detail":
            # 详情抓不到: 用打包值兜底, 至少给一条播放线
            if name:
                vod["vod_play_from"] = "网页播放器"
                vod["vod_play_url"] = "正片$%s" % vid
            return {"list": [vod]}
        vod["vod_name"] = d.get("title") or name
        vod["vod_pic"] = d.get("poster_url") or d.get("carousel_url") or pic
        vod["vod_year"] = str(d.get("year") or "")
        vod["vod_area"] = d.get("area") or ""
        vod["vod_lang"] = d.get("language") or ""
        vod["vod_actor"] = ", ".join(d.get("actors") or [])
        vod["vod_director"] = ", ".join(d.get("directors") or [])
        vod["vod_class"] = ", ".join(d.get("genres") or [])
        vod["vod_content"] = (d.get("description") or "").strip()
        vod["vod_remarks"] = d.get("remarks") or remark
        eps = d.get("episodes") or []
        if not eps:
            vod["vod_play_from"] = "网页播放器"
            vod["vod_play_url"] = "正片$%s" % vid
            return {"list": [vod]}
        # 取首集线路表 (只调一次 resolve, 线路在各集间基本一致)
        lines = self._resolve_lines(eps[0].get("token") or "")
        if not lines:
            # 拿不到线路: 退化成单组, 每集直接用 episode token 播 (playerContent 再 resolve)
            lines = [{"label": "网页播放器", "line_id": "",
                      "mode": "parse", "url": "", "weight": 0}]
        play_from, play_url = self._build_play_tree(eps, lines)
        vod["vod_play_from"] = play_from
        vod["vod_play_url"] = play_url
        return {"list": [vod]}

    def searchContent(self, key, quick, pg="1"):
        try:
            pg = int(pg or 1)
        except Exception:
            pg = 1
        key = (key or "").strip()
        if not key:
            return {"list": [], "page": pg}
        d = self._get_json("/v1/browse/catalog",
                           {"q": key, "page": str(pg), "limit": "20"})
        lst = []
        if isinstance(d, dict):
            for card in d.get("cards") or []:
                v = self._card(card)
                if v:
                    lst.append(v)
        return {"list": lst, "page": pg}

    def playerContent(self, flag, id, vipFlags):
        # id: "<集名>$<episode_token>@<line_id>"
        ident = (id or "").rsplit("$", 1)[-1]
        if "@" in ident:
            ep_token, line_id = ident.split("@", 1)
        else:
            ep_token, line_id = ident, ""
        if not ep_token:
            return {"parse": 1, "url": id or ""}
        lines = self._resolve_lines(ep_token)
        line = None
        for ln in lines:
            if line_id and ln.get("line_id") == line_id:
                line = ln
                break
        if line is None and lines:
            # 该集没有这条线: 退到第一条直链, 再退第一条线
            for ln in lines:
                if ln.get("mode") == "direct" and ln.get("url", "").startswith("http"):
                    line = ln
                    break
            if line is None:
                line = lines[0]
        if line is None:
            return {"parse": 1,
                    "url": "https://kanju41.com/player/%s" % urllib.parse.quote(ep_token)}
        url = line.get("url") or ""
        if line.get("mode") == "direct" and url.startswith("http"):
            return {"parse": 0, "url": url,
                    "header": {"User-Agent": _UA}}
        # 解析线: 用新鲜票据换真地址 (与 resolve 同一次调用内完成, 同设备同 IP)
        ticket = ""
        if url.startswith("resolve://"):
            ticket = url[len("resolve://"):]
        if ticket:
            real = self._resolve_ticket(ticket)
            if real:
                return {"parse": 0, "url": real,
                        "header": {"User-Agent": _UA}}
        # 换票据失败: 退 parse:1 给站点播放页 (需站内播放器, 沙盒因出口 IP 轮换无法验证此步)
        return {"parse": 1,
                "url": "https://kanju41.com/player/%s" % urllib.parse.quote(ep_token)}

    # ---------------- 播放线路 ----------------
    def _resolve_lines(self, ep_token):
        """GET /v1/playback/resolve/<episode_token> -> 线路列表 (已按 4K 置顶排好序)"""
        if not ep_token:
            return []
        d = self._get_json("/v1/playback/resolve/" +
                           urllib.parse.quote(ep_token))
        if not isinstance(d, dict) or not d.get("line_options"):
            return []
        out = []
        seen_url = set()
        for ln in d.get("line_options") or []:
            label = (ln.get("display_label") or ln.get("label") or
                     ln.get("provider_name") or "线路").strip()
            label = label.replace("$", "").replace("#", "")
            lid = ln.get("playback_source_id") or ln.get("id") or ""
            mode = ln.get("resolve_mode") or ""
            url = (ln.get("url") or "").strip()
            try:
                w = int(ln.get("preference_weight") or 0)
            except Exception:
                w = 0
            if mode == "direct" and url.startswith("http"):
                if url in seen_url:
                    continue
                seen_url.add(url)
            if not lid and not url:
                continue
            out.append({"label": label, "line_id": lid, "mode": mode,
                        "url": url, "weight": w,
                        "is4k": ("4K" in label or "4k" in label)})
        # 4K 置顶, 再按权重降序
        out.sort(key=lambda x: (0 if x["is4k"] else 1, -x["weight"]))
        return out[:_MAX_LINES]

    def _resolve_ticket(self, ticket):
        """GET /v1/playback/resolve/line?ticket=... -> 真实播放地址 (或 None)"""
        d = self._get_json("/v1/playback/resolve/line",
                           {"ticket": ticket})
        if not isinstance(d, dict):
            return None
        ln = d.get("line") or {}
        url = (ln.get("url") or "").strip()
        if url.startswith("http"):
            return url
        return None

    def _build_play_tree(self, eps, lines):
        """播放树: 每条线一组, 组内是全部剧集; 集标识 = episode_token@line_id"""
        froms = []
        urls = []
        for ln in lines:
            label = (ln.get("label") or "线路").replace("$$$", "")
            parts = []
            for ep in eps:
                title = (ep.get("title") or "").strip()
                if not title:
                    num = ep.get("number")
                    title = "第%s集" % num if num else "正片"
                title = title.replace("$", "").replace("#", "")
                token = ep.get("token") or ""
                if not token:
                    continue
                parts.append("%s$%s@%s" % (title, token, ln.get("line_id") or ""))
            if not parts:
                continue
            froms.append(label)
            urls.append("#".join(parts))
        if not froms:
            return "网页播放器", "正片$%s" % (eps[0].get("token") or "")
        return "$$$".join(froms), "$$$".join(urls)

    def localProxy(self, param):
        return None
