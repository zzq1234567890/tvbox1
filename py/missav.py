# -*- coding: utf-8 -*-
"""
站点形态：成人 HTML 大站 + 全站 Cloudflare 盾（missav.ai，直连 403 挑战页）
播放链路：
  1) 列表/详情/搜索走 SupJav 型静默 WebView 过盾取 DOM（HQPorner 实机版移植）
     回调类 dynamic_proxy 作基类、Java 对象保引用、先静默约 4 秒自动过盾
     需要人工才弹 180dp 小窗，Cookie+UA 持久化，禁止验证卡片/失败冷却
  2) 列表卡片通用解析：详情链 /dm18/cn/{code} 为锚，窗口内取封面与标题
  3) 详情页播放器为 eval 打包脚本，解包后取 surrit.com 的 m3u8 主表
     全文 m3u8 正则兜底，playerContent 现取现解 parse:0 带 UA/Referer
  4) HLS 主表多档自适应，分片同域；本地无法直连取证广告特征，
     若实机有广告再套 localProxy 清洗（组装器已带 AdFilter 基线）
分类手法：静态中文分类（最新/无码流出/有码/无码/素人/女优/类型入口）
  分类页 /dm18/cn/{slug}，翻页 ?page=N，搜索 /dm18/cn/search/{kw}
典型故障与定位：
  列表为空 -> 过盾未完成或 DOM 结构变化，先看弹窗是否出现
  详情无播放 -> 打包脚本格式变化，查 surrit 域名与 playlist.m3u8 字样
  播放 403 -> m3u8 签名过期，playerContent 现取，header 带 Referer
约束：首页零网络；分类静态中文；不硬编码 Cookie/cf_clearance
验收记录：2026-12-15 本地结构门禁与解析函数合成样本验证；
  真站被 CF 挡无法本地冒烟，列表/播放待实机确认
接口细节：dm18 为站内镜像段，cn 为中文界面段，详情 code 多为番号小写
  封面域名 fourhoi.com，路径 /{code}/cover-t.jpg 一类，data-src 优先
  时长角标在卡片文本内，HH:MM:SS 或 MM:SS 形态正则提取
搜索说明：关键词 URL 编码后拼 search 路径，番号搜索效果最好
"""

import html as html_lib
import json
import os
import re
import threading
import time
import posixpath
from urllib.parse import quote, urljoin, unquote, urlparse, parse_qsl
from base.spider import Spider as BaseSpider

HOST = "https://missav.ai"
BASE = HOST + "/cn"
UA_MOBILE_ANDROID = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)

CLASSES = [
    ("new", "最近更新"),
    ("release", "新作上市"),
    ("uncensored-leak", "无码流出"),
    ("chinese-subtitle", "中文字幕"),
    ("today-hot", "今日热门"),
    ("weekly-hot", "本周热门"),
    ("monthly-hot", "本月热门"),
    ("fc2", "FC2"),
    ("siro", "素人SIRO"),
    ("luxu", "素人LUXU"),
    ("gana", "素人GANA"),
    ("actresses", "女优"),
    ("genres", "类型"),
    ("makers", "厂商"),
]

_HTML_CACHE = {}
_COOKIE_BAD_UNTIL = [0]

SKIP_SLUGS = {"new", "uncensored-leak", "censored", "uncensored",
              "amateur", "chinese-subtitle", "english-subtitle",
              "actresses", "genres", "makers", "today-hot",
              "weekly-hot", "monthly-hot", "search", "login",
              "register", "history", "favorites", "dm18", "cn", "release"}


class Spider(BaseSpider):
    def init(self, extend=""):
        self.host = HOST
        self.headers = {
            "User-Agent": UA_MOBILE_ANDROID,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
            "Referer": HOST + "/",
        }
        self._cf_lock = threading.Lock()
        self._cf_error = ""
        self._cf_failed_at = 0
        self._handler = None
        self._cf_dialog = None
        self._cf_webview = None
        self._cf_listener = None
        self._cf_webview_client = None
        self._cf_ui_task = None
        self._cf_poll_task = None
        self._cf_wait = None
        self._cf_cookie = ""
        self._cf_ua = ""
        self._cf_final_url = ""
        self._cf_html = ""
        self._cf_value_callback = None
        self._html_cache = {}
        self._session_file = self._session_path()
        self._load_session()
        if extend:
            try:
                data = json.loads(extend) if isinstance(extend, str) else extend
                if isinstance(data, dict) and data.get("cookie"):
                    self._cf_cookie = str(data["cookie"])
            except Exception:
                pass

    def getName(self):
        return "MissAV"

    def homeContent(self, filter):
        return {"class": [{"type_id": tid, "type_name": name}
                          for tid, name in CLASSES]}

    def homeVideoContent(self):
        return {"list": self._list(BASE + "/new")[:30]}

    def categoryContent(self, tid, pg, filter, extend):
        pg = self._norm_pg(pg)
        if tid in ("actresses", "genres", "makers"):
            return self._entity_list(tid, pg)
        if str(tid).startswith("catgroup:"):
            slug = str(tid)[9:]
            url = "%s/%s" % (BASE, slug)
        else:
            url = "%s/%s" % (BASE, tid)
        if pg > 1:
            url += "?page=%d" % pg
        items = self._list(url)
        if items:
            nxt = url.split("?")[0] + "?page=%d" % (pg + 1)
            threading.Thread(target=self._get, args=(nxt,),
                             daemon=True).start()
        return {"list": items, "page": pg,
                "pagecount": 9999 if items else pg,
                "limit": len(items) or 30,
                "total": 99999 if items else 0}

    def detailContent(self, ids):
        code = self._norm_ids(ids)
        if not code:
            return {"list": []}
        if code.startswith("catgroup:"):
            slug = code[9:]
            items = self._list("%s/%s" % (BASE, slug))
            eps = "#".join("%s$%s" % (x["vod_name"][:40], x["vod_id"])
                           for x in items)
            return {"list": [{"vod_id": code, "vod_name": slug,
                              "vod_pic": items[0]["vod_pic"] if items else "",
                              "vod_play_from": "视频列表",
                              "vod_play_url": eps}]}
        text = self._get("%s/%s" % (BASE, code))
        title = self._meta(text, "og:title") or code.upper()
        pic = self._meta(text, "og:image")
        return {"list": [{"vod_id": code, "vod_name": title,
                          "vod_pic": pic, "vod_remarks": code.upper(),
                          "vod_play_from": "在线播放",
                          "vod_play_url": "播放$%s" % code}]}

    def searchContent(self, key, quick, pg="1"):
        pg = self._norm_pg(pg)
        url = "%s/search/%s" % (BASE, quote(str(key or "").strip()))
        if pg > 1:
            url += "?page=%d" % pg
        items = self._list(url)
        if items:
            nxt = url.split("?")[0] + "?page=%d" % (pg + 1)
            threading.Thread(target=self._get, args=(nxt,),
                             daemon=True).start()
        return {"list": items, "page": pg,
                "pagecount": 9999 if items else pg,
                "limit": len(items) or 30,
                "total": 99999 if items else 0}

    def playerContent(self, flag, id, vipFlags):
        code = str(id or "").strip()
        text = self._get("%s/%s" % (BASE, code))
        url = self._extract_m3u8(text)
        if url:
            return {"parse": 0, "jx": 0, "url": url,
                    "header": {"User-Agent": self.headers["User-Agent"],
                               "Referer": HOST + "/"}}
        return {"parse": 1, "jx": 0, "url": "%s/%s" % (BASE, code),
                "header": {"User-Agent": self.headers["User-Agent"],
                           "Referer": HOST + "/"}}

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4|flv|m4s)(\?|$)",
                              str(url or ""), re.I))

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def _list(self, url):
        return self._parse_list(self._get(url))

    def _parse_list(self, text):
        if not text:
            return []
        out, seen = [], set()
        for match in re.finditer(
                r'href="(?:https?://[^"/]+)?(?:/dm\d+)?(?:/cn)?/([a-z0-9][a-z0-9\-]{2,})"',
                text):
            code = match.group(1)
            if code in SKIP_SLUGS or code in seen or code in {c[0] for c in CLASSES}:
                continue
            window = text[match.start():match.start() + 1600]
            pic_match = re.search(
                r'(?:data-src|src)="(https?://[^"]+\.(?:jpg|webp|png)[^"]*)"',
                window)
            title_match = re.search(r'alt="([^"]{2,})"', window)
            if not title_match:
                text_match = re.search(r">([^<>]{4,120})</a>", window)
                if text_match and ":" not in text_match.group(1):
                    title_match = text_match
            if not pic_match and not title_match:
                continue
            seen.add(code)
            duration = re.search(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b", window)
            if not duration:
                continue
            out.append({
                "vod_id": code,
                "vod_name": html_lib.unescape(
                    title_match.group(1)) if title_match else code.upper(),
                "vod_pic": (pic_match.group(1) if pic_match and
                            not pic_match.group(1).startswith("data:")
                            else "https://fourhoi.com/%s/cover-n.jpg" % code),
                "vod_remarks": duration.group(1) if duration else code.upper(),
            })
        return out

    def _entity_list(self, tid, pg):
        text = self._get("%s/%s%s" % (BASE, tid,
                                       "?page=%d" % pg if pg > 1 else ""))
        out, seen = [], set()
        for match in re.finditer(
                r'href="(?:https?://[^"/]+)?(?:/dm\d+)?(?:/cn)?/([a-z0-9\-]{2,})/([^"/]{2,})"',
                text or ""):
            slug = match.group(2).strip("/")
            if match.group(1) != tid:
                continue
            if slug in SKIP_SLUGS or slug in seen or slug == "ranking":
                continue
            window = text[match.start():match.start() + 1200]
            pic_match = re.search(
                r'(?:data-src|src)="(https?://[^"]+\.(?:jpg|webp|png)[^"]*)"',
                window)
            name_match = re.search(r'alt="([^"]{2,})"', window)
            if not name_match:
                text_match = re.search(r">([^<>]{2,60})</a>", window)
                if text_match:
                    name_match = text_match
            seen.add(slug)
            out.append({
                "vod_id": "catgroup:%s/%s" % (match.group(1), slug),
                "vod_name": html_lib.unescape(
                    name_match.group(1)).strip() if name_match else slug,
                "vod_pic": pic_match.group(1) if pic_match else "",
                "vod_remarks": "分类", "vod_tag": "folder",
            })
        return {"list": out, "page": pg,
                "pagecount": 9999 if out else pg,
                "limit": len(out) or 48, "total": 99999 if out else 0}

    def _extract_m3u8(self, text):
        if not text:
            return ""
        unpacked = self._unpack(text)
        for source in (unpacked, text):
            match = re.search(r"https?://[^\s\"'\\]+\.m3u8[^\s\"'\\]*", source)
            if match:
                return match.group(0)
        match = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                          r"[0-9a-f]{4}-[0-9a-f]{12})", unpacked)
        if match:
            return "https://surrit.com/%s/playlist.m3u8" % match.group(1)
        return ""

    def _unpack(self, text):
        match = re.search(
            r"eval\(function\(p,a,c,k,e,d\).*?\}\('(.*?)',(\d+),(\d+),"
            r"'(.*?)'\.split\('\|'\)", text, re.S)
        if not match:
            return ""
        payload, radix, count, words = (
            match.group(1), int(match.group(2)),
            int(match.group(3)), match.group(4).split("|"))

        def decode(num):
            chars = "0123456789abcdefghijklmnopqrstuvwxyz"
            if num == 0:
                return "0"
            out = ""
            while num:
                out = chars[num % radix] + out
                num //= radix
            return out

        table = {}
        for index in range(count):
            word = words[index] if index < len(words) else ""
            table[decode(index)] = word or decode(index)
        return re.sub(r"\b\w+\b",
                      lambda m: table.get(m.group(0), m.group(0)), payload)

    def _read_webview_cookie(self):
        pass

    def _get(self, url):
        cached = _HTML_CACHE.get(url)
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        html = self._get_fresh(url)
        if html:
            _HTML_CACHE[url] = (time.time(), html)
        return html

    def _get_fresh(self, url):
        self._read_webview_cookie()
        text = "" if time.time() < _COOKIE_BAD_UNTIL[0] else self._fetch_with_cookie(url)
        if text and len(text) > 8000 and not self._is_cf_challenge(text):
            return text
        with self._cf_lock:
            # 锁内再试一次，别的线程可能刚过完盾
            text = self._fetch_with_cookie(url)
            if (text and len(text) > 8000
                    and not self._is_cf_challenge(text)):
                return text
            _COOKIE_BAD_UNTIL[0] = time.time() + 600
            web_html = self._cf_show_dialog(url)
            if not web_html:
                self._cf_failed_at = time.time()
            if web_html and not self._is_cf_challenge(web_html):
                return web_html
            text = self._fetch_with_cookie(url)
            return text if text and not self._is_cf_challenge(text) else ""

    def _fetch_with_cookie(self, url):
        headers = dict(self.headers)
        if self._cf_cookie:
            headers["Cookie"] = self._cf_cookie
        try:
            resp = self.fetch(url, headers=headers, timeout=25)
        except Exception:
            return ""
        if resp and resp.text:
            return resp.text
        return ""

    @staticmethod
    def _is_cf_challenge(text):
        body = str(text or "").lower()
        marks = ("cf_chl", "challenge-platform", "cf-turnstile",
                 "just a moment", "checking your browser",
                 "enable javascript and cookies to continue")
        return "challenge-platform" in body or (
            "cloudflare" in body and any(m in body for m in marks))

    def _session_path(self):
        try:
            base = os.path.dirname(os.path.abspath(__file__))
        except Exception:
            base = "/storage/emulated/0/tvbox/sites-py"
        return os.path.join(base, ".missav_webview_session.json")

    def _load_session(self):
        try:
            if not os.path.isfile(self._session_file):
                return
            with open(self._session_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                if not self._cf_cookie:
                    self._cf_cookie = str(data.get("cookie") or "")
                if data.get("ua"):
                    self.headers["User-Agent"] = str(data["ua"])
        except Exception:
            pass

    def _save_cf_session(self):
        self._save_session()

    def _save_session(self):
        if not self._cf_cookie:
            return
        try:
            data = {"cookie": self._cf_cookie,
                    "ua": self.headers.get("User-Agent", ""),
                    "host": self.host}
            tmp = self._session_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self._session_file)
        except Exception:
            pass

    def _cf_activity(self):
        try:
            from java.lang import Class
            cls = Class.forName('android.app.ActivityThread')
            thread = cls.getMethod('currentActivityThread', None).invoke(None, None)
            field = cls.getDeclaredField('mActivities')
            field.setAccessible(True)
            for record in field.get(thread).values().toArray():
                try:
                    rc = record.getClass()
                    paused = rc.getDeclaredField('paused')
                    paused.setAccessible(True)
                    if paused.getBoolean(record):
                        continue
                    activity = rc.getDeclaredField('activity')
                    activity.setAccessible(True)
                    return activity.get(record)
                except Exception:
                    continue
        except Exception as e:
            print(f'[MissAV] 获取 Activity 失败: {e}')
        return None

    def _cf_run_ui(self, func):
        try:
            if self._handler is None:
                from android.os import Handler, Looper
                self._handler = Handler(Looper.getMainLooper())
            from java import dynamic_proxy
            from java.lang import Runnable
            outer = self
            class Task(dynamic_proxy(Runnable)):
                def run(self):
                    try:
                        func()
                    except Exception as e:
                        print(f'[MissAV] 验证 UI 异常: {e}')
                        if outer._cf_wait:
                            outer._cf_wait.set()
            task = Task()
            self._cf_ui_task = task
            self._handler.post(task)
            return True
        except Exception as e:
            print(f'[MissAV] UI 调度失败: {e}')
            return False

    def _cf_show_dialog(self, target_url):
        wait = threading.Event()
        self._cf_wait = wait
        self._cf_html = ''
        self._cf_final_url = target_url

        def build():
            try:
                from java import jclass, dynamic_proxy
                from java.lang import Runnable
                activity = self._cf_activity()
                if activity is None or activity.isFinishing():
                    wait.set()
                    return

                WebView = jclass('android.webkit.WebView')
                WebViewClient = jclass('android.webkit.WebViewClient')
                CookieManager = jclass('android.webkit.CookieManager')
                AlertDialog = jclass('android.app.AlertDialog')
                OnClick = jclass('android.content.DialogInterface$OnClickListener')
                ViewGroup = jclass('android.view.ViewGroup')
                ValueCallback = jclass('android.webkit.ValueCallback')

                outer = self
                manager = CookieManager.getInstance()
                manager.setAcceptCookie(True)
                if outer._cf_cookie:
                    for cookie_part in outer._cf_cookie.split(';'):
                        cookie_part = cookie_part.strip()
                        if '=' in cookie_part:
                            manager.setCookie(outer.host, cookie_part)
                            manager.setCookie(target_url, cookie_part)
                    manager.flush()
                web = WebView(activity)
                manager.setAcceptThirdPartyCookies(web, True)
                settings = web.getSettings()
                settings.setJavaScriptEnabled(True)
                settings.setDomStorageEnabled(True)
                settings.setDatabaseEnabled(True)
                settings.setLoadWithOverviewMode(True)
                settings.setUseWideViewPort(True)

                outer._cf_ua = str(settings.getUserAgentString() or '')
                client = WebViewClient()
                outer._cf_webview_client = client
                web.setWebViewClient(client)

                density = activity.getResources().getDisplayMetrics().density
                # 只保留验证所需的小型网页区域，避免站点首页把弹窗撑成近全屏。
                web.setLayoutParams(ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    int(180 * density + 0.5)
                ))

                state = {'done': False, 'ticks': 0, 'extracting': False, 'shown': False}
                # 先给 Cloudflare 自动挑战约 4 秒静默执行时间；需要人工交互时再显示。
                silent_ticks = 90
                dialog_ref = {'value': None}

                def finish(success):
                    if state['done']:
                        return
                    state['done'] = True
                    if success:
                        manager.flush()
                        try:
                            current_url = str(web.getUrl() or target_url)
                        except Exception:
                            current_url = target_url
                        outer._cf_final_url = current_url
                        cookie = (manager.getCookie(current_url)
                                  or manager.getCookie(target_url)
                                  or manager.getCookie(outer.host)
                                  or '')
                        outer._cf_cookie = str(cookie).strip()
                        outer._save_cf_session()
                        print('[MissAV] 已取得WebView真实HTML，自动返回壳端: %s | html=%s | cookie=%s' %
                              (current_url[:100], len(outer._cf_html), bool(cookie)))
                    try:
                        web.stopLoading()
                        web.destroy()
                    except Exception:
                        pass
                    dialog = dialog_ref['value']
                    if dialog is not None:
                        try:
                            dialog.dismiss()
                        except Exception:
                            pass
                    outer._cf_webview = None
                    outer._cf_dialog = None
                    outer._cf_listener = None
                    outer._cf_poll_task = None
                    outer._cf_value_callback = None
                    wait.set()

                def extract_html(force=False):
                    if state['done'] or state['extracting']:
                        return
                    state['extracting'] = True

                    class HtmlCallback(dynamic_proxy(ValueCallback)):
                        def onReceiveValue(self, value):
                            state['extracting'] = False
                            try:
                                raw = str(value or '')
                                html = json.loads(raw) if raw else ''
                                if not isinstance(html, str):
                                    html = str(html or '')
                                valid = (len(html) > 500
                                         and '<html' in html.lower()
                                         and not outer._is_cf_challenge(html))
                                if valid:
                                    outer._cf_html = html
                                    finish(True)
                                    return
                                if state['ticks'] >= silent_ticks:
                                    print('[MissAV] 后台静默过盾超时，不弹窗')
                                    finish(False)
                                if force:
                                    print('[MissAV] 当前仍是验证页，暂不关闭')
                            except Exception as e:
                                print('[MissAV] WebView HTML提取失败: %s' % e)

                    callback = HtmlCallback()
                    outer._cf_value_callback = callback
                    try:
                        web.evaluateJavascript(
                            '(function(){return document.documentElement.outerHTML;})()',
                            callback
                        )
                    except Exception as e:
                        state['extracting'] = False
                        print('[MissAV] evaluateJavascript失败: %s' % e)

                class Listener(dynamic_proxy(OnClick)):
                    def __init__(self, positive):
                        super().__init__()
                        self.positive = positive

                    def onClick(self, dialog, which):
                        if self.positive:
                            extract_html(True)
                        else:
                            finish(False)

                class Poll(dynamic_proxy(Runnable)):
                    def run(self):
                        if state['done']:
                            return
                        state['ticks'] += 1
                        # WebView 先在后台持续执行 JS 并抽取 DOM；自动挑战成功则始终不显示。
                        if state['ticks'] >= 2:
                            extract_html(False)
                        if not state['done'] and outer._handler is not None:
                            outer._handler.postDelayed(self, 300)

                positive = Listener(True)
                negative = Listener(False)
                poll = Poll()
                outer._cf_listener = (positive, negative)
                outer._cf_poll_task = poll

                builder = AlertDialog.Builder(activity)
                builder.setTitle('MissAV 验证（完成后自动关闭）')
                builder.setView(web)
                builder.setPositiveButton('完成', positive)
                builder.setNegativeButton('取消', negative)
                dialog = builder.create()
                dialog_ref['value'] = dialog
                dialog.setCanceledOnTouchOutside(False)

                def show_dialog():
                    if state['done'] or state['shown']:
                        return
                    state['shown'] = True
                    dialog.show()
                    try:
                        window = dialog.getWindow()
                        metrics = activity.getResources().getDisplayMetrics()
                        width = min(int(metrics.widthPixels * 0.82), int(380 * density + 0.5))
                        window.setLayout(width, ViewGroup.LayoutParams.WRAP_CONTENT)
                    except Exception as e:
                        print('[MissAV] 弹窗尺寸设置失败: %s' % e)
                    print('[MissAV] 后台自动验证未完成，需要人工验证')

                outer._cf_webview = web
                outer._cf_dialog = dialog
                # 在同一 WebView 环境静默加载；自动挑战成功则直接取 HTML，全程不显示。
                web.loadUrl(target_url)
                outer._handler.postDelayed(poll, 500)
            except Exception as e:
                print(f'[MissAV] 验证弹窗创建失败: {e}')
                wait.set()

        if not self._cf_run_ui(build):
            return ''
        if not wait.wait(45):
            print('[MissAV] 验证等待超时')
            def close_timeout():
                try:
                    if self._cf_dialog is not None:
                        self._cf_dialog.dismiss()
                    if self._cf_webview is not None:
                        self._cf_webview.stopLoading()
                        self._cf_webview.destroy()
                except Exception:
                    pass
                self._cf_dialog = None
                self._cf_webview = None
                self._cf_poll_task = None
            self._cf_run_ui(close_timeout)
        cookie = self._cf_cookie
        self._cf_wait = None
        if cookie:
            self.headers['Cookie'] = cookie
            if self._cf_ua:
                self.headers['User-Agent'] = self._cf_ua
            self._cf_cookie = cookie
            self._save_session()
        return self._cf_html


    def _meta(self, text, prop):
        if not text:
            return ""
        match = re.search(
            r'<meta[^>]+property="%s"[^>]+content="([^"]*)"'
            % re.escape(prop), text)
        if not match:
            match = re.search(
                r'<meta[^>]+content="([^"]*)"[^>]+property="%s"'
                % re.escape(prop), text)
        return match.group(1) if match else ""

    def _norm_ids(self, ids):
        if isinstance(ids, (list, tuple)):
            return str(ids[0]) if ids else ""
        if isinstance(ids, bytes):
            return ids.decode("utf-8", "ignore")
        return str(ids or "")

    def _norm_pg(self, pg):
        try:
            return max(1, int(pg))
        except (TypeError, ValueError):
            return 1


IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.avif')
VIDEO_EXT = ('.ts', '.m4s', '.mp4', '.aac', '.m4a', '.cmfv', '.cmfa', '.m4v')

# 重建时原样保留在头部的全局标签
_GLOBAL_TAGS = (
    '#EXTM3U', '#EXT-X-VERSION', '#EXT-X-TARGETDURATION', '#EXT-X-MEDIA-SEQUENCE',
    '#EXT-X-DISCONTINUITY-SEQUENCE', '#EXT-X-PLAYLIST-TYPE', '#EXT-X-INDEPENDENT-SEGMENTS',
    '#EXT-X-START', '#EXT-X-I-FRAMES-ONLY',
)


class M3U8AdFilter(object):
    """m3u8 广告分片过滤器。spider 只需提供 getProxyUrl() 与 fetch()。

    getProxyUrl() 必须来自宿主基类 BaseSpider，不要自己实现（见模块头禁令 1）。
    本类通过 _proxy_base() 向 spider 取它，取不到就退化为直接返回原始 URL
    （意味着分片不会被绝对化改写，根相对路径站点会播放失败）。
    """

    def __init__(self, spider=None, need_clean=True, ad_dirs=None, anchor_dirs=None,
                 min_coverage=0.30, long_factor=3.0, long_floor=25.0,
                 max_depth=2, logger=None):
        self.spider = spider
        self.need_clean = bool(need_clean)
        # 已知广告目录 / 已知正片目录（都可为空，留空则动态推导）
        self.ad_dirs = [self._norm_dir(d) for d in (ad_dirs or []) if d]
        self.anchor_dirs = [self._norm_dir(d) for d in (anchor_dirs or []) if d]
        self.min_coverage = float(min_coverage)   # 目录覆盖率门槛
        self.long_factor = float(long_factor)     # 长片判据倍数
        self.long_floor = float(long_floor)       # 长片判据秒数下限
        self.max_depth = int(max_depth)           # 主表/子表递归上限
        self.logger = logger

    # ================= 接入适配层 =================
    def _log(self, data):
        if self.logger:
            try:
                self.logger(data)
            except Exception:
                pass

    def _proxy_base(self):
        sp = self.spider
        if sp is None:
            return ''
        for name in ('getProxyUrl', 'get_proxy_url'):
            fn = getattr(sp, name, None)
            if callable(fn):
                try:
                    return str(fn() or '')
                except Exception:
                    return ''
        return ''

    def _fetch(self, url, timeout=20, referer=None):
        sp = self.spider
        if sp is None:
            return b''
        headers = {}
        for name in ('headers', '_headers'):
            h = getattr(sp, name, None)
            if isinstance(h, dict):
                headers.update(h)
                break
        if referer:
            headers.setdefault('Referer', referer)
            headers.setdefault('Origin', referer.split('/', 3)[0] + '//' + referer.split('/', 3)[2])
        fn = getattr(sp, 'fetch', None)
        if not callable(fn):
            return b''
        resp = None
        try:
            resp = fn(url, headers=headers, timeout=timeout)
        except Exception as e:
            # SSLError：部分 CDN 证书链不完整，宿主默认验证会失败。
            # 降级为不验证证书重试（先 requests，再 urllib），仅此异常类型触发。
            if type(e).__name__ == 'SSLError':
                try:
                    import requests as _rq
                    import urllib3 as _u3
                    _u3.disable_warnings()
                    resp = _rq.get(url, headers=headers, timeout=timeout, verify=False)
                except Exception:
                    resp = None
                if resp is None:
                    try:
                        import ssl as _ssl
                        import urllib.request as _ur
                        ctx = _ssl.create_default_context()
                        ctx.check_hostname = False
                        ctx.verify_mode = _ssl.CERT_NONE
                        _x = _ur.urlopen(_ur.Request(url, headers=headers), timeout=timeout, context=ctx)
                        _b = _x.read()

                        class _R(object):
                            pass

                        resp = _R()
                        resp.content = _b
                    except Exception:
                        return b''
            else:
                return b''
        if resp is None:
            return b''
        content = getattr(resp, 'content', None)
        if content is None:
            content = getattr(resp, 'text', None)
        if isinstance(content, str):
            content = content.encode('utf-8', 'ignore')
        return content or b''

    # ================= 工具 =================
    @staticmethod
    def _norm_dir(d):
        d = str(d or '').strip()
        if not d:
            return ''
        return d if d.endswith('/') else d + '/'

    @staticmethod
    def _path(url, source_url):
        u = url if url.startswith(('http://', 'https://')) else urljoin(source_url, url)
        return urlparse(u).path

    @staticmethod
    def _parse_duration(line):
        m = re.match(r'#EXTINF:\s*([\d.]+)', line or '')
        if not m:
            return None
        try:
            return float(m.group(1))
        except Exception:
            return None

    def proxy_url(self, url, depth=0):
        """生成代理地址。已编码字符不再二次编码，避免签名 URL 失效。"""
        u = str(url or '').strip().replace('\\/', '/')
        base = self._proxy_base()
        if not base:
            return u
        sep = '&' if '?' in base else '?'
        parts = []
        if 'do=py' not in base:
            parts.append('do=py')
        parts.append('url=' + quote(u, safe=''))
        if depth:
            parts.append('d=%d' % int(depth))
        return base + sep + '&'.join(parts)

    # ================= 取证（第 0 步）=================
    def probe(self, text, source_url):
        """不上代理也能先看清结构：返回证据 dict，据此决定 need_clean。"""
        lines = self._lines(text)
        evidence = {
            'segment_count': 0, 'is_multi_bitrate': False, 'is_fake_image_stream': False,
            'dirs': {}, 'key_uris': [], 'suspicious_ad_dirs': [], 'anchor_dirs': [],
            'dur_median': None, 'cue_segments': 0,
        }
        if any(l.startswith('#EXT-X-STREAM-INF') for l in lines):
            evidence['is_multi_bitrate'] = True
            evidence['sub_streams'] = [l for l in lines if not l.startswith('#') and '.m3u8' in l.lower()]
        pre, entries, _ = self._split(lines)
        evidence['segment_count'] = len(entries)
        if not entries:
            return evidence

        counter = self._dir_counter(entries, source_url)
        evidence['dirs'] = dict(sorted(counter.items(), key=lambda kv: -kv[1]))
        total = len(entries) or 1
        evidence['is_fake_image_stream'] = self._is_image_stream(entries, source_url)
        evidence['key_uris'] = [self._tag_uri(t) for t in pre + [x for e in entries for x in e['tags']]
                                if t.startswith(('#EXT-X-KEY', '#EXT-X-MAP')) and 'URI=' in t]
        evidence['cue_segments'] = sum(1 for e in entries if e.get('cue'))
        anchors, strength = self._resolve_anchors(entries, source_url, evidence['is_fake_image_stream'], pre)
        evidence['anchor_dirs'] = anchors
        evidence['anchor_strength'] = strength
        evidence['suspicious_ad_dirs'] = [d for d, c in counter.items()
                                          if d not in anchors and not any(d.startswith(a) for a in anchors)]
        durs = sorted(e['dur'] for e in entries
                      if e.get('dur') and any(self._path(e['url'], source_url).startswith(a) for a in anchors))
        evidence['dur_median'] = durs[len(durs) // 2] if durs else None
        evidence['need_clean'] = bool(evidence['suspicious_ad_dirs'] or evidence['is_fake_image_stream']
                                      or evidence['cue_segments'])
        return evidence

    @staticmethod
    def _tag_uri(tag):
        m = re.search(r'URI="([^"]+)"', tag or '')
        return m.group(1) if m else ''

    # ================= 解析 =================
    @staticmethod
    def _lines(text):
        return [l.strip() for l in str(text or '').replace('\r', '').split('\n') if l.strip()]

    def _split(self, lines):
        """拆成 (头部全局标签, 分片条目, 尾部标签)。

        关键点：分片之间出现的标签（KEY / MAP / DISCONTINUITY / CUE）属于**下一条**分片，
        不能丢到尾部，否则中途换 KEY 的流会整段解不开。
        """
        pre, entries, pending = [], [], []
        cur_inf, cur_tags = None, []
        cue_on = False
        seen_entry = False

        for line in lines:
            if line.startswith('#'):
                if line.startswith('#EXTINF'):
                    if cur_inf is not None:          # 缺媒体行的残条，丢弃
                        cur_inf, cur_tags = None, []
                    cur_inf = line
                    continue
                if cur_inf is not None:              # EXTINF 之后的标签归本条分片
                    cur_tags.append(line)
                elif seen_entry:                     # 分片之间的标签归下一条分片
                    pending.append(line)
                else:                                # 首个 EXTINF 之前：全局头
                    pre.append(line)
                if line.startswith('#EXT-X-CUE-OUT'):
                    cue_on = True
                elif line.startswith('#EXT-X-CUE-IN'):
                    cue_on = False
                continue

            # 媒体行
            if cur_inf is None:
                pre.append(line)                     # 少见的伪 m3u：无 EXTINF 的裸地址
                continue
            entries.append({'dur': self._parse_duration(cur_inf), 'inf': cur_inf,
                            'tags': pending + cur_tags, 'url': line, 'cue': cue_on})
            seen_entry = True
            pending, cur_inf, cur_tags = [], None, []

        trailer = pending + cur_tags
        # cue 标记过半时不可信，整体作废（防止把正片当广告区间）
        if entries:
            cue_n = sum(1 for e in entries if e['cue'])
            if cue_n * 2 >= len(entries):
                for e in entries:
                    e['cue'] = False
        return pre, entries, trailer

    def _dir_counter(self, entries, source_url):
        counter = {}
        for e in entries:
            d = posixpath.dirname(self._path(e['url'], source_url))
            if d and d != '/':
                d += '/'
                counter[d] = counter.get(d, 0) + 1
        return counter

    def _is_image_stream(self, entries, source_url):
        """强证据：有图片后缀分片且无视频后缀分片。不做域名特征猜测。"""
        has_video = has_image = False
        for e in entries:
            p = self._path(e['url'], source_url).lower()
            if p.endswith(VIDEO_EXT):
                has_video = True
            elif p.endswith(IMAGE_EXT):
                has_image = True
        return has_image and not has_video

    def _resolve_anchors(self, entries, source_url, is_img, pre=None):
        """返回 (锚点目录列表, 强度)。强度: config/key/dir/weak/none"""
        if self.anchor_dirs:
            return self.anchor_dirs, 'config'
        if not entries:
            return [], 'none'
        total = len(entries)
        counter = self._dir_counter(entries, source_url)
        if not counter:
            return [], 'none'

        # 强锚点：KEY / MAP 目录。多条 KEY 时取覆盖分片最多的那条，
        # 否则广告段自带的 KEY 目录会被误当成锚点（把广告一起放行）。
        key_dirs = []
        tags_all = list(pre or []) + [t for e in entries for t in e['tags']]
        for t in tags_all:
            if t.startswith(('#EXT-X-KEY', '#EXT-X-MAP')) and 'URI=' in t:
                kp = self._path(self._tag_uri(t), source_url)
                kd = posixpath.dirname(kp)
                if kd and kd != '/':
                    key_dirs.append(kd + '/')
        if key_dirs:
            best, best_n = None, 0
            for kd in sorted(set(key_dirs)):
                n = sum(1 for e in entries if self._path(e['url'], source_url).startswith(kd))
                if n > best_n:
                    best, best_n = kd, n
            if best:
                return [best], 'key'

        # 覆盖率锚点：以占比最高的目录为主锚点，
        # 同层数量不低于主目录一半的（分库正片）以及其子/父目录一并纳入。
        # 广告目录通常只占零头，不会进来；万一进来也是漏广告，不会误杀。
        top = max(counter.items(), key=lambda kv: kv[1])[0]
        topn = counter[top]
        anchors = [top]
        for d, c in counter.items():
            if d == top:
                continue
            if c * 2 > topn or d.startswith(top) or top.startswith(d):
                anchors.append(d)
        if anchors == [top] and topn * 2 < total:
            # 主目录都不到一半 -> 结构太散，退化为弱锚点
            return sorted(set(anchors)), 'weak'
        return sorted(set(anchors)), 'dir'

    # ================= 主入口 =================
    def clean(self, text, source_url, depth=0):
        lines = self._lines(text)
        if not lines:
            return '#EXTM3U\n'

        # 主表：子流改代理地址，音轨 / I-FRAME 的 URI 也要处理
        if any(l.startswith('#EXT-X-STREAM-INF') for l in lines):
            return self._rewrite_master(lines, source_url, depth)

        pre, entries, trailer = self._split(lines)
        if not entries:
            return '\n'.join(self._rewrite_tag(l, source_url) for l in lines) + '\n'

        is_img = self._is_image_stream(entries, source_url)
        anchors, strength = self._resolve_anchors(entries, source_url, is_img, pre)
        check = {'url': lambda u: self._path(u, source_url)}
        ctx = {'ad_dirs': self.ad_dirs, 'anchors': anchors, 'median': None,
               'path': check['url']}

        # 时长基线：只统计锚点内分片
        durs = sorted(e['dur'] for e in entries
                      if e.get('dur') and (not anchors or any(check['url'](e['url']).startswith(a) for a in anchors)))
        ctx['median'] = durs[len(durs) // 2] if durs else None

        last_idx = len(entries) - 1
        reasons, kept = {}, []
        for i, e in enumerate(entries):
            r = self._decide(e, ctx, i == last_idx)
            if r:
                reasons[r] = reasons.get(r, 0) + 1
            else:
                kept.append(e)

        removed = len(entries) - len(kept)

        # 误杀保护：一条不留、或滤掉一半以上 -> 整体回退
        if removed:
            suspicious = (not kept) or (removed * 2 >= len(entries))
            if suspicious:
                self._log({'stage': 'clean', 'fallback': 'no_filter', 'removed': removed,
                           'kept': len(kept), 'anchor': anchors, 'strength': strength,
                           'reasons': reasons})
                return '\n'.join(self._rewrite_tag(l, source_url) for l in lines) + '\n'
            self._log({'stage': 'clean', 'removed': removed, 'kept': len(kept),
                       'anchor': anchors, 'strength': strength, 'image': is_img,
                       'reasons': reasons})

        out = [t for t in pre if t.split(':')[0] in _GLOBAL_TAGS]
        if not out or out[0] != '#EXTM3U':
            out.insert(0, '#EXTM3U')

        cur_key, cur_map = self._initial_state(pre)
        emit_key, emit_map = None, None
        for e in entries:
            k, m = self._scan_state(e['tags'])
            if k is not None:
                cur_key = k
            if m is not None:
                cur_map = m
            if e not in kept:
                continue                                  # 状态照样更新，只是不输出
            if cur_key and cur_key != emit_key:
                out.extend(self._rewrite_tag(t, source_url) for t in cur_key)
                emit_key = cur_key
            if cur_map and cur_map != emit_map:
                out.append(self._rewrite_tag(cur_map, source_url))
                emit_map = cur_map
            out.append(e['inf'])
            out.extend(self._rewrite_tag(t, source_url) for t in e['tags']
                       if not t.startswith(('#EXT-X-KEY', '#EXT-X-MAP',
                                            '#EXT-X-CUE-', '#EXT-X-SCTE35')))
            out.append(e['url'] if e['url'].startswith(('http://', 'https://'))
                       else urljoin(source_url, e['url']))

        for t in trailer:
            if t.startswith(_GLOBAL_TAGS):
                out.append(self._rewrite_tag(t, source_url))
        if not any(t.startswith('#EXT-X-ENDLIST') for t in out) and any(
                t.startswith('#EXT-X-ENDLIST') for t in lines):
            out.append('#EXT-X-ENDLIST')

        return '\n'.join(self._dedup(out)) + '\n'

    def _decide(self, e, ctx, is_last):
        if e.get('cue'):
            return 'cue'
        p = ctx['path'](e['url'])
        if self.ad_dirs and any(p.startswith(d) for d in self.ad_dirs):
            return 'ad_dir'
        if ctx['anchors'] and not any(p.startswith(a) for a in ctx['anchors']):
            return 'off_anchor'
        dur, median = e.get('dur'), ctx.get('median')
        if median and dur is not None and not is_last:
            if dur > max(median * self.long_factor, self.long_floor):
                return 'long'
            if dur < min(2.0, median * 0.25):
                return 'short'
        return None

    @staticmethod
    def _scan_state(tags):
        key, mp = None, None
        for t in tags:
            if t.startswith('#EXT-X-KEY'):
                if key is None:
                    key = [t]
                else:
                    key.append(t)
            elif t.startswith('#EXT-X-MAP'):
                mp = t
        return key, mp

    @staticmethod
    def _initial_state(pre):
        key_lines, mp = [], None
        for t in pre:
            if t.startswith('#EXT-X-KEY'):
                if not key_lines or not key_lines[-1].startswith('#EXT-X-KEY'):
                    key_lines = [t]
                else:
                    key_lines.append(t)
            elif t.startswith('#EXT-X-MAP'):
                mp = t
        return (key_lines or None), mp

    def _rewrite_master(self, lines, source_url, depth):
        out = []
        for line in lines:
            if line.startswith('#'):
                if 'URI="' in line:
                    def repl(m):
                        uri = m.group(1)
                        full = uri if uri.startswith(('http://', 'https://')) else urljoin(source_url, uri)
                        if '.m3u8' in full.lower() and depth < self.max_depth:
                            return 'URI="' + self.proxy_url(full, depth + 1) + '"'
                        return 'URI="' + full + '"'
                    line = re.sub(r'URI="([^"]+)"', repl, line)
                out.append(line)
                continue
            child = line if line.startswith(('http://', 'https://')) else urljoin(source_url, line)
            if '.m3u8' in child.lower() and depth < self.max_depth:
                out.append(self.proxy_url(child, depth + 1))
            else:
                out.append(child)
        return '\n'.join(out) + '\n'

    def _rewrite_tag(self, line, source_url):
        if 'URI="' in line:
            def repl(m):
                uri = m.group(1)
                if uri.startswith(('http://', 'https://')):
                    return 'URI="' + uri + '"'
                return 'URI="' + urljoin(source_url, uri) + '"'
            return re.sub(r'URI="([^"]+)"', repl, line)
        if line and not line.startswith('#'):
            return line if line.startswith(('http://', 'https://')) else urljoin(source_url, line)
        return line

    @staticmethod
    def _dedup(lines):
        """清孤立噪声：连续 DISCONTINUITY、METHOD=NONE、断层 PDT。"""
        noise = ('#EXT-X-DISCONTINUITY', '#EXT-X-KEY:METHOD=NONE')
        out = []
        for i, line in enumerate(lines):
            if line in noise:
                prev = out[-1] if out else ''
                nxt = lines[i + 1] if i + 1 < len(lines) else ''
                if prev in noise or not nxt or nxt.startswith('#EXT-X-ENDLIST'):
                    continue
            out.append(line)
        while len(out) > 1 and out[-1] in noise:
            out.pop()
        return out

    # ================= localProxy =================
    def local_proxy(self, param):
        try:
            target, depth = self._parse_param(param)
            if not target or not re.match(r'^https?://', target, re.I):
                return [400, 'text/plain', 'invalid url']
            content = self._fetch(target, timeout=20)
            if not content:
                # 二次尝试：带 Referer 再拉一次（不少 CDN 首次裸拉 403）
                p = urlparse(target)
                content = self._fetch(target, timeout=20, referer=p.scheme + '://' + p.netloc + '/')
            if not content:
                return [502, 'text/plain', 'fetch failed']
            head = content[:1024].lstrip(b'\xef\xbb\xbf').lstrip()
            if not head.startswith(b'#EXTM3U'):
                # 不是 m3u8（key / 分片等）原样透传，不碰内容
                return [200, 'application/octet-stream', content]
            text = content.decode('utf-8', 'ignore')
            return [200, 'application/vnd.apple.mpegurl', self.clean(text, target, depth).encode('utf-8')]
        except Exception as e:
            self._log({'stage': 'localProxy', 'error': type(e).__name__})
            return [500, 'text/plain', 'proxy error']

    @staticmethod
    def _parse_param(param):
        raw = {}
        if isinstance(param, dict):
            raw = dict(param)
        else:
            s = str(param or '').lstrip('?')
            for kv in s.split('&'):
                if '=' in kv:
                    k, v = kv.split('=', 1)
                    raw[k] = v
        target = raw.get('url') or raw.get('source') or ''
        if isinstance(target, str) and '%' in target:
            target = unquote(target)             # 只解一次
        depth = 0
        try:
            depth = int(raw.get('d') or 0)
        except Exception:
            depth = 0
        return target, depth
