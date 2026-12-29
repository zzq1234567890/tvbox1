# -*- coding: utf-8 -*-
"""
央视频（点播+直播，按 yspios.php 修復）
- 直播只走 liveinfo.ysp.cctv.cn（EVENT 直播流）；JCE 25312 只用於顯式回看，
  它回的是固定區間 VOD 切片，絕不能當直播源（會播成回看）
- 參數/appVer/spvcode 按 defn 動態生成（4K/8K defn=auto）；guid 持久化；
  伺服器 Date 校時重試；播單驗證（2xx 且 #EXTM3U）後才快取（180s），
  快取鑑權過期自動作廢重取（最多 2 次）；localProxy 回固定絕對地址的 m3u8
"""

import sys
import os
import time
import json
import random
import struct
import binascii
import hashlib
import base64
import ssl
import re
import urllib.request
import urllib.error
import tempfile
import gzip
from email.utils import parsedate_to_datetime
from datetime import datetime
from urllib.parse import urlparse, urljoin, urlencode

# ========== 日志 ==========
LOG_FILE = '/sdcard/Download/cctv.log'
def log(msg):
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(f'{datetime.now().strftime("%Y-%m-%d %H:%M:%S")} {msg}\n')
    except:
        pass
    print(f'[CCTV] {msg}')

# ========== 导入 BaseSpider ==========
try:
    from base.spider import Spider as BaseSpider
    log("成功导入 BaseSpider")
except Exception as e:
    log(f"导入 BaseSpider 失败: {e}")
    class BaseSpider:
        def getProxyUrl(self):
            return "http://127.0.0.1:9978/proxy?do=py&"
        def init(self, extend): pass
        def getName(self): return "CCTV"
        def liveContent(self, url): return ""
        def localProxy(self, params): return []
        def destroy(self): return ""

# ========== 频道数据（完整） ==========
CHANNELS = {
    'cctv1':     {'name': 'CCTV1',     'cnlid': '2024078201', 'livepid': '600001859', 'defn': 'fhd'},
    'cctv2':     {'name': 'CCTV2',     'cnlid': '2024075401', 'livepid': '600001800', 'defn': 'fhd'},
    'cctv3':     {'name': 'CCTV3',     'cnlid': '2024068501', 'livepid': '600001801', 'defn': 'fhd'},
    'cctv4':     {'name': 'CCTV4',     'cnlid': '2029797101', 'livepid': '600001814', 'defn': 'fhd'},
    'cctv5':     {'name': 'CCTV5',     'cnlid': '2024078401', 'livepid': '600001818', 'defn': 'fhd'},
    'cctv5p':    {'name': 'CCTV5+',    'cnlid': '2024078001', 'livepid': '600001817', 'defn': 'fhd'},
    'cctv6':     {'name': 'CCTV6',     'cnlid': '2013693901', 'livepid': '600108442', 'defn': 'fhd'},
    'cctv7':     {'name': 'CCTV7',     'cnlid': '2024072001', 'livepid': '600004092', 'defn': 'fhd'},
    'cctv8':     {'name': 'CCTV8',     'cnlid': '2029793001', 'livepid': '600001803', 'defn': 'fhd'},
    'cctv9':     {'name': 'CCTV9',     'cnlid': '2024078601', 'livepid': '600004078', 'defn': 'fhd'},
    'cctv10':    {'name': 'CCTV10',    'cnlid': '2024078701', 'livepid': '600001805', 'defn': 'fhd'},
    'cctv11':    {'name': 'CCTV11',    'cnlid': '2027248701', 'livepid': '600001806', 'defn': 'fhd'},
    'cctv12':    {'name': 'CCTV12',    'cnlid': '2027248801', 'livepid': '600001807', 'defn': 'fhd'},
    'cctv13':    {'name': 'CCTV13',    'cnlid': '2029797201', 'livepid': '600001811', 'defn': 'fhd'},
    'cctv14':    {'name': 'CCTV14',    'cnlid': '2027248901', 'livepid': '600001809', 'defn': 'fhd'},
    'cctv15':    {'name': 'CCTV15',    'cnlid': '2027249001', 'livepid': '600001815', 'defn': 'fhd'},
    'cctv16':    {'name': 'CCTV16',    'cnlid': '2027249101', 'livepid': '600098637', 'defn': 'fhd'},
    'cctv164k':  {'name': 'CCTV16(4K)',    'cnlid': '2027249301', 'livepid': '600099502', 'defn': 'auto'},
    'cctv17':    {'name': 'CCTV17',    'cnlid': '2027249401', 'livepid': '600001810', 'defn': 'fhd'},
    'cctv4k':    {'name': 'CCTV4K',        'cnlid': '2029810301', 'livepid': '600002264', 'defn': 'auto'},
    'cctv8k':    {'name': 'CCTV8K',        'cnlid': '2026774101', 'livepid': '600156816', 'defn': 'auto'},
    'cgtn':      {'name': 'CGTN',           'cnlid': '2024181701', 'livepid': '600014550', 'defn': 'fhd'},
    'cgtnfy':    {'name': 'CGTN法语频道',   'cnlid': '2024181801', 'livepid': '600084704', 'defn': 'fhd'},
    'cgtney':    {'name': 'CGTN俄语频道',   'cnlid': '2024181901', 'livepid': '600084758', 'defn': 'fhd'},
    'cgtnalby':  {'name': 'CGTN阿拉伯语频道','cnlid': '2024182001', 'livepid': '600084782', 'defn': 'fhd'},
    'cgtnxby':   {'name': 'CGTN西班牙语频道','cnlid': '2024182101', 'livepid': '600084744', 'defn': 'fhd'},
    'cgtnwyjl':  {'name': 'CGTN外语纪录频道','cnlid': '2024182301', 'livepid': '600084781', 'defn': 'fhd'},
    'cctvfyjc':  {'name': '风云剧场',   'cnlid': '2025637103', 'livepid': '600099658', 'defn': 'shd'},
    'cctvdyjc':  {'name': '第一剧场',   'cnlid': '2026874203', 'livepid': '600099655', 'defn': 'shd'},
    'cctvhjjc':  {'name': '怀旧剧场',   'cnlid': '2026874303', 'livepid': '600099620', 'defn': 'shd'},
    'cctvsjdl':  {'name': '世界地理',   'cnlid': '2026874403', 'livepid': '600099637', 'defn': 'shd'},
    'cctvfyyy':  {'name': '风云音乐',   'cnlid': '2026874503', 'livepid': '600099660', 'defn': 'shd'},
    'cctvbqkj':  {'name': '兵器科技',   'cnlid': '2026874603', 'livepid': '600099649', 'defn': 'shd'},
    'cctvfyzq':  {'name': '风云足球',   'cnlid': '2026966203', 'livepid': '600099636', 'defn': 'shd'},
    'cctvgeqwq': {'name': '高尔夫·网球','cnlid': '2026874703', 'livepid': '600099659', 'defn': 'shd'},
    'cctvnxss':  {'name': '女性时尚',   'cnlid': '2026874803', 'livepid': '600099650', 'defn': 'shd'},
    'cctvyswhjp':{'name': '央视文化精品','cnlid': '2026874903', 'livepid': '600099653', 'defn': 'shd'},
    'cctvystq':  {'name': '央视台球',   'cnlid': '2026875003', 'livepid': '600099652', 'defn': 'shd'},
    'cctvdszn':  {'name': '电视指南',   'cnlid': '2026875103', 'livepid': '600099656', 'defn': 'shd'},
    'cctvwsjk':  {'name': '卫生健康',   'cnlid': '2025637003', 'livepid': '600099651', 'defn': 'shd'},
    'bjws':      {'name': '北京卫视',       'cnlid': '2024052703', 'livepid': '600002309', 'defn': 'fhd'},
    'jsws':      {'name': '江苏卫视',       'cnlid': '2024171103', 'livepid': '600002521', 'defn': 'fhd'},
    'dfws':      {'name': '东方卫视',       'cnlid': '2024054503', 'livepid': '600002483', 'defn': 'fhd'},
    'zjws':      {'name': '浙江卫视',       'cnlid': '2024054703', 'livepid': '600002520', 'defn': 'fhd'},
    'hnws':      {'name': '湖南卫视',       'cnlid': '2024054803', 'livepid': '600002475', 'defn': 'fhd'},
    'hbws':      {'name': '湖北卫视',       'cnlid': '2024171203', 'livepid': '600002508', 'defn': 'fhd'},
    'gdws':      {'name': '广东卫视',       'cnlid': '2024060903', 'livepid': '600002485', 'defn': 'fhd'},
    'gxws':      {'name': '广西卫视',       'cnlid': '2024060703', 'livepid': '600002509', 'defn': 'fhd'},
    'hljws':     {'name': '黑龙江卫视',     'cnlid': '2029797003', 'livepid': '600002498', 'defn': 'fhd'},
    'hnws2':     {'name': '海南卫视',       'cnlid': '2024055603', 'livepid': '600002506', 'defn': 'fhd'},
    'cqws':      {'name': '重庆卫视',       'cnlid': '2024061103', 'livepid': '600002531', 'defn': 'fhd'},
    'szws':      {'name': '深圳卫视',       'cnlid': '2024061303', 'livepid': '600002481', 'defn': 'fhd'},
    'scws':      {'name': '四川卫视',       'cnlid': '2024061403', 'livepid': '600002516', 'defn': 'fhd'},
    'henanws':   {'name': '河南卫视',       'cnlid': '2029797303', 'livepid': '600002525', 'defn': 'fhd'},
    'fjdnhz':    {'name': '东南卫视',       'cnlid': '2024061503', 'livepid': '600002484', 'defn': 'fhd'},
    'gzhws':     {'name': '贵州卫视',       'cnlid': '2024061603', 'livepid': '600002490', 'defn': 'fhd'},
    'jxws':      {'name': '江西卫视',       'cnlid': '2024061703', 'livepid': '600002503', 'defn': 'fhd'},
    'lnws':      {'name': '辽宁卫视',       'cnlid': '2024171303', 'livepid': '600002505', 'defn': 'fhd'},
    'ahws':      {'name': '安徽卫视',       'cnlid': '2024171403', 'livepid': '600002532', 'defn': 'fhd'},
    'hbws2':     {'name': '河北卫视',       'cnlid': '2024171503', 'livepid': '600002493', 'defn': 'fhd'},
    'sdws':      {'name': '山东卫视',       'cnlid': '2029787903', 'livepid': '600002513', 'defn': 'fhd'},
    'tjws':      {'name': '天津卫视',       'cnlid': '2019927003', 'livepid': '600152137', 'defn': 'fhd'},
    'jlws':      {'name': '吉林卫视',       'cnlid': '2025561503', 'livepid': '600190405', 'defn': 'fhd'},
    'shanxiws':  {'name': '陕西卫视',       'cnlid': '2029795103', 'livepid': '600190400', 'defn': 'fhd'},
    'nxws':      {'name': '宁夏卫视',       'cnlid': '2025608503', 'livepid': '600190737', 'defn': 'fhd'},
    'nmgws':     {'name': '内蒙古卫视',     'cnlid': '2025561203', 'livepid': '600190401', 'defn': 'fhd'},
    'ynws':      {'name': '云南卫视',       'cnlid': '2025561303', 'livepid': '600190402', 'defn': 'fhd'},
    'shanxiws2': {'name': '山西卫视',       'cnlid': '2025560803', 'livepid': '600190407', 'defn': 'fhd'},
    'qhws':      {'name': '青海卫视',       'cnlid': '2025559103', 'livepid': '600190406', 'defn': 'fhd'},
    'xzws':      {'name': '西藏卫视',       'cnlid': '2025558003', 'livepid': '600190403', 'defn': 'fhd'},
    'cetv1':     {'name': '中国教育电视台1','cnlid': '2022823801', 'livepid': '600171827', 'defn': 'fhd'},
    'gxpd':      {'name': '国学频道',       'cnlid': '2029360403', 'livepid': '600213139', 'defn': 'fhd'},
    'xjws':      {'name': '新疆卫视',       'cnlid': '2019927403', 'livepid': '600152138', 'defn': 'fhd'}
}

CHANNEL_GROUPS = {
    '央视': ['cctv1','cctv2','cctv3','cctv4','cctv5','cctv5p','cctv6','cctv7',
            'cctv8','cctv9','cctv10','cctv11','cctv12','cctv13','cctv14',
            'cctv15','cctv16','cctv164k','cctv17','cctv4k','cctv8k',
            'cgtn','cgtnfy','cgtney','cgtnalby','cgtnxby','cgtnwyjl'],
    '卫视': ['bjws','jsws','dfws','zjws','hnws','hbws','gdws','gxws',
            'hljws','hnws2','cqws','szws','scws','henanws','fjdnhz',
            'gzhws','jxws','lnws','ahws','hbws2','sdws','tjws','jlws',
            'shanxiws','nxws','nmgws','ynws','shanxiws2','qhws','xzws',
            'cetv1','xjws'],
    '数字付费': ['cctvfyjc','cctvdyjc','cctvhjjc','cctvsjdl','cctvfyyy',
                'cctvbqkj','cctvfyzq','cctvgeqwq','cctvnxss','cctvyswhjp',
                'cctvystq','cctvdszn','cctvwsjk','gxpd']
}

try:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
except Exception:
    _BASE_DIR = tempfile.gettempdir()
CACHE_DIR = os.path.join(_BASE_DIR, 'cache')
try:
    os.makedirs(CACHE_DIR, 0o755, True)
except Exception:
    CACHE_DIR = tempfile.gettempdir()
CACHE_LIVE_TIMEOUT = 180  # 秒（php 版；且每次用前驗證播單，過期即作廢）

def _persistent_guid():
    # php: sys_get_temp_dir()/ysp_guid.txt，32 hex 持久化，避免每次換設備
    for d in (tempfile.gettempdir(), CACHE_DIR):
        try:
            f = os.path.join(d, 'ysp_guid.txt')
            if os.path.isfile(f):
                g = open(f).read().strip()
                if len(g) == 32:
                    return g
            g = os.urandom(16).hex()
            with open(f, 'w') as fh:
                fh.write(g)
            return g
        except Exception:
            continue
    return os.urandom(16).hex()

_CLOCK_OFFSET = [0]  # 伺服器 Date 估算的時鐘偏差（秒），cKey 含時間戳

def _spvcode(defn):
    is4k = defn == 'auto' or re.search(r'(4k|8k|hdr)', defn or '', re.I)
    height = 2160 if is4k else 1080
    frames = [30, 60, 90, 120] if is4k else [30, 60]
    s = ','.join('%d:%d' % (f, height) for f in frames)
    return base64.b64encode(('H(%s|%s);2(%s|%s)' % (s, s, s, s)).encode()).decode()

def _is_4k(defn):
    return defn == 'auto' or bool(re.search(r'(4k|8k|hdr)', defn or '', re.I))

# ========== 加密类（与 PHP 版完全一致） ==========
class CKeyManager:
    DELTA = 0x9e3779b9
    ROUNDS = 16
    LOG_ROUNDS = 4
    SALT_LEN = 2
    ZERO_LEN = 7
    TEA_CKEY = binascii.unhexlify('59b2f7cf725ef43c34fdd7c123411ed3')
    GUARD_TEA_KEY = binascii.unhexlify('110DBEC10C23E7D2E56A1CAD6914EF1B')

    def __init__(self):
        self.xorKey = bytes([0x84, 0x2E, 0xED, 0x08, 0xF0, 0x66, 0xE6, 0xEA,
                             0x48, 0xB4, 0xCA, 0xA9, 0x91, 0xED, 0x6F, 0xF3])
        self.guardXorKey = bytes([0xB3, 0xC9, 0x53, 0xA0, 0x69, 0x13, 0xAD, 0x4D])
        self.standardAlphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/='
        self.customAlphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-='
        self.guid = ''
        self.generate_guid()

    def generate_guid(self):
        self.guid = _persistent_guid()
        return self.guid

    def get_guid(self):
        return self.guid

    @staticmethod
    def calc_signature(buffer_bytes):
        signature = 0
        for b in buffer_bytes:
            signature = (0x83 * signature + b) & 0x7FFFFFFF
        return signature

    def custom_decode(self, text):
        if not text:
            return b''
        text = text.rstrip('=')
        if len(text) % 4 != 0:
            text += '=' * (4 - len(text) % 4)
        trans = str.maketrans(self.customAlphabet[:64], self.standardAlphabet[:64])
        translated = text.translate(trans)
        return base64.b64decode(translated)

    def custom_encode(self, data):
        encoded = base64.b64encode(data).decode()
        trans = str.maketrans(self.standardAlphabet[:64], self.customAlphabet[:64])
        translated = encoded.translate(trans)
        return translated.rstrip('=')

    def xor_array(self, byte_array):
        if isinstance(byte_array, bytes):
            byte_array = list(byte_array)
        result = bytearray(len(byte_array))
        for i, b in enumerate(byte_array):
            result[i] = b ^ self.xorKey[i & 0xF]
        return bytes(result)

    def tea_encrypt_ecb(self, p_in_buf, p_key):
        if len(p_in_buf) < 8:
            p_in_buf = p_in_buf.ljust(8, b'\0')
        y, z = struct.unpack('>2I', p_in_buf[:8])
        k = struct.unpack('>4I', p_key[:16])
        sum_val = 0
        for _ in range(self.ROUNDS):
            sum_val = (sum_val + self.DELTA) & 0xFFFFFFFF
            y = (y + (((z << 4) + k[0]) ^ (z + sum_val) ^ ((z >> 5) + k[1]))) & 0xFFFFFFFF
            z = (z + (((y << 4) + k[2]) ^ (y + sum_val) ^ ((y >> 5) + k[3]))) & 0xFFFFFFFF
        return struct.pack('>2I', y, z)

    def tea_decrypt_ecb(self, p_in_buf, p_key):
        y, z = struct.unpack('>2I', p_in_buf[:8])
        k = struct.unpack('>4I', p_key[:16])
        sum_val = (self.DELTA << self.LOG_ROUNDS) & 0xFFFFFFFF
        for _ in range(self.ROUNDS):
            z = (z - (((y << 4) + k[2]) ^ (y + sum_val) ^ ((y >> 5) + k[3]))) & 0xFFFFFFFF
            y = (y - (((z << 4) + k[0]) ^ (z + sum_val) ^ ((z >> 5) + k[1]))) & 0xFFFFFFFF
            sum_val = (sum_val - self.DELTA) & 0xFFFFFFFF
        return struct.pack('>2I', y, z)

    def oi_symmetry_encrypt2(self, p_in_buf, n_in_buf_len, p_key):
        n_pad_salt_body_zero_len = n_in_buf_len + 1 + self.SALT_LEN + self.ZERO_LEN
        n_pad_len = n_pad_salt_body_zero_len % 8
        if n_pad_len:
            n_pad_len = 8 - n_pad_len

        p_out_buf = bytearray()
        src_buf = bytearray(8)
        src_buf[0] = (random.randint(0, 255) & 0xF8) | n_pad_len
        src_i = 1

        while n_pad_len:
            src_buf[src_i] = random.randint(0, 255)
            src_i += 1
            n_pad_len -= 1

        iv_plain = bytearray(8)
        iv_crypt = bytearray(8)

        i = 0
        while i < self.SALT_LEN:
            if src_i < 8:
                src_buf[src_i] = random.randint(0, 255)
                src_i += 1
                i += 1
            if src_i == 8:
                for j in range(8):
                    src_buf[j] ^= iv_crypt[j]
                temp_out = self.tea_encrypt_ecb(bytes(src_buf), p_key)
                temp_bytes = list(temp_out)
                for j in range(8):
                    temp_bytes[j] ^= iv_plain[j]
                iv_plain = src_buf[:]
                iv_crypt = bytes(temp_bytes)
                p_out_buf.extend(temp_bytes)
                src_i = 0

        p_in_buf_index = 0
        while n_in_buf_len:
            if src_i < 8:
                src_buf[src_i] = p_in_buf[p_in_buf_index]
                p_in_buf_index += 1
                src_i += 1
                n_in_buf_len -= 1
            if src_i == 8:
                for j in range(8):
                    src_buf[j] ^= iv_crypt[j]
                temp_out = self.tea_encrypt_ecb(bytes(src_buf), p_key)
                temp_bytes = list(temp_out)
                for j in range(8):
                    temp_bytes[j] ^= iv_plain[j]
                iv_plain = src_buf[:]
                iv_crypt = bytes(temp_bytes)
                p_out_buf.extend(temp_bytes)
                src_i = 0

        i = 0
        while i < self.ZERO_LEN:
            if src_i < 8:
                src_buf[src_i] = 0
                src_i += 1
                i += 1
            if src_i == 8:
                for j in range(8):
                    src_buf[j] ^= iv_crypt[j]
                temp_out = self.tea_encrypt_ecb(bytes(src_buf), p_key)
                temp_bytes = list(temp_out)
                for j in range(8):
                    temp_bytes[j] ^= iv_plain[j]
                iv_plain = src_buf[:]
                iv_crypt = bytes(temp_bytes)
                p_out_buf.extend(temp_bytes)
                src_i = 0

        if src_i > 0:
            for j in range(src_i, 8):
                src_buf[j] = 0
            for j in range(8):
                src_buf[j] ^= iv_crypt[j]
            temp_out = self.tea_encrypt_ecb(bytes(src_buf), p_key)
            temp_bytes = list(temp_out)
            for j in range(8):
                temp_bytes[j] ^= iv_plain[j]
            p_out_buf.extend(temp_bytes)

        return bytes(p_out_buf)

    def oi_symmetry_decrypt2(self, p_in_buf, n_in_buf_len, p_key):
        if n_in_buf_len % 8 != 0 or n_in_buf_len < 16:
            return None
        dest_buf = list(self.tea_decrypt_ecb(p_in_buf[:8], p_key))
        n_pad_len = dest_buf[0] & 0x07
        i = n_in_buf_len - 1
        i = i - n_pad_len - self.SALT_LEN - self.ZERO_LEN
        if i < 0:
            return None
        p_out_buf_len = i

        iv_pre_crypt = bytearray(8)
        iv_cur_crypt = list(p_in_buf[:8])
        p_in_buf_offset = 8
        dest_i = 1 + n_pad_len

        salt_count = 1
        while salt_count <= self.SALT_LEN:
            if dest_i < 8:
                dest_i += 1
                salt_count += 1
            elif dest_i == 8:
                iv_pre_crypt = iv_cur_crypt[:]
                iv_cur_crypt = list(p_in_buf[p_in_buf_offset:p_in_buf_offset+8])
                for j in range(8):
                    if p_in_buf_offset + j >= n_in_buf_len:
                        return None
                    dest_buf[j] ^= iv_cur_crypt[j]
                temp_buf = self.tea_decrypt_ecb(bytes(dest_buf), p_key)
                dest_buf = list(temp_buf)
                p_in_buf_offset += 8
                dest_i = 0

        plain_bytes = bytearray()
        n_plain_len = p_out_buf_len
        while n_plain_len > 0:
            if dest_i < 8:
                plain_bytes.append(dest_buf[dest_i] ^ iv_pre_crypt[dest_i])
                dest_i += 1
                n_plain_len -= 1
            elif dest_i == 8:
                iv_pre_crypt = iv_cur_crypt[:]
                iv_cur_crypt = list(p_in_buf[p_in_buf_offset:p_in_buf_offset+8])
                for j in range(8):
                    if p_in_buf_offset + j >= n_in_buf_len:
                        return None
                    dest_buf[j] ^= iv_cur_crypt[j]
                temp_buf = self.tea_decrypt_ecb(bytes(dest_buf), p_key)
                dest_buf = list(temp_buf)
                p_in_buf_offset += 8
                dest_i = 0
        return bytes(plain_bytes)

    def generate_ck_guard_time(self, timestamp, guid, guard_data='-1', package_name='null', process_name='null'):
        body = struct.pack('>I', timestamp)
        for part in [self.guard_last_five(guid), self.guard_last_five(package_name),
                     self.guard_last_five(process_name), guard_data]:
            body += struct.pack('>H', len(part)) + part.encode('utf-8')
        plain = struct.pack('>H', len(body)) + body
        checksum = self.calc_signature(plain)
        encrypted = self.oi_symmetry_encrypt2(plain, len(plain), self.GUARD_TEA_KEY)
        encrypted += struct.pack('>I', checksum)
        bytes_list = list(encrypted)
        for i in range(len(bytes_list)):
            bytes_list[i] ^= self.guardXorKey[i & 7]
        return binascii.hexlify(bytes(bytes_list)).decode().upper()

    @staticmethod
    def guard_last_five(value):
        s = str(value)
        return s[-5:] if len(s) >= 5 else ''

    def encrypt_data_to_ckey(self, data):
        data_len = len(data)
        checksum = self.calc_signature(data)
        encrypted = self.oi_symmetry_encrypt2(data, data_len, self.TEA_CKEY)
        encrypted += struct.pack('>I', checksum)
        xor_encrypted = self.xor_array(encrypted)
        base64_encoded = self.custom_encode(xor_encrypted)
        return "--01" + base64_encoded

    def decrypt_ckey_to_data(self, ckey):
        ckey_without_prefix = ckey[4:]
        base64_decoded = self.custom_decode(ckey_without_prefix)
        if base64_decoded is None:
            return None
        xor_decrypted = self.xor_array(base64_decoded)
        data_len = len(xor_decrypted) - 4
        encrypted_data = xor_decrypted[:data_len]
        checksum_bytes = xor_decrypted[data_len:]
        checksum = struct.unpack('>I', checksum_bytes)[0]
        decrypted = self.oi_symmetry_decrypt2(encrypted_data, data_len, self.TEA_CKEY)
        if decrypted is None:
            return None
        return {'data': decrypted, 'checksum': checksum}

    def build_packet(self, params):
        data = bytearray(binascii.unhexlify('0000004200000004000004d2'))
        data += struct.pack('>I', params['Platform'])
        data += struct.pack('>I', 0)
        data += struct.pack('>I', params['Timestamp'])
        for key in ['Sdtfrom', 'randFlag', 'appVer', 'vid', 'guid']:
            val = params[key].encode('utf-8')
            data += struct.pack('>H', len(val)) + val
        data += struct.pack('>I', 1)
        data += struct.pack('>I', 1)
        uid = "2622783A".encode('utf-8')
        data += struct.pack('>H', len(uid)) + uid
        bundleID = "nil".encode('utf-8')
        data += struct.pack('>H', len(bundleID)) + bundleID
        uuid4 = params['uuid4'].encode('utf-8')
        data += struct.pack('>H', len(uuid4)) + uuid4
        data += struct.pack('>H', len(bundleID)) + bundleID
        ckeyVersion = "v0.1.000".encode('utf-8')
        data += struct.pack('>H', len(ckeyVersion)) + ckeyVersion
        packageName = "com.cctv.yangshipin.app.iphone".encode('utf-8')
        data += struct.pack('>H', len(packageName)) + packageName
        platform_str = "4330403".encode('utf-8')
        data += struct.pack('>H', len(platform_str)) + platform_str
        ex_json_bus = "ex_json_bus".encode('utf-8')
        data += struct.pack('>H', len(ex_json_bus)) + ex_json_bus
        ex_json_vs = "ex_json_vs".encode('utf-8')
        data += struct.pack('>H', len(ex_json_vs)) + ex_json_vs
        ck_guard_time = params['ck_guard_time'].encode('utf-8')
        data += struct.pack('>H', len(ck_guard_time)) + ck_guard_time

        body_length = len(data)
        buffer = struct.pack('>H', body_length) + data
        signature = self.calc_signature(buffer)
        buffer = buffer[:18] + struct.pack('>I', signature) + buffer[22:]
        return buffer

    def generate_ckey(self, cnlid, timestamp=None):
        if timestamp is None:
            timestamp = int(time.time()) + _CLOCK_OFFSET[0]
        randFlag = '_zj1A5Gh6QYcxWjIUGos2w=='
        uuid4 = '57eab0c4-2c58-44c6-8ae9-dd2757525dc5'
        ck_guard_time = self.generate_ck_guard_time(timestamp, self.guid)
        params = {
            'Platform': 4330403,
            'Timestamp': timestamp,
            'Sdtfrom': 'dcgh',
            'vid': cnlid,
            'guid': self.guid,
            'appVer': 'V8.26.1035.3075',
            'randFlag': randFlag,
            'uuid4': uuid4,
            'ck_guard_time': ck_guard_time
        }
        buffer = self.build_packet(params)
        ckey = self.encrypt_data_to_ckey(buffer)
        return {'ckey': ckey, 'params': params}

    def build_live_params(self, cnlid, livepid, defn):
        # guid 不再每次重生（php 持久化）；參數與 yspios.php doLiveRequest 一致
        ckey_result = self.generate_ckey(cnlid)
        ckey = ckey_result['ckey']
        params = ckey_result['params']
        import uuid as _uuid
        flowid = '%s_4330403' % str(_uuid.uuid4()).upper()
        is4k = _is_4k(defn)
        return {
            "atime": "120", "livepid": livepid, "cnlid": cnlid,
            "appVer": "V8.26.1035.3075", "app_version": "3.5.9.23910",
            "caplv": "1", "cmd": "2", "defn": defn, "device": "iPhone",
            "adjust": "1", "qqlog": "0", "qq": "0", "openid": "",
            "encryptVer": "4.2", "getpreviewinfo": "0",
            "hevclv": "33" if is4k else "0", "lang": "zh-Hans_TW",
            "livequeue": "0", "logintype": "3", "nettype": "1",
            "newnettype": "1", "newplatform": "4330403", "platform": "4330403",
            "sdtfrom": "v3021", "spacode": "23", "spaudio": "1",
            "spdemuxer": "14", "spdrm": "2",
            "spdynamicrange": "7" if is4k else "1", "spflv": "1",
            "spflvaudio": "1", "sphdrfps": "60" if is4k else "30",
            "sphttps": "0", "spvcode": _spvcode(defn), "spvideo": "4",
            "stream": "3", "system": "1", "sysver": "ios27.3.1",
            "uhd_flag": "4" if is4k else "0", "cKey": ckey,
            "guid": self.guid, "fntick": str(params['Timestamp']),
            "flowid": flowid, "playbacktime": "0",
        }

    def build_playback_params(self, cnlid, livepid, defn, playback_timestamp):
        params = self.build_live_params(cnlid, livepid, defn)
        params['playbacktime'] = str(playback_timestamp)
        return params


# ========== JCE 25312（僅顯式回看；直播絕不走，見 php 版說明） ==========
class _JceW:
    def __init__(self): self.b = bytearray()
    def head(self, t, tag):
        if tag < 15: self.b.append(((tag & 0xf) << 4) | (t & 0xf))
        else: self.b.append(0xf0 | (t & 0xf)); self.b.append(tag & 0xff)
    def byte(self, v, tag):
        if int(v) == 0: self.head(12, tag)
        else: self.head(0, tag); self.b += struct.pack('>b', int(v))
    def short(self, v, tag):
        v = int(v)
        if -128 <= v <= 127: self.byte(v, tag)
        else: self.head(1, tag); self.b += struct.pack('>h', v)
    def int(self, v, tag):
        v = int(v)
        if -32768 <= v <= 32767: self.short(v, tag)
        else: self.head(2, tag); self.b += struct.pack('>i', v)
    def long(self, v, tag):
        v = int(v)
        if -2147483648 <= v <= 2147483647: self.int(v, tag)
        else: self.head(3, tag); self.b += struct.pack('>q', v)
    def string(self, s, tag):
        if s is None: return
        d = str(s).encode()
        if len(d) > 255: self.head(7, tag); self.b += struct.pack('>I', len(d)) + d
        else: self.head(6, tag); self.b.append(len(d)); self.b += d
    def float(self, v, tag): self.head(4, tag); self.b += struct.pack('>f', float(v))
    def double(self, v, tag): self.head(5, tag); self.b += struct.pack('>d', float(v))
    def bytes(self, data, tag):
        self.head(13, tag); self.head(0, 0); self.int(len(data), 0); self.b += data
    def struct(self, fn, tag): self.head(10, tag); fn(self); self.head(11, 0)
    def list0(self, tag): self.head(9, tag); self.int(0, 0)
    def out(self): return bytes(self.b)

class _JceR:
    def __init__(self, data): self.d = data; self.p = 0
    def rem(self): return len(self.d) - self.p
    def get(self, n):
        if self.p + n > len(self.d): raise EOFError('JCE EOF')
        b = self.d[self.p:self.p+n]; self.p += n; return b
    def head(self):
        b = self.get(1)[0]; t, tag = b & 0xf, (b & 0xf0) >> 4
        if tag == 15: tag = self.get(1)[0]
        return t, tag
    def value(self, t):
        if t == 0: return struct.unpack('>b', self.get(1))[0]
        if t == 1: return struct.unpack('>h', self.get(2))[0]
        if t == 2: return struct.unpack('>i', self.get(4))[0]
        if t == 3: return struct.unpack('>q', self.get(8))[0]
        if t == 4: return struct.unpack('>f', self.get(4))[0]
        if t == 5: return struct.unpack('>d', self.get(8))[0]
        if t == 6: return self.get(self.get(1)[0]).decode('utf-8', 'replace')
        if t == 7: return self.get(struct.unpack('>I', self.get(4))[0]).decode('utf-8', 'replace')
        if t == 8:
            n = self._int(); return [(self._fv(), self._fv()) for _ in range(n)]
        if t == 9:
            n = self._int(); return [self._fv() for _ in range(n)]
        if t == 10: return self.struct()
        if t == 11: return None
        if t == 12: return 0
        if t == 13:
            self.head(); return self.get(self._int())
        raise ValueError('JCE type %d' % t)
    def _fv(self): t, _ = self.head(); return self.value(t)
    def _int(self): t, _ = self.head(); return int(self.value(t))
    def struct(self):
        m = {}
        while self.rem() > 0:
            t, tag = self.head()
            if t == 11: break
            m[tag] = self.value(t)
        return m

def _jce_qua(w, guid):
    w.string('3.2.7.26212', 0); w.string('302070', 1); w.int(1080, 2)
    w.int(2400, 3); w.int(3, 4); w.string('12', 5); w.int(1, 6); w.int(1, 7)
    w.int(420, 8); w.string('10070', 9)
    for i in range(10, 15): w.string('', i)
    w.struct(lambda ww: (ww.int(0, 0), ww.byte(0, 1), ww.string('', 2)), 15)
    for i in (16, 17, 18): w.string('', i)
    w.struct(lambda ww: (ww.int(0, 0), ww.float(0, 1), ww.float(0, 2), ww.double(0, 3)), 19)
    w.string(guid[:16], 20); w.string('Pixel 6', 21); w.int(1, 22)
    for i in range(23, 27): w.int(0, i)
    w.string('', 27); w.string('', 28); w.string(guid, 29)

def _jce_wrap(cmd, body, reqid, guid):
    w = _JceW()
    def head(ww):
        ww.int(reqid, 0); ww.int(cmd, 1)
        ww.struct(lambda x: _jce_qua(x, guid), 2)
        ww.string('1200013', 3); ww.string(guid, 4)
        ww.list0(5); ww.struct(lambda x: None, 6); ww.list0(7)
        ww.int(0, 8); ww.int(0, 9); ww.int(0, 10)
    w.struct(head, 0); w.bytes(body, 1)
    reqcmd = w.out()
    inner = b'\x26' + struct.pack('>I', len(reqcmd) + 17) + b'\x01' + b'\x00' * 10 + reqcmd + b'\x28'
    out = bytearray(b'\x13' + struct.pack('>I', 0) + struct.pack('>H', 2) + struct.pack('>H', 0xFF01))
    out += struct.pack('>H', cmd) + struct.pack('>H', 0) + struct.pack('>q', reqid)
    out += struct.pack('>I', 531) + struct.pack('>I', 10012) + struct.pack('>q', 0)
    g = guid.encode()[:32]; out += g + b'\x00' * (32 - len(g))
    out += bytes([1]) + struct.pack('>I', 302070) + b'\x00' * 6
    out += b'\x00' + struct.pack('>H', 0) + struct.pack('>H', 0)
    out += struct.pack('>I', len(inner)) + gzip.compress(inner) + b'\x03'
    struct.pack_into('>I', out, 1, len(out))
    return bytes(out)

def _jce_unwrap(data):
    if len(data) < 90 or data[0] != 0x13: return None
    payload = data[89:-1]
    if data[24] & 2:
        try: payload = gzip.decompress(payload)
        except Exception: return None
    if len(payload) < 17 or payload[:1] != b'\x26' or payload[-1:] != b'\x28': return None
    try: return _JceR(payload[16:-1]).struct().get(1) or b''
    except Exception: return None

def jce_timeshift_url(pid, sid, start, end, stream='fhd'):
    guid = _persistent_guid()
    w = _JceW(); w.string(pid, 0); w.string(sid, 1)
    w.long(start, 2); w.long(end, 3); w.string(stream, 4)
    reqid = int(time.time() * 1000) % 2147483647 or 1
    packet = _jce_wrap(25312, w.out(), reqid, guid)
    req = urllib.request.Request('https://jacc.ysp.cctv.cn', data=packet,
        headers={'Content-Type': 'application/octet-stream'}, method='POST')
    with urllib.request.urlopen(req, context=ssl._create_unverified_context(), timeout=12) as r:
        if r.status < 200 or r.status >= 300: raise RuntimeError('JCE HTTP %d' % r.status)
        raw = r.read()
    b = _jce_unwrap(raw)
    if b is None: raise RuntimeError('JCE unwrap failed')
    m = _JceR(b).struct()
    if m.get(0, -1) != 0: raise RuntimeError('JCE errCode=%s' % m.get(0))
    url = m.get(2) or ''
    if not url: raise RuntimeError('JCE empty url')
    if 'liverecord.video.cloud.cctv.com' in url: raise RuntimeError('JCE dead cdn')
    return url

# ========== Spider 类 ==========
class Spider(BaseSpider):
    def __init__(self):
        log("Spider 实例化成功")

    def getName(self):
        return "央视频"

    def init(self, extend):
        log(f"init 被调用，extend={extend}")

    # ---------- 网络请求 ----------
    def _http_full(self, url, headers=None, timeout=15):
        """回 (status, text, headers)；失敗 status=0。優先容器 fetch。"""
        headers = headers or {}
        try:
            if hasattr(self, 'fetch'):
                resp = self.fetch(url, headers=headers, timeout=timeout)
                if resp is not None:
                    status = getattr(resp, 'status_code', None) or getattr(resp, 'status', None) or 200
                    text = getattr(resp, 'text', None)
                    if text is None:
                        c = getattr(resp, 'content', b'') or b''
                        text = c.decode('utf-8', 'ignore') if isinstance(c, bytes) else str(c)
                    hdrs = getattr(resp, 'headers', None) or {}
                    try: hdrs = dict(hdrs)
                    except Exception: hdrs = {}
                    return int(status), text, hdrs
        except Exception as e:
            log(f"self.fetch 失败: {e}")
        try:
            req = urllib.request.Request(url, headers=headers, method='GET')
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                return resp.status, resp.read().decode('utf-8', 'ignore'), dict(resp.headers)
        except urllib.error.HTTPError as e:
            try: body = e.read().decode('utf-8', 'ignore')
            except Exception: body = ''
            return e.code, body, dict(e.headers or {})
        except Exception as e:
            log(f"urllib 请求失败: {e}")
            return 0, '', {}

    def _http_get(self, url, headers=None, timeout=15):
        st, text, _ = self._http_full(url, headers, timeout)
        return text if st else None

    def _fetch_m3u8(self, url):
        # php fetch_m3u8：僅 2xx 且 #EXTM3U 開頭才算有效（鑑權過期 403/HTML 判失效）
        st, text, _ = self._http_full(url, {
            'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/'}, timeout=12)
        if st < 200 or st >= 300 or not text or not text.lstrip().startswith('#EXTM3U'):
            return None
        return text

    @staticmethod
    def _fix_m3u8(text, base_url):
        out = []
        for ln in text.splitlines():
            t = ln.strip()
            if not t or t.startswith('#'):
                out.append(ln)
            else:
                out.append(urljoin(base_url, t))
        return '\n'.join(out) + '\n'

    def _resolve_live_url(self, ch):
        """liveinfo 取址；失敗且伺服器 Date 偏差>90s 時校時重試一次（php 邏輯）。"""
        for attempt in range(2):
            manager = CKeyManager()
            params = manager.build_live_params(ch['cnlid'], ch['livepid'], ch['defn'])
            url = "https://liveinfo.ysp.cctv.cn/?" + urlencode(params)
            st, text, hdrs = self._http_full(url, {
                'User-Agent': 'qqlive', 'Connection': 'Keep-Alive',
                'Accept': 'application/json'}, timeout=15)
            server_date = ''
            for k, v in (hdrs or {}).items():
                if str(k).lower() == 'date':
                    server_date = v
            try:
                data = json.loads(text) if text else {}
            except Exception:
                data = {}
            if data.get('iretcode') == 0 and data.get('playurl'):
                return data['playurl']
            log(f"liveinfo 失败: http={st} iretcode={data.get('iretcode')} {data.get('errinfo') or ''}")
            if attempt == 0 and _CLOCK_OFFSET[0] == 0 and server_date:
                try:
                    diff = int(parsedate_to_datetime(server_date).timestamp()) - int(time.time())
                except Exception:
                    diff = 0
                if abs(diff) > 90:
                    _CLOCK_OFFSET[0] = diff
                    log(f"時鐘偏差約 {diff}s，校正後重試")
                    continue
            return None
        return None

    def _get_playlist(self, ch, playseek=None):
        """回 (play_url, fixed_m3u8) 或 (None, None)。
        直播：快取 180s 但用前驗證，失效作廢；最多重取 2 次，驗證通過才快取。
        回看（playseek 明確給定）：JCE 時移，不快取。"""
        if playseek:
            try:
                parts = str(playseek).split('-')
                start_dt = datetime.strptime(parts[0], '%Y%m%d%H%M%S')
                start = int(start_dt.timestamp())
                end = start + 7200
                if len(parts) > 1 and parts[1]:
                    end = int(datetime.strptime(parts[1], '%Y%m%d%H%M%S').timestamp())
                stream = 'fhd' if ch['defn'] == 'auto' else ch['defn']
                url = jce_timeshift_url(ch['livepid'], ch['cnlid'], start, end, stream)
                text = self._fetch_m3u8(url)
                if text:
                    return url, self._fix_m3u8(text, url)
            except Exception as e:
                log(f"JCE 回看失败: {e}")
            return None, None
        cache_file = os.path.join(CACHE_DIR, hashlib.md5(ch['cnlid'].encode()).hexdigest() + '.cache')
        try:
            with open(cache_file) as f:
                data = json.load(f)
            if time.time() - data['time'] <= CACHE_LIVE_TIMEOUT and data.get('url'):
                text = self._fetch_m3u8(data['url'])
                if text:
                    return data['url'], self._fix_m3u8(text, data['url'])
                log(f"快取鑑權過期，作廢重取: {ch['name']}")
            os.remove(cache_file)
        except Exception:
            pass
        for attempt in range(2):
            url = self._resolve_live_url(ch)
            if not url:
                break
            text = self._fetch_m3u8(url)
            if text:
                try:
                    with open(cache_file, 'w') as f:
                        json.dump({'url': url, 'time': time.time()}, f)
                except Exception:
                    pass
                return url, self._fix_m3u8(text, url)
            log(f"播單拉取失败 #{attempt + 1}: {ch['name']}")
        return None, None

    def _get_play_url(self, ch, playseek=None):
        url, _ = self._get_playlist(ch, playseek)
        return url

    # ========== 点播接口 ==========
    def homeContent(self, filter):
        log("homeContent 被调用")
        classes = [{'type_id': g, 'type_name': g} for g in CHANNEL_GROUPS.keys()]
        return {'class': classes}

    def categoryContent(self, tid, pg, filter, extend):
        log(f"categoryContent: tid={tid}, pg={pg}")
        pg = int(pg) if pg else 1
        size = 50
        ids = CHANNEL_GROUPS.get(tid, [])
        total = len(ids)
        start = (pg - 1) * size
        end = min(start + size, total)
        videos = []
        for pid in ids[start:end]:
            ch = CHANNELS.get(pid)
            if ch:
                videos.append({
                    'vod_id': pid,
                    'vod_name': ch['name'],
                    'vod_pic': '',
                    'vod_remarks': '直播'
                })
        return {
            'list': videos,
            'page': pg,
            'pagecount': (total + size - 1) // size,
            'limit': size,
            'total': total
        }

    def detailContent(self, ids):
        pid = ids[0] if ids else ''
        ch = CHANNELS.get(pid)
        if ch:
            return {
                'list': [{
                    'vod_id': pid,
                    'vod_name': ch['name'],
                    'vod_pic': '',
                    'vod_remarks': '直播',
                    'vod_content': '央视频直播',
                    'vod_play_from': '央视频',
                    'vod_play_url': '播放$' + pid
                }]
            }
        return {'list': []}

    def playerContent(self, flag, id, vipFlags):
        log(f"playerContent: flag={flag}, id={id}")
        # id 可能帶 playseek 後綴（殼端回看格式 id@start-end 或 id|start-end）
        pid, playseek = str(id or ''), None
        for sep in ('@', '|'):
            if sep in pid:
                pid, playseek = pid.split(sep, 1)
                break
        ch = CHANNELS.get(pid)
        if not ch:
            return {'parse': 0, 'jx': 0, 'url': ''}
        header = {'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/'}
        # 優先走 localProxy 回已驗證、絕對地址的 m3u8（php 版做法），
        # 避免播放器拿短時效 playurl 時鑑權已過期、相對段地址解析錯位
        try:
            base = self.getProxyUrl() or ''
        except Exception:
            base = ''
        if base:
            sep = '&' if '?' in base else '?'
            q = 'fun=cctv&id=' + pid
            if playseek:
                q += '&playseek=' + playseek
            return {'parse': 0, 'jx': 0, 'url': base + sep + q,
                    'header': header, 'format': 'application/x-mpegURL'}
        play_url = self._get_play_url(ch, playseek=playseek)
        if play_url:
            return {'parse': 0, 'jx': 0, 'url': play_url, 'header': header,
                    'format': 'application/x-mpegURL'}
        return {'parse': 0, 'jx': 0, 'url': ''}

    def searchContent(self, key, quick, pg="1"):
        kw = (key or '').strip().lower()
        videos = [{'vod_id': pid, 'vod_name': ch['name'], 'vod_pic': '',
                   'vod_remarks': '直播'}
                  for pid, ch in CHANNELS.items()
                  if kw and (kw in ch['name'].lower() or kw in pid)]
        return {'list': videos, 'page': 1, 'pagecount': 1,
                'limit': len(videos), 'total': len(videos)}

    # ========== 直播模式（备用） ==========
    def liveContent(self, url):
        log("liveContent 被调用（备用）")
        try:
            lines = ['#EXTM3U']
            base_proxy = self.getProxyUrl()
            if not base_proxy.endswith(('?', '&')):
                base_proxy += '&'
            for group_name, ids in CHANNEL_GROUPS.items():
                lines.append(f'\n#  {group_name}\n')
                for pid in ids:
                    if pid in CHANNELS:
                        ch = CHANNELS[pid]
                        lines.append(f'#EXTINF:-1 tvg-id="{ch["name"]}" tvg-name="{ch["name"]}" group-title="{group_name}",{ch["name"]}')
                        lines.append(base_proxy + f'fun=cctv&id={pid}')
            return '\n'.join(lines)
        except Exception as e:
            log(f"liveContent 异常: {e}")
            return "#EXTM3U\n#EXTINF:-1,加载失败\nhttp://127.0.0.1/error.m3u8"

    def localProxy(self, params):
        # 殼端參數可能是 dict / JSON 字串 / list 值，統一歸一化
        if isinstance(params, str):
            try: params = json.loads(params)
            except Exception: params = {}
        if not isinstance(params, dict):
            params = {}
        q = {}
        for k, v in params.items():
            q[str(k)] = str(v[0] if isinstance(v, (list, tuple)) and v else v or '')
        pid = q.get('id') or q.get('slug') or ''
        ch = CHANNELS.get(pid)
        if not ch:
            return [404, "text/plain; charset=utf-8", "央视频: 未知频道 " + pid]
        playseek = q.get('playseek') or ''
        if not playseek and q.get('ts'):
            # php ?ts=<分鐘>：回看窗口 [now-ts*60, now]
            try:
                end = int(time.time()); start = end - max(1, int(q['ts'])) * 60
                playseek = '%s-%s' % (
                    datetime.fromtimestamp(start).strftime('%Y%m%d%H%M%S'),
                    datetime.fromtimestamp(end).strftime('%Y%m%d%H%M%S'))
            except Exception:
                playseek = ''
        url, text = self._get_playlist(ch, playseek=playseek or None)
        if not text:
            return [503, "text/plain; charset=utf-8", "央视频: 获取播放地址失败 " + pid]
        return [200, "application/vnd.apple.mpegurl", text,
                {"Cache-Control": "no-cache, no-store"}]

    def destroy(self):
        log("Spider 销毁")
        pass

# ========== 测试 ==========
if __name__ == '__main__':
    print("测试央视频稳定版（返回 URL）")
    spider = Spider()
    print("分类:", spider.homeContent(False))
    spider.destroy()
