# coding=utf-8
# !/usr/bin/python
"""看剧AI (kanju72.com) spider.

站點已由蘋果 CMS 改為 SPA；所有資料來自 /v1 API，請求需要 HMAC 簽名。
"""
import hashlib
import hmac
import json
import requests
import secrets
import time
import urllib.parse

from base.spider import Spider


class Spider(Spider):
    API_KEY = "557d0e4ae929f438da6bd84412374e6086b8af09b3fed54bf22601d5bf8c54a0"

    def getName(self):
        return "看剧AI"

    def init(self, extend=""):
        # 主站使用 www.kanju.ai；kanju72.com 保留为同源备用站。
        # 两个域名使用同一套网站 API，但偶尔会出现单站点 CDN/缓存无结果。
        self.host = "https://www.kanju.ai"
        self._api_hosts = [
            "https://www.kanju.ai",
            "https://kanju.ai",
            "https://kanju72.com",
        ]
        self._home_sections = {}
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": self.host + "/",
        }
        self.log("看剧AI API 爬虫初始化完成")

    def isVideoFormat(self, url):
        return any(x in (url or "").lower() for x in (".m3u8", ".mp4", ".flv"))

    def manualVideoCheck(self):
        return False

    def _api_get(self, path):
        """调用主站签名 GET API；主站空结果或失败时自动切备用站。"""
        last = {}
        for host in self._api_hosts:
            try:
                data = self._api_request("GET", path, host=host)
                last = data if isinstance(data, dict) else {}
                # 搜索和首页若返回空数据，继续访问备用域名；详情等接口
                # 只要返回了对象就视为成功，避免把合法的电影空剧集误判。
                is_empty_listing = (
                    (path.startswith("/v1/browse/catalog") and not data.get("cards")) or
                    (path == "/v1/feed/home" and not data.get("sections"))
                )
                if not data.get("error") and not is_empty_listing:
                    return data
            except Exception as e:
                self.log("API站点 {} 请求失败: {}".format(host, e))
        return last

    def _api_request(self, method, path, body=None, host=None):
        """调用网站签名 API；播放线路需要 POST resolve-line 二次换取媒体地址。"""
        ts = str(int(time.time() * 1000))
        nonce = secrets.token_hex(16)
        raw = "{}\n{}\n{}\n{}".format(method, path, ts, nonce)
        signature = hmac.new(self.API_KEY.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
        host = host or self.host
        headers = self.headers.copy()
        headers["Referer"] = host + "/"
        headers.update({
            "X-AI-Movie-Site-Host": urllib.parse.urlparse(host).netloc,
            "x-ai-movie-timestamp": ts,
            "x-ai-movie-nonce": nonce,
            "x-ai-movie-signature": signature,
            "Content-Type": "application/json",
        })
        if method == "POST":
            # 部分 ok影视 版本的 Spider.fetch 只封裝 GET，因此 POST 使用 requests，
            # 避免把 postData 當成未知參數而直接失敗。
            rsp = requests.post(host + path, headers=headers,
                                data=json.dumps(body or {}, ensure_ascii=False), timeout=15)
        else:
            # GET 也使用 requests 并设定超时；部分 Spider.fetch 实现没有
            # 超时参数，主站故障时会把一次搜索卡死而不是进入备用站。
            rsp = requests.get(host + path, headers=headers, timeout=15)
        text = getattr(rsp, "text", "")
        if not text and getattr(rsp, "content", None):
            text = rsp.content.decode("utf-8", errors="ignore")
        try:
            return json.loads(text or "{}")
        except Exception:
            raise RuntimeError("{} 返回非JSON (HTTP {})".format(host, getattr(rsp, "status_code", "?")))

    def homeContent(self, filter):
        # 不在 Spider 内预写分类；栏目 ID 和名称必须来自网站首页 feed。
        result = {"class": [], "filters": {}}
        try:
            data = self._api_get("/v1/feed/home")
            cards = []
            self._home_sections = {}
            for section in data.get("sections", []):
                # 网站首页的排列顺序就是 sections 的顺序；保留栏目标题，
                # 供后续字段映射使用，但不伪造网站不存在的内容。
                section_id = section.get("id") or section.get("title")
                section_title = section.get("title") or section_id or ""
                section_cards = []
                for card in section.get("cards", []):
                    item = dict(card)
                    item["_section_title"] = section.get("title") or ""
                    item["_section_subtitle"] = section.get("subtitle") or ""
                    cards.append(item)
                    section_cards.append(item)
                if section_id and section_title:
                    self._home_sections[str(section_id)] = section_cards
                    result["class"].append({
                        "type_id": str(section_id),
                        "type_name": str(section_title),
                    })
            result["list"] = self._cards_to_videos(cards)
        except Exception as e:
            self.log("首页获取出错: {}".format(e))
            result["list"] = []
        return result

    def homeVideoContent(self):
        return self.homeContent(False)

    def categoryContent(self, tid, pg, filter, extend):
        try:
            # 首页栏目分类直接使用网站 feed 返回的真实 section，不转换成
            # 自定义的 series/anime/movie 等分类。
            section_cards = self._home_sections.get(str(tid))
            if section_cards is not None:
                page = int(pg or 1)
                limit = 20
                start = (page - 1) * limit
                videos = self._cards_to_videos(section_cards[start:start + limit])
                return {
                    "list": videos,
                    "page": page,
                    "pagecount": max(1, (len(section_cards) + limit - 1) // limit),
                    "limit": limit,
                    "total": len(section_cards),
                }
            params = {"kind": str(tid), "page": str(pg), "limit": "20"}
            if isinstance(extend, dict):
                params.update({k: v for k, v in extend.items() if v})
            path = "/v1/browse/catalog?" + urllib.parse.urlencode(params)
            data = self._api_get(path)
            videos = self._cards_to_videos(data.get("cards", []))
            pagination = data.get("pagination", {})
            return {"list": videos, "page": int(pg),
                    "pagecount": int(pagination.get("total_pages", 999) or 999),
                    "limit": 20, "total": int(pagination.get("total", 0) or 0)}
        except Exception as e:
            self.log("分类内容获取出错: {}".format(e))
            return {"list": [], "page": int(pg), "pagecount": 0, "limit": 20, "total": 0}

    def searchContent(self, key, quick, pg="1"):
        """现行搜索接口：/v1/browse/catalog?q=...&intent=catalog_search。"""
        try:
            key = (key or "").strip()
            if not key:
                return {"list": []}
            query = urllib.parse.urlencode({"q": key, "page": str(pg), "limit": "20", "intent": "catalog_search"})
            path = "/v1/browse/catalog?" + query
            self.log("搜索API: {}".format(self.host + path))
            data = self._api_get(path)
            return {"list": self._cards_to_videos(data.get("cards", []))}
        except Exception as e:
            self.log("搜索出错: {}".format(e))
            return {"list": []}

    def detailContent(self, ids):
        try:
            vid = ids[0]
            path = "/v1/catalog/{}?episodes=window&episode_limit=200".format(urllib.parse.quote(vid, safe=""))
            data = self._api_get(path)
            return {"list": [self._catalog_to_detail(data, vid)]}
        except Exception as e:
            self.log("详情获取出错: {}".format(e))
            return {"list": []}

    def playerContent(self, flag, id, vipFlags):
        """按網站播放來源選擇 line option，再返回該來源的 resolve ticket。"""
        try:
            token = str(id or "").split("$", 1)[-1]
            data = self._api_get("/v1/playback/resolve/{}?view=compact".format(urllib.parse.quote(token, safe="")))
            options = data.get("line_options", [])
            # flag 就是詳情頁輸出的 provider_name，例如「1080P-官方S」。
            # 不再按固定下標或自訂名稱猜測解析站點。
            wanted = str(flag or "").strip()
            preferred = next((x for x in options
                              if str(x.get("provider_name") or x.get("label") or "").strip() == wanted), None)
            default = next((x for x in options if x.get("selected")), None)
            # 保留用户选中的来源优先级；该来源失效时，按网站线路顺序自动尝试其他来源。
            candidates = []
            for item in [preferred, default] + options:
                if item and item not in candidates:
                    candidates.append(item)
            for selected in candidates:
                url = selected.get("url", "")
                if not url.startswith("resolve://"):
                    if url.startswith(("http://", "https://")):
                        return {"parse": 0, "playUrl": "", "url": url}
                    continue
                ticket = url[len("resolve://"):]
                resolved = self._api_request(
                    "POST", "/v1/playback/resolve-line?view=compact", {"ticket": ticket})
                real_url = (resolved.get("line") or {}).get("url") or ""
                if real_url.startswith(("http://", "https://")):
                    return {"parse": 0, "playUrl": "", "url": real_url}
            return {"parse": 1, "playUrl": "", "url": ""}
        except Exception as e:
            self.log("播放链接获取出错: {}".format(e))
            return {"parse": 1, "playUrl": "", "url": ""}

    def _cards_to_videos(self, cards):
        result, seen = [], set()
        for card in cards or []:
            vid = card.get("selected_variant_id") or card.get("id") or card.get("default_variant_id")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            kind_names = {
                "series": "电视剧",
                "anime": "动漫",
                "variety": "综艺",
                "movie": "电影",
                "short_drama": "短剧",
            }
            actors = card.get("actors") or []
            directors = card.get("directors") or []
            genres = card.get("genres") or []
            result.append({
                "vod_id": vid,
                # title 是网站卡片实际显示名称（包含“第X季”时不能改成 normalized_title）。
                "vod_name": card.get("title") or card.get("normalized_title") or "",
                "vod_pic": card.get("poster_url") or card.get("carousel_url") or "",
                "vod_remarks": card.get("remarks") or "",
                "vod_year": str(card.get("year") or ""),
                "type_name": kind_names.get(card.get("content_kind"), card.get("content_kind") or ""),
                "vod_area": card.get("area") or "",
                "vod_lang": card.get("language") or "",
                "vod_actor": ",".join(str(x) for x in actors if x),
                "vod_director": ",".join(str(x) for x in directors if x),
                "vod_class": ",".join(str(x) for x in genres if x),
                "vod_score": str(card.get("heat_value") or ""),
                "vod_content": card.get("description") or card.get("_section_subtitle") or "",
            })
        return result

    def _catalog_to_detail(self, data, vid):
        episodes = data.get("episodes") or []
        # 详情接口本身只返回 episodes；网站播放页的真实线路在 resolve API 中。
        # 用首集查询 provider_name，完全按网站当前返回的线路名称输出。
        source_names = []
        first_token = next((ep.get("token") or ep.get("id") for ep in episodes), "")
        if first_token:
            try:
                resolved = self._api_get("/v1/playback/resolve/{}".format(
                    urllib.parse.quote(first_token, safe="")))
                for option in resolved.get("line_options", []):
                    name = option.get("provider_name") or option.get("label")
                    if name and name not in source_names:
                        source_names.append(name)
            except Exception as e:
                self.log("读取播放来源失败: {}".format(e))
        if not source_names:
            source_names = ["自动优选"]

        groups = {name: [] for name in source_names}
        for ep in episodes:
            token = ep.get("token") or ep.get("id")
            title = ep.get("title") or ep.get("display_name") or ("第{}集".format(ep.get("number")))
            if token:
                for name in source_names:
                    groups[name].append("{}${}".format(title, token))
        return {
            "vod_id": vid,
            "vod_name": data.get("title") or data.get("normalized_title") or "",
            "vod_pic": data.get("poster_url") or data.get("carousel_url") or "",
            "type_name": data.get("content_kind") or "",
            "vod_year": str(data.get("year") or ""),
            "vod_area": data.get("area") or "",
            "vod_remarks": data.get("remarks") or "",
            "vod_actor": ",".join(data.get("actors") or []),
            "vod_director": ",".join(data.get("directors") or []),
            "vod_content": data.get("description") or "",
            "vod_play_from": "$$$".join(groups.keys()),
            "vod_play_url": "$$$".join("#".join(v) for v in groups.values()),
        }
