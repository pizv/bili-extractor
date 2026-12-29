#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bilibili 音视频下载链接提取器 - 本地代理服务（纯 Python 标准库，零外部依赖）
启动方式：python server.py
默认地址：http://127.0.0.1:8787
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import reduce
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8787"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# WBI 签名混淆表
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

# 画质 ID 映射
QUALITY_MAP = {
    127: "8K 超高清",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "4K 超清",
    116: "1080P 60帧",
    112: "1080P 高码率",
    80: "1080P 高清",
    74: "720P 60帧",
    64: "720P 高清",
    32: "480P 清晰",
    16: "360P 流畅",
}

# 音质 ID 映射
AUDIO_QUALITY_MAP = {
    30251: "Hi-Res 无损",
    30250: "杜比全景声",
    30280: "192K 高音质",
    30232: "132K 标准音质",
    30216: "64K 省流音质",
}

# 编码映射
CODEC_MAP = {
    7: "AVC / H.264",
    12: "HEVC / H.265",
    13: "AV1",
}

# 缓存 WBI 密钥（10 分钟）
_wbi_cache = {"img_key": "", "sub_key": "", "ts": 0.0}
_ffmpeg_path_cache = None


def find_ffmpeg() -> str:
    """自动检测本机可用的 ffmpeg 可执行文件（系统 PATH / 本地 bin / imageio-ffmpeg）"""
    global _ffmpeg_path_cache
    if _ffmpeg_path_cache is not None and (_ffmpeg_path_cache == "" or os.path.exists(_ffmpeg_path_cache)):
        if _ffmpeg_path_cache:
            return _ffmpeg_path_cache

    candidates = [
        shutil.which("ffmpeg"),
        os.path.join(BASE_DIR, "bin", "ffmpeg.exe"),
        os.path.join(BASE_DIR, "bin", "ffmpeg"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            _ffmpeg_path_cache = path
            return path

    try:
        import imageio_ffmpeg  # type: ignore
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            _ffmpeg_path_cache = exe
            return exe
    except Exception:
        pass

    _ffmpeg_path_cache = ""
    return ""


def download_to_file(url: str, dest_path: str, timeout: int = 60):
    """带 B 站 Referer 与 UA 下载远程流到本地临时文件"""
    headers = {
        "User-Agent": DEFAULT_UA,
        "Referer": "https://www.bilibili.com/",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as f:
        while True:
            chunk = resp.read(131072)
            if not chunk:
                break
            f.write(chunk)


def build_headers(sessdata: str = "", referer: str = "https://www.bilibili.com/") -> dict:
    headers = {
        "User-Agent": DEFAULT_UA,
        "Referer": referer,
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if sessdata:
        cleaned = sessdata.strip()
        if cleaned.startswith("SESSDATA="):
            headers["Cookie"] = cleaned
        else:
            headers["Cookie"] = f"SESSDATA={cleaned}"
    return headers


def http_get_json(url: str, sessdata: str = "", timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers=build_headers(sessdata))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def get_wbi_keys(sessdata: str = "") -> tuple:
    now = time.time()
    if _wbi_cache["img_key"] and (now - _wbi_cache["ts"] < 600):
        return _wbi_cache["img_key"], _wbi_cache["sub_key"]

    data = http_get_json("https://api.bilibili.com/x/web-interface/nav", sessdata=sessdata)
    wbi_img = (data.get("data") or {}).get("wbi_img") or {}
    img_url = wbi_img.get("img_url", "")
    sub_url = wbi_img.get("sub_url", "")
    img_key = img_url.rsplit("/", 1)[-1].split(".")[0] if img_url else ""
    sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0] if sub_url else ""

    if img_key and sub_key:
        _wbi_cache["img_key"] = img_key
        _wbi_cache["sub_key"] = sub_key
        _wbi_cache["ts"] = now
    return img_key, sub_key


def sign_wbi_params(params: dict, img_key: str, sub_key: str) -> dict:
    orig = img_key + sub_key
    mixin_key = reduce(lambda s, i: s + orig[i], MIXIN_KEY_ENC_TAB, "")[:32]
    signed = dict(params)
    signed["wts"] = round(time.time())
    signed = dict(sorted(signed.items()))
    cleaned = {
        k: "".join(ch for ch in str(v) if ch not in "!'()*")
        for k, v in signed.items()
    }
    query = urllib.parse.urlencode(cleaned)
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    cleaned["w_rid"] = w_rid
    return cleaned


def resolve_short_url(url: str) -> str:
    """解析 b23.tv 等短链接的重定向目标"""
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
    with urllib.request.urlopen(req, timeout=12) as resp:
        return resp.geturl()


def extract_video_id(raw_input: str) -> dict:
    """从 BV 号、av 号、完整链接或分享文案中提取 bvid / aid 与分P号"""
    text = (raw_input or "").strip()
    if not text:
        raise ValueError("请输入 BV 号或 B 站视频链接")

    # 如果包含 b23.tv 短链，先展开
    short_match = re.search(r"https?://(?:b23\.tv|bili2233\.cn)/[A-Za-z0-9]+", text)
    if short_match:
        try:
            text = resolve_short_url(short_match.group(0))
        except Exception as e:
            raise ValueError(f"短链接解析失败：{e}")

    # 提取分 P 参数
    page = None
    p_match = re.search(r"[?&]p=(\d+)", text, re.IGNORECASE)
    if p_match:
        page = int(p_match.group(1))

    # 提取 BV 号
    bv_match = re.search(r"(BV[0-9A-Za-z]{10})", text)
    if bv_match:
        return {"bvid": bv_match.group(1), "aid": None, "page": page}

    # 提取 av 号
    av_match = re.search(r"(?:av|AV)(\d+)", text)
    if av_match:
        return {"bvid": None, "aid": int(av_match.group(1)), "page": page}

    raise ValueError("未能识别有效的 BV 号、av 号或 B 站链接，请检查输入内容")


def fetch_playurl(bvid: str, cid: int, extra_params: dict, sessdata: str = "") -> dict:
    base_params = {
        "bvid": bvid,
        "cid": cid,
        "qn": 120,
        "fourk": 1,
        "otype": "json",
    }
    base_params.update(extra_params)

    # 优先使用 WBI 签名接口
    try:
        img_key, sub_key = get_wbi_keys(sessdata)
        if img_key and sub_key:
            signed = sign_wbi_params(base_params, img_key, sub_key)
            url = f"https://api.bilibili.com/x/player/wbi/playurl?{urllib.parse.urlencode(signed)}"
            res = http_get_json(url, sessdata=sessdata)
            if res.get("code") == 0 and res.get("data"):
                return res["data"]
    except Exception:
        pass

    # 回退到普通 playurl 接口
    url = f"https://api.bilibili.com/x/player/playurl?{urllib.parse.urlencode(base_params)}"
    res = http_get_json(url, sessdata=sessdata)
    if res.get("code") != 0:
        raise RuntimeError(res.get("message") or f"获取播放地址失败（code={res.get('code')}）")
    return res.get("data") or {}


def parse_bilibili(raw_input: str, page_override=None, sessdata: str = "") -> dict:
    vid = extract_video_id(raw_input)
    query = f"bvid={vid['bvid']}" if vid["bvid"] else f"aid={vid['aid']}"
    view_res = http_get_json(
        f"https://api.bilibili.com/x/web-interface/view?{query}",
        sessdata=sessdata,
    )
    if view_res.get("code") != 0:
        raise RuntimeError(view_res.get("message") or f"视频信息获取失败（code={view_res.get('code')}）")

    info = view_res["data"]
    bvid = info.get("bvid", "")
    aid = info.get("aid", 0)
    pages = info.get("pages") or []
    target_page = page_override or vid.get("page") or 1
    if target_page < 1 or target_page > max(len(pages), 1):
        target_page = 1

    current_part = pages[target_page - 1] if pages else {"cid": info.get("cid"), "part": info.get("title", ""), "duration": info.get("duration", 0), "page": 1}
    cid = current_part["cid"]

    # 1. 获取 DASH 音视频流（高清视频轨 + 纯音频轨）
    dash_data = {}
    try:
        dash_data = fetch_playurl(bvid, cid, {"fnval": 4048, "fnver": 0}, sessdata=sessdata)
    except Exception:
        dash_data = {}

    # 2. 智能获取多清晰度 MP4 合并流（先探一次最高可用清晰度，再按需并发拉取更低清晰度，大幅提速）
    def _extract_durl_items(d_data):
        qn = d_data.get("quality", 0)
        durls = d_data.get("durl") or []
        if not qn or not durls:
            return 0, []
        q_label = QUALITY_MAP.get(qn, f"清晰度 {qn}")
        items = []
        for idx, item in enumerate(durls):
            u = item.get("url")
            if not u:
                continue
            items.append({
                "quality": qn,
                "label": q_label,
                "size": item.get("size", 0),
                "length": item.get("length", 0),
                "url": u,
                "backup_urls": item.get("backup_url") or [],
                "part_index": idx + 1,
            })
        return qn, items

    mp4_by_quality = {}
    first_mp4 = None
    try:
        first_mp4 = fetch_playurl(
            bvid, cid,
            {"fnval": 1, "qn": 80, "platform": "html5", "high_quality": 1},
            sessdata=sessdata,
        )
    except Exception:
        try:
            first_mp4 = fetch_playurl(bvid, cid, {"fnval": 1, "qn": 80}, sessdata=sessdata)
        except Exception:
            first_mp4 = None

    if first_mp4:
        top_qn, top_items = _extract_durl_items(first_mp4)
        if top_qn and top_items:
            mp4_by_quality[top_qn] = top_items

        # 仅在最高可用清晰度高于 360P 时，并发拉取其余较低清晰度（64 / 32 / 16）
        lower_qns = [q for q in (64, 32, 16) if q < top_qn and q not in mp4_by_quality]
        if lower_qns:
            def _fetch_lower(q):
                try:
                    return fetch_playurl(bvid, cid, {"fnval": 1, "qn": q}, sessdata=sessdata)
                except Exception:
                    return None

            with ThreadPoolExecutor(max_workers=len(lower_qns)) as pool:
                for d_data in pool.map(_fetch_lower, lower_qns):
                    if not d_data:
                        continue
                    qn, items = _extract_durl_items(d_data)
                    if qn and items and qn not in mp4_by_quality:
                        mp4_by_quality[qn] = items

    mp4_list = []
    for qn in sorted(mp4_by_quality.keys(), reverse=True):
        mp4_list.extend(mp4_by_quality[qn])

    # 整理 DASH 视频轨
    video_streams = []
    dash = dash_data.get("dash") or {}
    for v in dash.get("video") or []:
        qid = v.get("id", 0)
        codec_id = v.get("codecid", 0)
        video_streams.append({
            "id": qid,
            "label": QUALITY_MAP.get(qid, f"清晰度 {qid}"),
            "width": v.get("width", 0),
            "height": v.get("height", 0),
            "fps": v.get("frameRate") or v.get("frame_rate") or "",
            "bandwidth": v.get("bandwidth", 0),
            "codecs": v.get("codecs", ""),
            "codec_label": CODEC_MAP.get(codec_id, v.get("codecs", "未知编码")),
            "mime": v.get("mimeType") or v.get("mime_type") or "video/mp4",
            "url": v.get("baseUrl") or v.get("base_url") or "",
            "backup_urls": v.get("backupUrl") or v.get("backup_url") or [],
        })

    # 整理 DASH 音频轨（含普通音频、Hi-Res FLAC、杜比全景声）
    audio_streams = []
    for a in dash.get("audio") or []:
        aid_q = a.get("id", 0)
        audio_streams.append({
            "id": aid_q,
            "label": AUDIO_QUALITY_MAP.get(aid_q, f"音频 {aid_q}"),
            "bandwidth": a.get("bandwidth", 0),
            "codecs": a.get("codecs", ""),
            "mime": a.get("mimeType") or a.get("mime_type") or "audio/mp4",
            "ext": "m4a",
            "url": a.get("baseUrl") or a.get("base_url") or "",
            "backup_urls": a.get("backupUrl") or a.get("backup_url") or [],
        })

    flac = (dash.get("flac") or {}).get("audio")
    if flac and (flac.get("baseUrl") or flac.get("base_url")):
        audio_streams.insert(0, {
            "id": flac.get("id", 30251),
            "label": "Hi-Res 无损 (FLAC)",
            "bandwidth": flac.get("bandwidth", 0),
            "codecs": flac.get("codecs", "fLaC"),
            "mime": flac.get("mimeType") or flac.get("mime_type") or "audio/flac",
            "ext": "flac",
            "url": flac.get("baseUrl") or flac.get("base_url") or "",
            "backup_urls": flac.get("backupUrl") or flac.get("backup_url") or [],
        })

    dolby_audios = (dash.get("dolby") or {}).get("audio") or []
    for da in dolby_audios:
        if da.get("baseUrl") or da.get("base_url"):
            audio_streams.insert(0, {
                "id": da.get("id", 30250),
                "label": "杜比全景声",
                "bandwidth": da.get("bandwidth", 0),
                "codecs": da.get("codecs", "ec-3"),
                "mime": da.get("mimeType") or da.get("mime_type") or "audio/mp4",
                "ext": "m4a",
                "url": da.get("baseUrl") or da.get("base_url") or "",
                "backup_urls": da.get("backupUrl") or da.get("backup_url") or [],
            })

    # 按码率降序排列音频，按清晰度+码率降序排列视频
    video_streams.sort(key=lambda x: (x["id"], x["bandwidth"]), reverse=True)
    audio_streams.sort(key=lambda x: x["bandwidth"], reverse=True)

    return {
        "bvid": bvid,
        "aid": aid,
        "cid": cid,
        "title": info.get("title", ""),
        "desc": info.get("desc", ""),
        "pic": (info.get("pic") or "").replace("http://", "https://", 1),
        "duration": current_part.get("duration") or info.get("duration", 0),
        "owner": {
            "name": (info.get("owner") or {}).get("name", ""),
            "mid": (info.get("owner") or {}).get("mid", 0),
        },
        "current_page": target_page,
        "pages": [
            {
                "page": p.get("page", i + 1),
                "cid": p.get("cid", 0),
                "part": p.get("part", f"P{i + 1}"),
                "duration": p.get("duration", 0),
            }
            for i, p in enumerate(pages)
        ],
        "mp4_streams": mp4_list,
        "video_streams": video_streams,
        "audio_streams": audio_streams,
        "ffmpeg_available": bool(find_ffmpeg()),
    }


def is_allowed_bili_url(url: str) -> bool:
    """校验代理下载/图片 URL，仅允许 B 站官方 CDN 域名"""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower()
        allowed_suffixes = (
            ".bilivideo.com",
            ".bilivideo.cn",
            ".bilivideo.net",
            ".hdslb.com",
            ".akamaized.net",
            ".szbdyd.com",
            ".mcdn.bilivideo.cn",
        )
        return any(host.endswith(s) for s in allowed_suffixes)
    except Exception:
        return False


def sanitize_filename(name: str, default_name: str = "bilibili_media") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (name or "").strip())
    cleaned = cleaned.strip(". ")
    return cleaned[:120] if cleaned else default_name


class BiliProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format_str, *args):
        sys.stdout.write(f"[{time.strftime('%H:%M:%S')}] {format_str % args}\n")
        sys.stdout.flush()

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bili-Sessdata")

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            html_path = os.path.join(BASE_DIR, "index.html")
            if not os.path.exists(html_path):
                self._send_json(404, {"ok": False, "error": "找不到 index.html"})
                return
            with open(html_path, "rb") as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/health":
            self._send_json(200, {
                "ok": True,
                "service": "bili-extractor",
                "ffmpeg_available": bool(find_ffmpeg()),
            })
            return

        if path == "/api/parse":
            raw_input = (qs.get("input") or [""])[0]
            page_str = (qs.get("page") or [""])[0]
            page_override = int(page_str) if page_str.isdigit() else None
            sessdata = self.headers.get("X-Bili-Sessdata", "")
            self._handle_parse(raw_input, page_override, sessdata)
            return

        if path == "/api/image":
            img_url = (qs.get("url") or [""])[0]
            if not is_allowed_bili_url(img_url):
                self._send_json(400, {"ok": False, "error": "非法图片地址"})
                return
            self._stream_remote(img_url, download_filename=None)
            return

        if path == "/api/download":
            target_url = (qs.get("url") or [""])[0]
            filename = sanitize_filename((qs.get("filename") or ["bilibili_media.mp4"])[0])
            if not is_allowed_bili_url(target_url):
                self._send_json(400, {"ok": False, "error": "仅允许代理下载 B 站官方媒体链接"})
                return
            self._stream_remote(target_url, download_filename=filename)
            return

        if path == "/api/merge":
            video_url = (qs.get("video_url") or [""])[0]
            audio_url = (qs.get("audio_url") or [""])[0]
            filename = sanitize_filename((qs.get("filename") or ["bilibili_merged.mp4"])[0])
            if not filename.lower().endswith(".mp4"):
                filename += ".mp4"
            if not is_allowed_bili_url(video_url) or not is_allowed_bili_url(audio_url):
                self._send_json(400, {"ok": False, "error": "仅允许合并 B 站官方音视频链接"})
                return
            self._merge_and_stream(video_url, audio_url, filename)
            return

        self._send_json(404, {"ok": False, "error": "接口不存在"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/parse":
            self._send_json(404, {"ok": False, "error": "接口不存在"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            payload = json.loads(body)
        except Exception:
            self._send_json(400, {"ok": False, "error": "请求体必须是有效的 JSON"})
            return

        raw_input = payload.get("input", "")
        page_override = payload.get("page")
        if isinstance(page_override, str) and page_override.isdigit():
            page_override = int(page_override)
        elif not isinstance(page_override, int):
            page_override = None
        sessdata = payload.get("sessdata") or self.headers.get("X-Bili-Sessdata", "")
        self._handle_parse(raw_input, page_override, sessdata)

    def _handle_parse(self, raw_input: str, page_override, sessdata: str):
        try:
            result = parse_bilibili(raw_input, page_override=page_override, sessdata=sessdata)
            self._send_json(200, {"ok": True, "data": result})
        except ValueError as e:
            self._send_json(400, {"ok": False, "error": str(e)})
        except urllib.error.URLError as e:
            self._send_json(502, {"ok": False, "error": f"请求 B 站接口失败：{e.reason}"})
        except Exception as e:
            self._send_json(500, {"ok": False, "error": str(e)})

    def _stream_remote(self, url: str, download_filename=None):
        headers = {
            "User-Agent": DEFAULT_UA,
            "Referer": "https://www.bilibili.com/",
        }
        range_header = self.headers.get("Range")
        if range_header:
            headers["Range"] = range_header

        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                self.send_response(status)
                self._send_cors_headers()
                content_type = resp.headers.get("Content-Type", "application/octet-stream")
                self.send_header("Content-Type", content_type)
                content_length = resp.headers.get("Content-Length")
                if content_length:
                    self.send_header("Content-Length", content_length)
                content_range = resp.headers.get("Content-Range")
                if content_range:
                    self.send_header("Content-Range", content_range)
                if download_filename:
                    encoded_name = urllib.parse.quote(download_filename)
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"bilibili_media\"; filename*=UTF-8''{encoded_name}",
                    )
                self.end_headers()

                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except BrokenPipeError:
            pass
        except ConnectionResetError:
            pass
        except Exception as e:
            self._send_json(502, {"ok": False, "error": f"流式代理失败：{e}"})

    def _merge_and_stream(self, video_url: str, audio_url: str, filename: str):
        ffmpeg_exe = find_ffmpeg()
        if not ffmpeg_exe:
            self._send_json(500, {
                "ok": False,
                "error": "本机未检测到 ffmpeg，请先运行 pip install imageio-ffmpeg 或 winget install Gyan.FFmpeg 后重启服务",
            })
            return

        tmpdir = tempfile.mkdtemp(prefix="bili_merge_")
        try:
            video_path = os.path.join(tmpdir, "video.m4s")
            audio_path = os.path.join(tmpdir, "audio.m4s")
            out_path = os.path.join(tmpdir, "merged.mp4")

            # 并发下载视频轨和音频轨到临时目录
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_v = pool.submit(download_to_file, video_url, video_path, 180)
                f_a = pool.submit(download_to_file, audio_url, audio_path, 180)
                f_v.result()
                f_a.result()

            cmd = [
                ffmpeg_exe,
                "-y",
                "-i", video_path,
                "-i", audio_path,
                "-c", "copy",
                "-movflags", "+faststart",
                out_path,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if proc.returncode != 0 or not os.path.exists(out_path):
                err_tail = (proc.stderr or "").strip()[-400:]
                self._send_json(500, {"ok": False, "error": f"FFmpeg 合并失败：{err_tail}"})
                return

            file_size = os.path.getsize(out_path)
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(file_size))
            encoded_name = urllib.parse.quote(filename)
            self.send_header(
                "Content-Disposition",
                f"attachment; filename=\"bilibili_merged.mp4\"; filename*=UTF-8''{encoded_name}",
            )
            self.end_headers()

            with open(out_path, "rb") as f:
                while True:
                    chunk = f.read(131072)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._send_json(500, {"ok": False, "error": f"音视频合并下载失败：{e}"})
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    server = ThreadingHTTPServer((HOST, PORT), BiliProxyHandler)
    print(f"B站音视频提取服务已启动：http://{HOST}:{PORT}")
    print("按 Ctrl+C 停止服务")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
        server.server_close()


if __name__ == "__main__":
    main()
