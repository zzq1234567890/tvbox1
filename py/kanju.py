# coding=utf-8
# !/usr/bin/python
import sys
sys.path.append('..')
from base.spider import Spider
import json
import time
import urllib.parse
import re

class Spider(Spider):
    """
    针对 kanju72.com（看剧AI）的爬虫模板。
    注意：该站点目前为 SPA 应用，以下代码基于苹果CMS通用结构编写，
    实际使用时需要根据真实 API 接口或服务端渲染的页面结构进行调整。
    """

    def getName(self):
        return "看剧AI"

    def init(self, extend=""):
        self.host = "https://kanju72.com"
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Referer': self.host,
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-User': '?1',
            'Upgrade-Insecure-Requests': '1'
        }
        self.log(f"看剧AI爬虫初始化完成，主站: {self.host}")

    def isVideoFormat(self, url):
        pass

    def manualVideoCheck(self):
        pass

    # ========== 首页与分类 ==========

    def homeContent(self, filter):
        result = {}
        # 假设的分类，实际应从首页或 API 动态获取
        classes = [
            {'type_id': '1', 'type_name': '电影'},
            {'type_id': '2', 'type_name': '电视剧'},
            {'type_id': '3', 'type_name': '综艺'},
            {'type_id': '4', 'type_name': '动漫'},
        ]
        result['class'] = classes
        result['filters'] = self._get_filters()

        try:
            # 尝试访问一个可能存在服务端渲染的分类页面，例如 /index.php/vod/type/id/1.html
            # 如果站点完全是 SPA，这里可能无法获取到数据
            url = f"{self.host}/index.php/vod/type/id/1.html"
            rsp = self.fetch(url, headers=self.headers)
            doc = self.html(rsp.text)
            videos = self._get_videos(doc, limit=50)
            result['list'] = videos
        except Exception as e:
            self.log(f"首页获取出错: {str(e)}")
            result['list'] = []
        return result

    def homeVideoContent(self):
        return {
            'class': [
                {'type_id': '1', 'type_name': '电影'},
                {'type_id': '2', 'type_name': '电视剧'},
                {'type_id': '3', 'type_name': '综艺'},
                {'type_id': '4', 'type_name': '动漫'},
            ],
            'filters': self._get_filters()
        }

    def categoryContent(self, tid, pg, filter, extend):
        try:
            if filter and isinstance(filter, dict):
                if not extend:
                    extend = {}
                extend.update(filter)

            # 苹果CMS 常见分类页 URL 模式
            url = f"{self.host}/index.php/vod/type/id/{tid}/page/{pg}.html"
            self.log(f"访问分类URL: {url}")
            rsp = self.fetch(url, headers=self.headers)
            doc = self.html(rsp.text)
            videos = self._get_videos(doc, limit=20)
            return {
                'list': videos,
                'page': int(pg),
                'pagecount': 999,
                'limit': 20,
                'total': 19980
            }
        except Exception as e:
            self.log(f"分类内容获取出错: {str(e)}")
            return {'list': []}

    def searchContent(self, key, quick, pg="1"):
        try:
            # 苹果CMS 常见搜索 URL 模式
            search_url = f"{self.host}/index.php/vod/search/wd/{urllib.parse.quote(key)}/page/{pg}.html"
            self.log(f"搜索URL: {search_url}")
            rsp = self.fetch(search_url, headers=self.headers)
            doc = self.html(rsp.text)
            videos = self._get_videos(doc, limit=50)  # 搜索页直接使用列表提取，假设结构一致
            return {'list': videos}
        except Exception as e:
            self.log(f"搜索出错: {str(e)}")
            return {'list': []}

    # ========== 详情与播放 ==========

    def detailContent(self, ids):
        try:
            vid = ids[0]
            # 苹果CMS 常见详情页 URL 模式
            detail_url = f"{self.host}/index.php/vod/detail/id/{vid}.html"
            rsp = self.fetch(detail_url, headers=self.headers)
            doc = self.html(rsp.text)
            video_info = self._get_detail(doc, vid)
            return {'list': [video_info]} if video_info else {'list': []}
        except Exception as e:
            self.log(f"详情获取出错: {str(e)}")
            return {'list': []}

    def playerContent(self, flag, id, vipFlags):
        try:
            self.log(f"获取播放链接: flag={flag}, id={id}")
            # 苹果CMS 常见播放页 URL 模式
            play_url = f"{self.host}/index.php/vod/play/id/{id}/sid/1/nid/1.html"
            play_headers = self.headers.copy()
            play_headers.update({
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                'Accept-Encoding': 'identity',
            })
            rsp = self.fetch(play_url, headers=play_headers)
            html = rsp.text if rsp.encoding else rsp.content.decode('utf-8', errors='ignore')
            real_url = self._extract_real_video_url(html, play_url)

            if real_url and any(ext in real_url.lower() for ext in ['.m3u8', '.mp4', '.flv']):
                return {'parse': 0, 'playUrl': '', 'url': real_url}
            elif real_url and real_url.startswith('http'):
                return {'parse': 1, 'playUrl': '', 'url': real_url}
            else:
                return {'parse': 1, 'playUrl': '', 'url': play_url}
        except Exception as e:
            self.log(f"播放链接获取出错: {str(e)}")
            return {'parse': 1, 'playUrl': '', 'url': ''}

    # ========== 内部辅助方法（基于通用结构） ==========

    def _get_filters(self):
        # 通用筛选配置，实际应根据站点支持的参数调整
        return {
            '1': [
                {'key': 'area', 'name': '地区', 'value': [{'n': '全部', 'v': ''}, {'n': '大陆', 'v': '大陆'}, {'n': '香港', 'v': '香港'}, {'n': '台湾', 'v': '台湾'}, {'n': '美国', 'v': '美国'}, {'n': '韩国', 'v': '韩国'}, {'n': '日本', 'v': '日本'}]},
                {'key': 'year', 'name': '年份', 'value': [{'n': '全部', 'v': ''}, {'n': '2025', 'v': '2025'}, {'n': '2024', 'v': '2024'}, {'n': '2023', 'v': '2023'}]},
            ],
            '2': [
                {'key': 'area', 'name': '地区', 'value': [{'n': '全部', 'v': ''}, {'n': '大陆', 'v': '大陆'}, {'n': '韩国', 'v': '韩国'}, {'n': '日本', 'v': '日本'}]},
                {'key': 'year', 'name': '年份', 'value': [{'n': '全部', 'v': ''}, {'n': '2025', 'v': '2025'}, {'n': '2024', 'v': '2024'}]},
            ],
        }

    def _get_videos(self, doc, limit=None):
        """尝试多种常见的苹果CMS列表选择器"""
        videos = []
        seen_ids = set()
        # 常见列表选择器
        selectors = [
            '//div[contains(@class,"module-list")]//li',
            '//div[contains(@class,"vodlist")]//li',
            '//ul[contains(@class,"stui-vodlist")]//li',
            '//div[contains(@class,"video-list")]//a',
        ]
        for selector in selectors:
            elements = doc.xpath(selector)
            if elements:
                for elem in elements:
                    video = self._extract_video(elem)
                    if video and video['vod_id'] not in seen_ids:
                        videos.append(video)
                        seen_ids.add(video['vod_id'])
                if videos:
                    break
        return videos[:limit] if limit and videos else videos

    def _extract_video(self, element):
        try:
            # 链接与 ID：苹果CMS 常见链接格式 /vod/detail/id/xxx.html 或 /vod/xxx.html
            links = element.xpath('.//a[contains(@href,"/vod/")]/@href')
            if not links:
                links = element.xpath('.//a[contains(@href,"/detail/")]/@href')
            if not links:
                return None
            link = links[0]
            if link.startswith('/'):
                link = self.host + link

            vod_id = self.regStr(r'/id/(\d+)', link)
            if not vod_id:
                vod_id = self.regStr(r'/(\d+)\.html', link)
            if not vod_id:
                return None

            # 标题
            title = ''
            for sel in ['.//h4/a/text()', './/h3/a/text()', './/a/@title', './/a/text()']:
                texts = element.xpath(sel)
                for t in texts:
                    if t and t.strip() and len(t.strip()) > 1:
                        title = t.strip()
                        break
                if title:
                    break
            if not title:
                return None

            # 图片
            pic = ''
            for sel in ['.//img/@data-original', './/img/@data-src', './/img/@src']:
                pics = element.xpath(sel)
                for p in pics:
                    if p and not p.endswith('blank.gif') and 'base64' not in p:
                        if p.startswith('//'):
                            pic = 'https:' + p
                        elif p.startswith('/'):
                            pic = self.host + p
                        elif p.startswith('http'):
                            pic = p
                        break
                if pic:
                    break

            # 备注
            remarks = ''
            for sel in ['.//span[contains(@class,"pic-text")]/text()', './/span[contains(@class,"remarks")]/text()']:
                texts = element.xpath(sel)
                for t in texts:
                    if t and t.strip():
                        remarks = t.strip()
                        break
                if remarks:
                    break

            return {
                'vod_id': vod_id,
                'vod_name': title,
                'vod_pic': pic,
                'vod_remarks': remarks,
                'vod_year': ''
            }
        except Exception as e:
            self.log(f"提取视频信息出错: {str(e)}")
            return None

    def _get_detail(self, doc, vid):
        try:
            title = self._get_text(doc, ['//h1/text()', '//title/text()'])
            pic = self._get_text(doc, ['//div[contains(@class,"pic")]//img/@src', '//img[contains(@class,"poster")]/@src'])
            if pic and pic.startswith('/'):
                pic = self.host + pic

            desc = self._get_text(doc, ['//div[contains(@class,"content")]//text()', '//div[contains(@class,"desc")]//text()'])
            actor = self._get_text(doc, ['//span[contains(text(),"主演")]/following-sibling::*/text()'])
            director = self._get_text(doc, ['//span[contains(text(),"导演")]/following-sibling::*/text()'])

            play_from = []
            play_urls = []
            # 常见播放源容器
            source_elements = doc.xpath('//div[contains(@class,"playlist")]//ul')
            if not source_elements:
                source_elements = doc.xpath('//div[contains(@class,"play")]//ul')
            for i, source_elem in enumerate(source_elements):
                source_name = f"线路{i+1}"
                episodes = []
                for ep_link in source_elem.xpath('.//a'):
                    ep_title = ep_link.xpath('./text()')
                    ep_href = ep_link.xpath('./@href')
                    if ep_title and ep_href:
                        ep_title = ep_title[0].strip()
                        ep_href = ep_href[0]
                        # 提取播放 ID
                        play_id = self.regStr(r'/id/(\d+)/sid/\d+/nid/\d+', ep_href)
                        if not play_id:
                            play_id = self.regStr(r'/play/(\d+)', ep_href)
                        if play_id:
                            episodes.append(f"{ep_title}${play_id}")
                if episodes:
                    play_from.append(source_name)
                    play_urls.append('#'.join(episodes))

            return {
                'vod_id': vid,
                'vod_name': title,
                'vod_pic': pic,
                'type_name': '',
                'vod_year': '',
                'vod_area': '',
                'vod_remarks': '',
                'vod_actor': actor,
                'vod_director': director,
                'vod_content': desc,
                'vod_play_from': '$$$'.join(play_from),
                'vod_play_url': '$$$'.join(play_urls)
            }
        except Exception as e:
            self.log(f"获取详情出错: {str(e)}")
            return None

    def _get_text(self, doc, selectors):
        for selector in selectors:
            texts = doc.xpath(selector)
            for text in texts:
                if text and text.strip():
                    return text.strip()
        return ''

    def _extract_real_video_url(self, html, play_page_url):
        """通用的 m3u8/mp4 链接提取器"""
        try:
            # 1. 直接搜索视频文件链接
            patterns = [
                r'https?://[^"\'\s]+\.m3u8[^"\'\s]*',
                r'https?://[^"\'\s]+\.mp4[^"\'\s]*',
            ]
            for pattern in patterns:
                matches = re.findall(pattern, html, re.IGNORECASE)
                for match in matches:
                    if not any(skip in match.lower() for skip in ['blank.gif', 'logo', 'thumb']):
                        return match

            # 2. 查找 iframe 并递归获取（简单实现）
            iframe_pattern = r'<iframe[^>]+src="([^"]+)"'
            iframe_matches = re.findall(iframe_pattern, html, re.IGNORECASE)
            for iframe_src in iframe_matches[:1]:  # 只尝试第一个 iframe，避免深度过大
                if iframe_src.startswith('//'):
                    iframe_url = 'https:' + iframe_src
                elif iframe_src.startswith('/'):
                    iframe_url = self.host + iframe_src
                else:
                    iframe_url = iframe_src
                try:
                    iframe_rsp = self.fetch(iframe_url, headers=self.headers)
                    iframe_html = iframe_rsp.text
                    # 在 iframe 中再次搜索
                    for pattern in patterns:
                        matches = re.findall(pattern, iframe_html, re.IGNORECASE)
                        for match in matches:
                            if not any(skip in match.lower() for skip in ['blank.gif', 'logo', 'thumb']):
                                return match
                except:
                    pass

            return ''
        except Exception as e:
            self.log(f"提取真实视频链接出错: {str(e)}")
            return ''