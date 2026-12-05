"""m3u / txt 直播源解析"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Entry:
    raw_name: str
    url: str
    group_hint: str = ""
    logo: str = ""
    tvg_id: str = ""
    source_id: str = ""
    source_priority: int = 0
    region: str = "CN"
    quality: int = 0
    std_name: str = ""
    category: str = ""
    latency: int | None = None
    verified: bool | None = None
    score: float = 0.0
    note: str = ""
    kind: str = ""
    speed: float = 0.0


ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')


def _clean_url(u: str) -> str:
    u = u.strip().strip('"').strip("'")
    if not u:
        return ""
    if u.startswith("//"):
        u = "http:" + u
    return u


def parse_m3u(text: str, source_id: str = "", priority: int = 0, region: str = "CN"):
    entries: list[Entry] = []
    lines = text.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        if line.upper().startswith("#EXTINF"):
            attrs = {k.lower(): v for k, v in ATTR_RE.findall(line)}
            name = ""
            if "," in line:
                name = line.rsplit(",", 1)[1].strip()
            if not name:
                name = attrs.get("tvg-name", "")
            url = ""
            j = i + 1
            while j < n:
                cand = lines[j].strip()
                if cand and not cand.startswith("#"):
                    url = _clean_url(cand)
                    break
                j += 1
            if name and url:
                entries.append(
                    Entry(
                        raw_name=name,
                        url=url,
                        group_hint=attrs.get("group-title", ""),
                        logo=attrs.get("tvg-logo", ""),
                        tvg_id=attrs.get("tvg-id", ""),
                        source_id=source_id,
                        source_priority=priority,
                        region=region,
                    )
                )
            i = j
        i += 1
    return entries


def parse_txt(text: str, source_id: str = "", priority: int = 0, region: str = "CN"):
    entries: list[Entry] = []
    group = ""
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#EXTINF"):
            continue
        if "#genre#" in line:
            group = line.split(",")[0].strip().strip("#").strip()
            continue
        if line.startswith("#"):
            continue
        if "," not in line:
            continue
        name, rest = line.split(",", 1)
        name = name.strip()
        rest = rest.strip()
        if not name or not rest:
            continue
        # 一行可能用 # 拼了多条线路
        for u in rest.split("#"):
            u = _clean_url(u)
            if not u or not re.match(r"^(https?|rtmp|rtsp|rtp|udp|p3p|mitv)://", u, re.I):
                continue
            entries.append(
                Entry(
                    raw_name=name,
                    url=u,
                    group_hint=group,
                    source_id=source_id,
                    source_priority=priority,
                    region=region,
                )
            )
    return entries


def parse_any(text: str, fmt: str, source_id: str = "", priority: int = 0, region: str = "CN"):
    head = text.lstrip()[:200].upper()
    if fmt == "m3u" or head.startswith("#EXTM3U") or "#EXTINF" in head:
        got = parse_m3u(text, source_id, priority, region)
        if got:
            return got
    return parse_txt(text, source_id, priority, region)
