# -*- coding: utf-8 -*-
"""
央视频（点播+直播，稳定版）
- 采用 PHP 版成功逻辑：直播短时缓存（80s）
- playerContent 返回播放 URL，而非 M3U8 内容
- 完整加密算法，与 PHP 版一致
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
import urllib.request
import urllib.error
import re
import threading
import traceback
from datetime import datetime
from urllib.parse import urlparse, urljoin, urlencode

# ========== 強制診斷日志 ==========
DIAG_VERSION = 'diag-20261229-2'
LOG_FILE = '/sdcard/Download/cctv.log'
_DIAG_LOCK = threading.Lock()
_DIAG_BANNER_DONE = [False]
def _diag_sanitize(msg):
    s = str(msg)
    s = re.sub(r'https?://\S+', '<url>', s)
    s = re.sub(r'(?i)(cKey|guid|token|sign|auth_key)=[^&\s]+', r'\1=<redacted>', s)
    return s[:500]
def log(msg):
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [live_ysp.py] {_diag_sanitize(msg)}\n"
    try:
        with _DIAG_LOCK:
            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                if not _DIAG_BANNER_DONE[0]:
                    _DIAG_BANNER_DONE[0] = True
                    f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [live_ysp.py] === cctv diag {DIAG_VERSION} loaded ===\n")
                f.write(line)
    except Exception:
        pass
    try:
        print(f'[CCTV] {line}', end='')
    except Exception:
        pass
def _diag_exc(where):
    import sys
    et, ev, tb = sys.exc_info()
    log(f'{where} exception {et.__name__ if et else "?"}: {ev}')
    try:
        for fr in traceback.extract_tb(tb)[-3:]:
            log(f'{where} frame {fr.filename}:{fr.lineno} {fr.name}: {fr.line}')
    except Exception:
        pass
log(f'module import {DIAG_VERSION}')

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
    'cctv164k':  {'name': 'CCTV16(4K)',    'cnlid': '2027249301', 'livepid': '600099502', 'defn': 'fhd'},
    'cctv17':    {'name': 'CCTV17',    'cnlid': '2027249401', 'livepid': '600001810', 'defn': 'fhd'},
    'cctv4k':    {'name': 'CCTV4K',        'cnlid': '2029810301', 'livepid': '600002264', 'defn': 'fhd'},
    'cctv8k':    {'name': 'CCTV8K',        'cnlid': '2026774101', 'livepid': '600156816', 'defn': 'fhd'},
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

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')
try:
    os.makedirs(CACHE_DIR, 0o755, True)
except:
    pass
CACHE_LIVE_TIMEOUT = 80  # 秒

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
        self.clock_offset = 0
        self.guid = self._persistent_guid()

    def _persistent_guid(self):
        # PHP get_persistent_guid(): same guid across requests
        try:
            path = os.path.join(CACHE_DIR, 'ysp_guid.txt')
            if os.path.exists(path):
                g = open(path).read().strip()
                if len(g) == 32:
                    return g
            g = self.generate_guid()
            with open(path, 'w') as f:
                f.write(g)
            return g
        except Exception:
            return self.generate_guid()

    def generate_guid(self):
        parts = [
            format(random.getrandbits(32), '08x'),
            format(random.getrandbits(16), '04x'),
            format(random.getrandbits(16), '04x'),
            format(random.getrandbits(16), '04x'),
            format(random.getrandbits(48), '012x')
        ]
        self.guid = ''.join(parts)
        if len(self.guid) != 32:
            self.guid = self.guid.ljust(32, '0')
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
            timestamp = int(time.time()) + self.clock_offset
        randFlag = '_zj1A5Gh6QYcxWjIUGos2w=='  # PHP fixed value
        uuid4 = '57eab0c4-2c58-44c6-8ae9-dd2757525dc5'  # PHP fixed value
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
        ckey_result = self.generate_ckey(cnlid)
        ckey = ckey_result['ckey']
        params = ckey_result['params']

        flowid = f"{random.getrandbits(16):04X}{random.getrandbits(16):04X}-{random.getrandbits(16):04X}-{random.getrandbits(16):04X}-{random.getrandbits(16):04X}-{random.getrandbits(16):04X}{random.getrandbits(16):04X}{random.getrandbits(16):04X}_4330403"
        # PHP spvcode()/is4k：auto/4k/8k 用 2160，普通 fhd/shd 用 1080
        is4k = defn == 'auto' or any(k in str(defn).lower() for k in ('4k', '8k', 'hdr'))
        height = 2160 if is4k else 1080
        frames = (30, 60, 90, 120) if is4k else (30, 60)
        part = ','.join(f'{fps}:{height}' for fps in frames)
        spvcode = base64.b64encode(f'H({part}|{part});2({part}|{part})'.encode()).decode()

        return {
            "atime": "120",
            "livepid": livepid,
            "cnlid": cnlid,
            "appVer": "V8.26.1035.3075",
            "app_version": "3.5.9.23910",
            "caplv": "1",
            "cmd": "2",
            "defn": defn,
            "device": "iPhone",
            "adjust": "1",
            "qqlog": "0",
            "qq": "0",
            "openid": "",
            "encryptVer": "4.2",
            "getpreviewinfo": "0",
            "hevclv": "33" if is4k else "0",
            "lang": "zh-Hans_TW",
            "livequeue": "0",
            "logintype": "3",
            "nettype": "1",
            "newnettype": "1",
            "newplatform": "4330403",
            "platform": "4330403",
            "sdtfrom": "v3021",
            "spacode": "23",
            "spaudio": "1",
            "spdemuxer": "14",
            "spdrm": "2",
            "spdynamicrange": "7" if is4k else "1",
            "spflv": "1",
            "spflvaudio": "1",
            "sphdrfps": "60" if is4k else "30",
            "sphttps": "0",
            "spvcode": spvcode,
            "spvideo": "4",
            "stream": "3",
            "system": "1",
            "sysver": "ios27.3.1",
            "uhd_flag": "4" if is4k else "0",
            "cKey": ckey,
            "guid": self.guid,
            "fntick": str(params['Timestamp']),
            "flowid": flowid,
            "playbacktime": "0"
        }

    def build_playback_params(self, cnlid, livepid, defn, playback_timestamp):
        params = self.build_live_params(cnlid, livepid, defn)
        params['playbacktime'] = str(playback_timestamp)
        return params

# ========== Spider 类 ==========
class Spider(BaseSpider):
    def __init__(self):
        log("Spider 实例化成功")

    def getName(self):
        return "央视频"

    def init(self, extend):
        log(f"init 被调用，extend={extend}")

    # ---------- 网络请求（优先 self.fetch） ----------
    def _http_get(self, url, headers=None, timeout=15):
        if headers is None:
            headers = {}
        try:
            if hasattr(self, 'fetch'):
                resp = self.fetch(url, headers=headers, timeout=timeout)
                if hasattr(resp, 'text'):
                    return resp.text
                elif hasattr(resp, 'content'):
                    return resp.content.decode('utf-8', errors='ignore')
                elif resp is not None:
                    return str(resp)
        except Exception as e:
            log(f"self.fetch 失败: {e}")
        try:
            req = urllib.request.Request(url, headers=headers, method='GET')
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                return resp.read().decode('utf-8', errors='ignore')
        except Exception as e:
            log(f"urllib 请求失败: {e}")
            return None

    def _http_get_full(self, url, headers=None, timeout=15):
        # returns (text, Date header) for clock-offset detection like PHP
        headers = headers or {}
        try:
            req = urllib.request.Request(url, headers=headers, method='GET')
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                body = resp.read().decode('utf-8', errors='ignore')
                log(f'liveinfo HTTP {resp.status} bytes={len(body)}')
                return body, resp.headers.get('Date', '')
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode('utf-8', errors='ignore')
                log(f'liveinfo HTTP {e.code} body[:200]={body[:200]!r}')
                return body, e.headers.get('Date', '') if e.headers else ''
            except Exception:
                return None, ''
        except Exception as e:
            log(f"liveinfo request failed: {type(e).__name__}: {e}")
            return None, ''

    # ---------- PHP fetch_m3u8 / fix_m3u8 ----------
    def _fetch_m3u8(self, url):
        """僅接受 2xx 且正文以 #EXTM3U 開頭，鑒權過期 403/HTML 判失效。"""
        text = self._http_get(url, {'User-Agent': 'qqlive',
                                    'Referer': 'https://live.cctv.cn/'}, timeout=12)
        ok = bool(text and text.lstrip().startswith('#EXTM3U'))
        log(f'fetch_m3u8 verify extm3u={ok} bytes={len(text or "")} head={(text or "")[:120]!r}')
        if not ok:
            return None
        return text

    @staticmethod
    def _fix_m3u8(text, base_url):
        """相對段地址補全為絕對地址（PHP fix_m3u8）。"""
        out = []
        for ln in text.split('\n'):
            t = ln.strip()
            if not t or t.startswith('#'):
                # URI="..." 相對地址同樣補全
                if 'URI="' in ln:
                    import re as _re
                    ln = _re.sub(r'URI="([^"]+)"',
                                 lambda m: 'URI="%s"' % urljoin(base_url, m.group(1)), ln)
                out.append(ln)
            else:
                out.append(urljoin(base_url, t))
        return '\n'.join(out)

    def _resolve_m3u8(self, ch, playseek=None):
        """取址 -> 驗清單 -> 失效清快取重解析一次 -> fix 相對地址。"""
        url = self._get_play_url(ch, playseek=playseek)
        text = self._fetch_m3u8(url) if url else None
        if text is None and url:
            cache_file = os.path.join(
                CACHE_DIR, hashlib.md5(ch['cnlid'].encode()).hexdigest() + '.cache')
            try:
                os.remove(cache_file)
            except OSError:
                pass
            url = self._get_play_url(ch, playseek=playseek, force=True)
            text = self._fetch_m3u8(url) if url else None
        if text is None:
            return None
        return self._fix_m3u8(text, url)

    # ---------- 获取播放地址 ----------
    def _get_play_url(self, ch, playseek=None, force=False):
        """
        获取播放地址，直播时缓存（80秒），回看不缓存
        返回播放 URL（M3U8 地址），供 TVBox 播放器直接请求
        """
        log(f"get_play_url entry channel={ch.get('name')} cnlid={ch.get('cnlid')} livepid={ch.get('livepid')} playseek={playseek} force={force}")
        is_live = (playseek is None or playseek == '')
        cache_file = os.path.join(CACHE_DIR, hashlib.md5(ch['cnlid'].encode()).hexdigest() + '.cache')

        if is_live and not force:
            # 尝试从缓存读取（PHP: 用 fetch_m3u8 驗證，過期重解析）
            if os.path.exists(cache_file):
                try:
                    with open(cache_file, 'r') as f:
                        data = json.load(f)
                        if time.time() - data['time'] <= CACHE_LIVE_TIMEOUT:
                            if self._fetch_m3u8(data['url']):
                                log(f"缓存命中: {ch['name']}")
                                return data['url']
                            log(f"缓存地址鉴权已过期，重解析: {ch['name']}")
                except:
                    pass
            log(f"缓存未命中或过期: {ch['name']}")

        # 获取新地址
        manager = CKeyManager()
        if is_live:
            params = manager.build_live_params(ch['cnlid'], ch['livepid'], ch['defn'])
        else:
            try:
                parts = str(playseek).split('-')
                if not parts or not parts[0]:
                    log(f"回看参数错误: {playseek}")
                    return None
                from datetime import timezone, timedelta
                start_dt = datetime.strptime(parts[0], '%Y%m%d%H%M%S').replace(
                    tzinfo=timezone(timedelta(hours=8)))
                timestamp = int(start_dt.timestamp())
                params = manager.build_playback_params(ch['cnlid'], ch['livepid'], ch['defn'], timestamp)
            except Exception as e:
                log(f"回看时间解析失败: {e}")
                return None

        headers = {'User-Agent': 'qqlive', 'Connection': 'Keep-Alive',
                   'Accept': 'application/json'}
        # PHP makeLiveRequest: on failure, estimate clock offset from Date
        # header, correct >90s drift and retry once (ckey embeds timestamp)
        for attempt in range(2):
            url = "https://liveinfo.ysp.cctv.cn/?" + urlencode(params)
            log(f"liveinfo request attempt={attempt} channel={ch['name']}")
            text, server_date = self._http_get_full(url, headers, timeout=15)
            log(f"liveinfo response attempt={attempt} bytes={len(text or '')}")
            if not text:
                log("liveinfo empty response")
                return None
            try:
                data = json.loads(text)
            except Exception as e:
                log(f"liveinfo non-JSON {type(e).__name__}: {text[:200]!r}")
                return None
            log(f"liveinfo iretcode={data.get('iretcode')} errinfo={str(data.get('errinfo') or data.get('msg') or '')[:200]} has_playurl={bool(data.get('playurl'))}")
            if data.get('iretcode') == 0 and data.get('playurl'):
                playurl = data['playurl']
                log(f"获取播放地址成功: {ch['name']}")
                if is_live:
                    try:
                        with open(cache_file, 'w') as f:
                            json.dump({'url': playurl, 'time': time.time()}, f)
                    except Exception:
                        pass
                return playurl
            log(f"liveinfo error: iretcode={data.get('iretcode')}, "
                f"errinfo={data.get('errinfo') or data.get('msg')}")
            if attempt == 0 and server_date and manager.clock_offset == 0:
                try:
                    from email.utils import parsedate_to_datetime
                    diff = int(parsedate_to_datetime(server_date).timestamp() - time.time())
                except Exception:
                    diff = 0
                if abs(diff) > 90:
                    log(f"clock offset {diff}s, retrying corrected")
                    manager.clock_offset = diff
                    if is_live:
                        params = manager.build_live_params(ch['cnlid'], ch['livepid'], ch['defn'])
                    else:
                        params = manager.build_playback_params(ch['cnlid'], ch['livepid'], ch['defn'], timestamp)
                    continue
            return None
        return None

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
        log(f"playerContent entry flag={flag} id={str(id)[:80]}")
        try:
            result = self._playerContentRaw(flag, id, vipFlags)
        except Exception:
            _diag_exc('playerContent')
            raise
        log(f"playerContent result has_url={bool((result or {}).get('url'))}")
        return result

    def _playerContentRaw(self, flag, id, vipFlags):
        pid, playseek = str(id), None
        if 'playseek=' in pid:
            pid, _, playseek = pid.partition('playseek=')
            pid = pid.rstrip('&?')
            playseek = playseek.split('&')[0]
        ch = CHANNELS.get(pid)
        if not ch:
            log(f"频道不存在: {pid}")
            return {'url': '', 'parse': 0, 'jx': 0}
        # 走本地代理：代理內取址、驗 #EXTM3U、fix 相對地址、過期重解析，
        # 播放器拿到的是可直接播的清單（catchup append 的 playseek 也在此對接）
        try:
            base_proxy = self.getProxyUrl() or ''
        except Exception as e:
            log(f'getProxyUrl unavailable {type(e).__name__}: {e}, direct resolve')
            base_proxy = ''
        if not base_proxy:
            # 容器無 getProxyUrl（影視實測）：直連取址回播放器，帶 qqlive 頭
            direct = self._get_play_url(ch, playseek=playseek)
            log(f'playerContent direct has_url={bool(direct)}')
            return {'parse': 0, 'jx': 0, 'url': direct or '',
                    'header': {'User-Agent': 'qqlive', 'Referer': 'https://live.cctv.cn/'},
                    'format': 'application/x-mpegURL'}
        if not base_proxy.endswith(('?', '&')):
            base_proxy += '&'
        url = base_proxy + f'fun=cctv&id={pid}'
        if playseek:
            url += f'&playseek={playseek}'
        return {
            'parse': 0,
            'jx': 0,
            'url': url,
            'header': {'User-Agent': 'qqlive',
                       'Referer': 'https://live.cctv.cn/'},
            'format': 'application/x-mpegURL',
        }

    # ========== 直播模式（备用） ==========
    def liveContent(self, url):
        log("liveContent 被调用（备用）")
        try:
            lines = ['#EXTM3U']
            try:
                base_proxy = self.getProxyUrl() or ''
            except Exception:
                base_proxy = ''
            if base_proxy and not base_proxy.endswith(('?', '&')):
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
        # liveContent 產生的 fun=cctv&id=<pid>[&playseek=...] 在此解析
        log(f"localProxy entry params={str(params)[:200]}")
        try:
            if isinstance(params, str):
                try:
                    params = json.loads(params)
                except ValueError:
                    params = {}
            if not isinstance(params, dict):
                params = {}
            pid = str(params.get('id') or params.get('slug') or '')
            playseek = params.get('playseek')
            ch = CHANNELS.get(pid)
            if not ch:
                return [404, "text/plain; charset=utf-8", "央视频: 未知频道 " + pid]
            text = self._resolve_m3u8(ch, playseek=playseek)
            log(f"localProxy resolve id={pid} ok={text is not None} bytes={len(text or '')}")
            if text is None:
                return [503, "text/plain; charset=utf-8",
                        "央视频: 取流失败（鉴权过期/地区限制）"]
            return [200, "application/vnd.apple.mpegurl", text,
                    {"Cache-Control": "no-cache, no-store"}]
        except Exception as e:
            _diag_exc('localProxy')
            return [500, "text/plain; charset=utf-8", f"央视频: {type(e).__name__}"]

    def destroy(self):
        log("Spider 销毁")
        pass

# ========== 测试 ==========
if __name__ == '__main__':
    print("测试央视频稳定版（返回 URL）")
    spider = Spider()
    print("分类:", spider.homeContent(False))
    spider.destroy()
