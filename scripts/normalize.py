"""频道名归一化：清洗噪声、识别台标、归类分组、评估画质"""
from __future__ import annotations

import re
import unicodedata


QUALITY_TAG_RE = re.compile(r"[\(\[]\s*(4K|8K|UHD|2160P|1080P|1080I|720P|576P|540P|480P|360P|FHD|HD|SD)\s*[\)\]]", re.I)
QUALITY_MAP = {
    "8K": 4320, "4K": 2160, "UHD": 2160, "2160P": 2160,
    "1080P": 1080, "1080I": 1080, "FHD": 1080,
    "720P": 720, "576P": 576, "540P": 540,
    "480P": 480, "360P": 360,
}
TAIL_NOISE_RE = re.compile(
    r"[\s\-_·]*(超高清|高清|超清|蓝光|标清|原画|流畅|H265|H\.265|HEVC|"
    r"FHD|UHD|HD|SD)$", re.I
)
CCTV_RE = re.compile(r"^(?:CCTV|CCTV[-_ ]?|中央(?:电视台)?[-_ ]?)(\d{1,2})\s*(\+|PLUS|plus)?", re.I)
CGTN_RE = re.compile(r"^(CGTN|中国国际电视台)", re.I)


def _nfkc(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    return s.replace("\u3000", " ").replace("\xa0", " ").strip()


def extract_quality(name: str) -> int:
    m = QUALITY_TAG_RE.search(name)
    if m:
        return QUALITY_MAP.get(m.group(1).upper(), 0)
    if re.search(r"4K|2160", name, re.I):
        return 2160
    if re.search(r"1080", name):
        return 1080
    if re.search(r"720", name):
        return 720
    if re.search(r"高清|HD", name, re.I):
        return 1080
    return 0


def strip_noise(name: str) -> str:
    s = _nfkc(name)
    s = QUALITY_TAG_RE.sub(" ", s)
    # 去掉所有括号及其内容（画质、[Not 24/7]、备用 等）
    s = re.sub(r"[\(\[（【][^\)\]）】]*[\)\]）】]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(?:频道|直播)[:：]\s*", "", s)
    s = TAIL_NOISE_RE.sub("", s).strip()
    # 纯英文名去掉结尾 HD
    s = re.sub(r"(?<=[A-Za-z\u4e00-\u9fa5])(?:HD|FHD|UHD|SD)$", "", s).strip()
    s = re.sub(r"\s*[-_]\s*$", "", s).strip()
    return s


def _key(s: str) -> str:
    """用于匹配的紧凑键：大写、去空格/横线/点"""
    return re.sub(r"[\s\-_·.]", "", s).upper()


def build_override_map(overrides: dict) -> dict:
    out = {}
    for k, v in (overrides or {}).items():
        out[_key(k)] = v
    return out


def canonicalize(name: str, cfg: dict):
    """返回 (标准台名, 分组, 画质)"""
    quality = extract_quality(name)
    cleaned = strip_noise(name)
    if not cleaned:
        return "", "", quality

    overrides = cfg.get("_override_map") or {}
    key = _key(cleaned)

    if key in overrides:
        std = overrides[key]
        return std, categorize(std, cfg), quality

    # CCTV
    m = CCTV_RE.match(cleaned)
    if m:
        num = str(int(m.group(1)))
        plus = "+" if (m.group(2) or "") else ""
        key2 = num + plus
        cctv_names = cfg.get("cctv_names", {})
        if key2 in cctv_names:
            std = cctv_names[key2]
            return std, "央视频道", quality
        return f"CCTV-{num}{plus}", "央视频道", quality

    if CGTN_RE.match(cleaned):
        up = cleaned.upper()
        if "DOC" in up or "纪录" in cleaned or "纪实" in cleaned:
            return "CGTN 纪录", "央视频道", quality
        if "SPAN" in up or "ESPAN" in up or "西语" in cleaned or "西班牙" in cleaned:
            return "CGTN 西语", "央视频道", quality
        if "FRAN" in up or "法语" in cleaned:
            return "CGTN 法语", "央视频道", quality
        if "RUSS" in up or "俄语" in cleaned:
            return "CGTN 俄语", "央视频道", quality
        if "ARAB" in up or "阿语" in cleaned or "阿拉伯" in cleaned:
            return "CGTN 阿语", "央视频道", quality
        return "CGTN 英语", "央视频道", quality

    # 卫视频道
    provinces = cfg.get("satellite_provinces", [])
    for p in provinces:
        if p in cleaned and ("卫视" in cleaned or cleaned == p):
            return f"{p}卫视", "卫视频道", quality
    if cleaned.endswith("卫视"):
        return cleaned, "卫视频道", quality

    # 地方台：去掉“电视台/广播电视台/频道/一套”等冗余后缀
    std = cleaned
    std = re.sub(r"(广播)?电视台$", "", std)
    std = re.sub(r"频道$", "", std)
    std = std.strip()

    cat = categorize(std, cfg)
    return std, cat, quality


GZ_GROUP = "赣州频道"
JX_GROUP = "江西频道"


def has_place(name: str, place: str) -> bool:
    """地名必须出现在开头，或紧跟行政区划词，避免“云南康旅/南宁都市/辽宁都市”这类误判"""
    idx = name.find(place)
    if idx < 0:
        return False
    if idx == 0:
        return True
    prefix = name[:idx]
    return prefix.endswith(("江西", "赣州", "中国", "省", "市", "县", "区"))


def categorize(name: str, cfg: dict) -> str:
    n = name.upper()

    if "CCTV" in n or "CGTN" in n or n.startswith("中央"):
        return "央视频道"
    if "卫视" in name:
        return "卫视频道"

    for c in cfg.get("ganzhou_counties", []):
        if has_place(name, c):
            return GZ_GROUP
    for c in cfg.get("jiangxi_cities", []):
        if has_place(name, c):
            return JX_GROUP

    if re.search(r"体育|足球|篮球|赛事|奥运|F1|网球|高尔夫", name, re.I):
        return "体育频道"
    if re.search(r"少儿|卡通|动漫|动画|优漫|金鹰卡通|嘉佳", name, re.I):
        return "少儿频道"
    if re.search(r"纪录|纪实|探索|地理|人文", name, re.I):
        return "纪录频道"
    if re.search(r"影视|电影|剧场|影院|大片|佳片|动作电影|爱情喜剧|家庭影院|古装", name, re.I):
        return "影视剧场"
    # “XX新闻综合/XX综合”属于地方台主频道，不并入新闻频道
    if re.search(r"新闻综合|综合频道$|^综合", name):
        return "其他频道"
    if re.search(r"新闻|资讯|财经|经济|法制|法治", name, re.I):
        return "新闻频道"
    if re.search(r"港澳台|香港|澳门|台湾|凤凰|TVB|澳视|莲花", name, re.I):
        return "港澳台"

    hint = ""
    return hint or "其他频道"


def is_blacklisted(name: str, cfg: dict) -> bool:
    for p in cfg.get("blacklist_patterns", []):
        if p and p.lower() in name.lower():
            return True
    return False


def is_junk(name: str, cfg: dict) -> bool:
    for p in cfg.get("junk_patterns", []):
        if p and p.lower() in name.lower():
            return True
    return False


def normalize_url(url: str) -> str:
    u = url.strip()
    u = re.sub(r"#.*$", "", u)
    u = re.sub(r"^(https?)://([^/]+)", lambda m: f"{m.group(1).lower()}://{m.group(2).lower()}", u)
    u = u.rstrip("/")
    return u
