#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
央视频直播源 TVBox 爬虫（直播为主，兼容回看）
依赖同目录 yangshipin-1.py（核心：JCE 25312 + liveinfo）

配置示例（site 或 live 均可）:
{
  "key": "py_ysp",
  "name": "央视频",
  "type": 3,
  "api": "./py/live_ysp.py",
  "ext": {}
}
"""
import os
import sys
import time
import importlib.util

try:
    from base.spider import Spider as _SpiderBase
except ImportError:
    class _SpiderBase(object):
        pass


def _load_core():
    """加载核心模块 yangshipin-1.py（含连字符，需用 importlib）"""
    candidates = []
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        candidates.append(os.path.join(base, 'yangshipin-1.py'))
        candidates.append(os.path.join(base, 'ysp_core.py'))
    except Exception:
        pass
    cwd = os.getcwd()
    for sub in ('py', ''):
        candidates.append(os.path.join(cwd, sub, 'yangshipin-1.py'))
        candidates.append(os.path.join(cwd, sub, 'ysp_core.py'))
    for path in candidates:
        if os.path.isfile(path):
            try:
                spec = importlib.util.spec_from_file_location('_ysp_core', path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception as e:
                try:
                    sys.stderr.write('[live_ysp] load %s failed: %s\n' % (path, e))
                except Exception:
                    pass
    raise RuntimeError('无法加载核心模块 yangshipin-1.py / ysp_core.py，请确认文件存在')


# ====================================================================== 频道表
# 结构: (频道key, 显示名, sid, pid, defn)
CHANNELS = [
    ('cctv1',  'CCTV-1 综合',       '2024078201', '600001859', 'fhd'),
    ('cctv2',  'CCTV-2 财经',       '2024075401', '600001800', 'fhd'),
    ('cctv3',  'CCTV-3 综艺',       '2024068501', '600001801', 'fhd'),
    ('cctv4',  'CCTV-4 中文国际',   '2029797101', '600001814', 'fhd'),
    ('cctv6',  'CCTV-6 电影',       '2013693901', '600108442', 'fhd'),
    ('cctv7',  'CCTV-7 国防军事',   '2024072001', '600004092', 'fhd'),
    ('cctv8',  'CCTV-8 电视剧',     '2029793001', '600001803', 'fhd'),
    ('cctv9',  'CCTV-9 纪录',       '2024078601', '600004078', 'fhd'),
    ('cctv10', 'CCTV-10 科教',      '2024078701', '600001805', 'fhd'),
    ('cctv11', 'CCTV-11 戏曲',      '2027248701', '600001806', 'fhd'),
    ('cctv12', 'CCTV-12 社会与法',  '2027248801', '600001807', 'fhd'),
    ('cctv13', 'CCTV-13 新闻',      '2029797201', '600001811', 'fhd'),
    ('cctv14', 'CCTV-14 少儿',      '2027248901', '600001809', 'fhd'),
    ('cctv15', 'CCTV-15 音乐',      '2027249001', '600001815', 'fhd'),
    ('cctv16', 'CCTV-16 奥林匹克',  '2027249101', '600098637', 'fhd'),
    ('cctv17', 'CCTV-17 农业农村',  '2027249401', '600001810', 'fhd'),
    ('cctv164k', 'CCTV-16 4K',      '2027249301', '600099502', 'auto'),
    ('cctv4k',   'CCTV-4K',         '2029810301', '600002264', 'auto'),
    ('cctv8k',   'CCTV-8K',         '2026774101', '600156816', 'auto'),
    ('cgtn',          'CGTN',              '2024181701', '600014550', 'fhd'),
    ('cgtnfayu',      'CGTN 法语',         '2024181801', '600084704', 'fhd'),
    ('cgtneyu',       'CGTN 俄语',         '2024181901', '600084758', 'fhd'),
    ('cgtnalaboyu',   'CGTN 阿拉伯语',     '2024182001', '600084782', 'fhd'),
    ('cgtnxibanyayu', 'CGTN 西班牙语',     '2024182101', '600084744', 'fhd'),
    ('cgtnwaiyujilu', 'CGTN 外语纪录',     '2024182301', '600084781', 'fhd'),
    ('cctvfengyunjuchang', 'CCTV 风云剧场', '2025637103', '600099658', 'shd'),
    ('cctvdiyijuchang',    'CCTV 第一剧场', '2026874203', '600099655', 'shd'),
    ('cctvhuaijiujuchang', 'CCTV 怀旧剧场', '2026874303', '600099620', 'shd'),
    ('beijingws',     '北京卫视',   '2024052703', '600002309', 'fhd'),
    ('jiangsuws',     '江苏卫视',   '2024171103', '600002521', 'fhd'),
    ('dongfangws',    '东方卫视',   '2024054503', '600002483', 'fhd'),
    ('zhejiangws',    '浙江卫视',   '2024054703', '600002520', 'fhd'),
    ('hunanws',       '湖南卫视',   '2024054803', '600002475', 'fhd'),
    ('hubeiws',       '湖北卫视',   '2024171203', '600002508', 'fhd'),
    ('guangdongws',   '广东卫视',   '2024060903', '600002485', 'fhd'),
    ('guangxiws',     '广西卫视',   '2024060703', '600002509', 'fhd'),
    ('heilongjiangws','黑龙江卫视', '2029797003', '600002498', 'fhd'),
    ('hainanws',      '海南卫视',   '2024055603', '600002506', 'fhd'),
    ('chongqingws',   '重庆卫视',   '2024061103', '600002531', 'fhd'),
    ('shenzhenws',    '深圳卫视',   '2024061303', '600002481', 'fhd'),
    ('sichuanws',     '四川卫视',   '2024061403', '600002516', 'fhd'),
    ('henanws',       '河南卫视',   '2029797303', '600002525', 'fhd'),
    ('fujiandongnanws','东南卫视',  '2024061503', '600002484', 'fhd'),
    ('guizhouws',     '贵州卫视',   '2024061603', '600002490', 'fhd'),
    ('jiangxiws',     '江西卫视',   '2024061703', '600002503', 'fhd'),
    ('liaoningws',    '辽宁卫视',   '2024171303', '600002505', 'fhd'),
    ('anhuiws',       '安徽卫视',   '2024171403', '600002532', 'fhd'),
    ('hebeiws',       '河北卫视',   '2024171503', '600002493', 'fhd'),
    ('shandongws',    '山东卫视',   '2029787903', '600002513', 'fhd'),
    ('tianjinws',     '天津卫视',   '2019927003', '600152137', 'fhd'),
    ('jilinws',       '吉林卫视',   '2025561503', '600190405', 'fhd'),
    ('shannxiws',     '陕西卫视',   '2029795103', '600190400', 'fhd'),
    ('ningxiaws',     '宁夏卫视',   '2025608503', '600190737', 'fhd'),
    ('neimengguws',   '内蒙古卫视', '2025561203', '600190401', 'fhd'),
    ('yunnanws',      '云南卫视',   '2025561303', '600190402', 'fhd'),
    ('shanxiws',      '山西卫视',   '2025560803', '600190407', 'fhd'),
    ('qinghaiws',     '青海卫视',   '2025559103', '600190406', 'fhd'),
    ('xizangws',      '西藏卫视',   '2025558003', '600190403', 'fhd'),
    ('xinjiangws',    '新疆卫视',   '2019927403', '600152138', 'fhd'),
    ('cetv1',         'CETV-1',     '2022823801', '600171827', 'fhd'),
    ('guoxuepd',      '国学频道',   '2029360403', '600213139', 'fhd'),
]
CH_MAP = {c[0]: c for c in CHANNELS}


def _group(key):
    if key.startswith('cctv'):
        return 'cctv'
    if key.startswith('cgtn'):
        return 'cgtn'
    if key.endswith('ws'):
        return 'ws'
    return 'other'


class Spider(_SpiderBase):
    def init(self, extend=''):
        self.extend = extend or {}
        self.core = _load_core()

    # ---- 首页分类 ----
    def homeContent(self, filter):
        return {
            'class': [
                {'type_id': 'cctv',  'type_name': '央视'},
                {'type_id': 'ws',    'type_name': '卫视'},
                {'type_id': 'cgtn',  'type_name': 'CGTN'},
                {'type_id': 'other', 'type_name': '其他'},
            ],
        }

    # ---- 分类内容 ----
    def categoryContent(self, tid, pg, filter, extend):
        items = []
        for key, name, sid, pid, defn in CHANNELS:
            if _group(key) != tid:
                continue
            items.append({
                'vod_id': key,
                'vod_name': name,
                'vod_pic': '',
                'vod_remarks': '4K' if defn == 'auto' else 'HD',
                'vod_tag': 'file',
            })
        return {
            'list': items,
            'page': 1,
            'pagecount': 1,
            'limit': len(items) or 1,
            'total': len(items),
        }

    # ---- 详情：直播 + 多档回看 ----
    def detailContent(self, ids):
        key = ids[0] if ids else ''
        if '|' in key:
            key = key.split('|')[-1]
        c = CH_MAP.get(key)
        if not c:
            return {'list': []}
        _, name, sid, pid, defn = c
        plays = [
            '直播$live|%s' % key,
            '回看1小时$ts|%s|3600' % key,
            '回看6小时$ts|%s|21600' % key,
            '回看24小时$ts|%s|86400' % key,
            '回看7天$ts|%s|604800' % key,
        ]
        return {
            'list': [{
                'vod_id': key,
                'vod_name': name,
                'vod_pic': '',
                'vod_play_from': '央视频',
                'vod_play_url': '#'.join(plays),
            }]
        }

    # ---- 播放 ----
    def playerContent(self, flag, id, vipFlags):
        try:
            parts = id.split('|')
            if len(parts) < 2:
                return {'parse': 0, 'playUrl': '', 'url': '', 'msg': '无效播放 id'}
            mode = parts[0]
            key = parts[1]
            c = CH_MAP.get(key)
            if not c:
                return {'parse': 0, 'playUrl': '', 'url': '', 'msg': '未知频道: %s' % key}
            _, name, sid, pid, defn = c

            if mode == 'live':
                # 直播：走 liveinfo（bk_playurls），绝不走 JCE
                urls = self.core.bk_playurls(sid, pid, defn)
                url = urls[0] if urls else ''
                return {
                    'parse': 0,
                    'playUrl': '',
                    'url': url,
                    'header': {
                        'User-Agent': 'qqlive',
                        'Referer': 'https://live.cctv.cn/',
                    },
                }

            if mode == 'ts':
                # 回看：走 JCE 25312，注意参数顺序 pid, sid
                seconds = int(parts[2]) if len(parts) > 2 else 3600
                end = int(time.time())
                start = end - seconds
                stream = 'fhd' if defn == 'auto' else defn
                url = self.core.jce_timeshift_url(pid, sid, start, end, stream)
                return {
                    'parse': 0,
                    'playUrl': '',
                    'url': url,
                    'header': {
                        'User-Agent': 'qqlive',
                        'Referer': 'https://live.cctv.cn/',
                    },
                }
        except Exception as e:
            try:
                self.core._log('playerContent err: %s' % e)
            except Exception:
                pass
            return {'parse': 0, 'playUrl': '', 'url': '', 'msg': str(e)}
        return {'parse': 0, 'playUrl': '', 'url': ''}

    # ---- 搜索 ----
    def searchContent(self, key, quick, pg=1):
        kw = (key or '').strip().lower()
        items = []
        for ch_key, name, sid, pid, defn in CHANNELS:
            if kw in name.lower() or kw in ch_key.lower():
                items.append({
                    'vod_id': ch_key,
                    'vod_name': name,
                    'vod_pic': '',
                    'vod_remarks': '4K' if defn == 'auto' else 'HD',
                })
        return {
            'list': items,
            'page': 1,
            'pagecount': 1,
            'limit': len(items) or 1,
            'total': len(items),
        }

    # ---- 转发 localProxy 到核心 ----
    def localProxy(self, params):
        if hasattr(self.core, 'localProxy'):
            try:
                return self.core.localProxy(params)
            except Exception as e:
                try:
                    self.core._log('localProxy err: %s' % e)
                except Exception:
                    pass
                return [500, 'text/plain; charset=utf-8', 'proxy error: %s' % e]
        return [404, 'text/plain; charset=utf-8', 'localProxy 未实现']