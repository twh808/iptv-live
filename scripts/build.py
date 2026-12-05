"""主构建脚本：抓取 → 归一化 → 去重 → 排序 → 输出影视仓可用直播源

用法:
    python scripts/build.py                  # 默认 loose 探测
    python scripts/build.py --probe off      # 不探测（GitHub Actions 推荐）
    python scripts/build.py --probe strict   # 严格模式，失败即剔除（本地推荐）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from normalize import (  # noqa: E402
    build_override_map,
    canonicalize,
    is_blacklisted,
    is_junk,
    normalize_url,
)
from parse import Entry, parse_any  # noqa: E402
from probe import probe_many  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CFG_DIR = ROOT / "config"
OUT_DIR = ROOT / "output"
DATA_DIR = ROOT / "data"
CST = timezone(timedelta(hours=8))

CCTV_ORDER = {f"CCTV-{i}": i for i in range(1, 18)}
CCTV_ORDER["CCTV-5+"] = 5.5

# 精选列表：保证打开快、频道不臃肿；完整列表另存 live_full
FEATURED_ALWAYS = {"央视频道", "卫视频道", "赣州频道", "江西频道"}
FEATURED_LIMIT = {
    "体育频道": 50,
    "影视剧场": 60,
    "少儿频道": 40,
    "纪录频道": 30,
    "新闻频道": 30,
    "港澳台": 20,
}


def log(msg: str):
    print(msg, flush=True)


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def fetch(url: str, timeout: int = 40) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def load_config():
    channels_cfg = load_json(CFG_DIR / "channels.json", {})
    channels_cfg["_override_map"] = build_override_map(channels_cfg.get("name_overrides", {}))
    sources_cfg = load_json(CFG_DIR / "sources.json", {"sources": []})
    pinned_cfg = load_json(CFG_DIR / "pinned.json", {"channels": []})
    return channels_cfg, sources_cfg, pinned_cfg


def collect_entries(sources_cfg, channels_cfg, skip_sources: set[str], cache_dir: Path):
    entries: list[Entry] = []
    stats = []
    cache_dir.mkdir(parents=True, exist_ok=True)
    for src in sources_cfg.get("sources", []):
        sid = src.get("id", "")
        if not src.get("enabled", True) or sid in skip_sources or not src.get("url"):
            continue
        cache_file = cache_dir / f"{sid}.txt"
        t0 = time.time()
        mode = "live"
        try:
            text = fetch(src["url"], timeout=int(src.get("timeout", 40)))
            try:
                cache_file.write_text(text, encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            if cache_file.exists() and cache_file.stat().st_size > 0:
                text = cache_file.read_text(encoding="utf-8")
                mode = "cache"
                log(f"  [源回退] {sid:<14} {type(e).__name__}，使用缓存")
            else:
                log(f"  [源失败] {sid:<14} {type(e).__name__}: {str(e)[:80]}")
                stats.append({"id": sid, "ok": False, "error": type(e).__name__, "count": 0})
                continue
        got = parse_any(
            text,
            src.get("format", "m3u"),
            source_id=sid,
            priority=int(src.get("priority", 50)),
            region=src.get("region", "CN"),
        )
        entries.extend(got)
        dt = time.time() - t0
        log(f"  [源{'缓存' if mode == 'cache' else '就绪'}] {sid:<14} {len(got):>5} 条  {dt:.1f}s")
        stats.append({"id": sid, "ok": True, "mode": mode, "count": len(got), "seconds": round(dt, 1)})
    return entries, stats


def apply_pinned(pinned_cfg, channels_cfg, entries: list[Entry]):
    """把手工源作为最高优先级条目塞进去"""
    for ch in pinned_cfg.get("channels", []):
        name = ch.get("name", "").strip()
        if not name:
            continue
        for u in ch.get("urls", []):
            if not u:
                continue
            e = Entry(
                raw_name=name,
                url=u,
                group_hint=ch.get("group", ""),
                logo=ch.get("logo", ""),
                source_id="pinned",
                source_priority=999,
                region="JX",
                note=ch.get("note", ""),
            )
            entries.append(e)
        for alias in ch.get("aliases", []):
            channels_cfg["_override_map"][re.sub(r"[\s\-_·.]", "", alias).upper()] = name
    return entries


def dedupe(entries: list[Entry]):
    seen_url = set()
    out = []
    for e in entries:
        key = (e.std_name, normalize_url(e.url))
        if key in seen_url:
            continue
        seen_url.add(key)
        out.append(e)
    return out


def quality_bonus(q: int) -> float:
    if q >= 2160:
        return 26
    if q >= 1080:
        return 20
    if q >= 720:
        return 10
    if q >= 576:
        return 4
    return 0


def score_entry(e: Entry, health: dict, probe_active: bool):
    s = float(e.source_priority)
    s += quality_bonus(e.quality)
    if e.region == "JX":
        s += 18
    if e.source_id == "pinned":
        s += 300
    if probe_active:
        if e.verified is True and e.latency is not None:
            s += 30
            s -= min(e.latency / 40.0, 25)
        elif e.verified is False:
            s -= 12
    h = health.get(normalize_url(e.url), {})
    fails = int(h.get("fails", 0))
    s -= min(fails * 6, 36)
    return s


def sort_key_for_channel(name: str, category: str, order_map: dict):
    if category == "央视频道":
        m = re.match(r"CCTV-(\d+)(\+)?", name)
        if m:
            base = int(m.group(1))
            return (0, base, 1 if m.group(2) else 0, name)
        return (0, 99, 0, name)
    if category == "赣州频道":
        n = (name or "").strip()
        if "新闻综合" in n:
            rank = 0
        elif "公共" in n:
            rank = 1
        elif "教育" in n or "科教" in n:
            rank = 2
        elif "章贡" in n:
            rank = 3
        elif "赣县" in n:
            rank = 4
        else:
            rank = 9
        return (2, rank, 0, n)
    if category == "卫视频道":
        return (1, order_map.get(name, 999), 0, name)
    return (3, order_map.get(name, 999), 0, name)


def write_txt(path: Path, grouped: dict, order: list[str]):
    lines = []
    for g in order:
        items = grouped.get(g) or []
        if not items:
            continue
        lines.append(f"{g},#genre#")
        for name, urls in items:
            lines.append(f"{name},{'#'.join(urls)}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return len(lines)


def write_m3u(path: Path, grouped: dict, order: list[str], logos: dict):
    out = ['#EXTM3U x-tvg-url="https://epg.112114.xyz/pp.xml"']
    for g in order:
        for name, urls in grouped.get(g) or []:
            for i, u in enumerate(urls):
                suffix = "" if i == 0 else f" ({i + 1})"
                logo = logos.get(name, "")
                out.append(
                    f'#EXTINF:-1 tvg-id="{name}" tvg-name="{name}" tvg-logo="{logo}" '
                    f'group-title="{g}",{name}{suffix}'
                )
                out.append(u)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return len(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", choices=["off", "loose", "strict"], default="loose")
    ap.add_argument("--max-per-channel", type=int, default=6)
    ap.add_argument("--max-full", type=int, default=8)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--timeout", type=float, default=4.0)
    ap.add_argument("--skip-source", default="", help="逗号分隔，跳过的源 id")
    ap.add_argument("--allow-rtp", action="store_true", help="保留 rtp/udp 组播源（需自备 udpxy）")
    ap.add_argument("--strict-featured", action="store_true", help="精选只保留实测可播频道，并更新白名单")
    args = ap.parse_args()

    t_start = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    channels_cfg, sources_cfg, pinned_cfg = load_config()
    skip = {s.strip() for s in args.skip_source.split(",") if s.strip()}

    log("== 1/5 抓取源 ==")
    entries, src_stats = collect_entries(sources_cfg, channels_cfg, skip, DATA_DIR / "cache")
    log(f"  合计 {len(entries)} 条")

    entries = apply_pinned(pinned_cfg, channels_cfg, entries)

    log("== 2/5 归一化 ==")
    dead_hosts = [h.lower() for h in channels_cfg.get("dead_hosts", [])]
    kept: list[Entry] = []
    dropped = {"black": 0, "junk": 0, "nameless": 0, "nourl": 0, "scheme": 0, "dead": 0}
    for e in entries:
        if not e.url:
            dropped["nourl"] += 1
            continue
        low = e.url.lower()
        if low.startswith(("rtp://", "udp://", "rtsp://", "p3p://", "mitv://")) and not args.allow_rtp:
            dropped["scheme"] += 1
            continue
        if any(h in low for h in dead_hosts):
            dropped["dead"] += 1
            continue
        std, cat, q = canonicalize(e.raw_name, channels_cfg)
        if not std or len(std) > 20:
            dropped["nameless"] += 1
            continue
        if is_blacklisted(std, channels_cfg):
            dropped["black"] += 1
            continue
        if is_junk(std, channels_cfg):
            dropped["junk"] += 1
            continue
        e.std_name, e.category, e.quality = std, cat, q
        if e.source_id == "pinned" and e.group_hint:
            e.category = e.group_hint
        kept.append(e)
    log(
        f"  保留 {len(kept)} 条，过滤 黑名单{dropped['black']} 垃圾{dropped['junk']} "
        f"无名{dropped['nameless']} 组播{dropped['scheme']} 死域名{dropped['dead']}"
    )

    kept = dedupe(kept)
    log(f"  去重后 {len(kept)} 条")

    by_name: dict[str, list[Entry]] = defaultdict(list)
    for e in kept:
        by_name[e.std_name].append(e)
    log(f"  频道 {len(by_name)} 个")

    health_path = DATA_DIR / "health.json"
    health = load_json(health_path, {})

    probe_active = False
    if args.probe != "off":
        probe_urls = sorted({
            e.url for es in by_name.values() for e in es[: args.max_full]
        })
        log(f"== 3/5 探测 {len(probe_urls)} 条线路 ({args.probe}) ==")
        res = probe_many(probe_urls, workers=args.workers, timeout=args.timeout)
        ok_cnt = sum(1 for r in res.values() if r.ok)
        rate = ok_cnt / max(1, len(res))
        log(f"  可用 {ok_cnt}/{len(res)} = {rate:.0%}")

        # 自适应：成功率过低说明探测环境不代表用户网络（例如 GitHub Actions 在境外）
        if rate < 0.25:
            log("  ! 成功率过低，判定探测环境不代表用户网络，仅记录不作排序依据")
            probe_active = False
        else:
            probe_active = True

        for es in by_name.values():
            for e in es:
                r = res.get(e.url)
                if not r:
                    continue
                e.verified = r.ok if r.kind != "skip" else None
                e.latency = r.latency if r.ok else None
                e.kind = r.kind
                e.speed = r.speed

        # 更新健康分
        now = datetime.now(CST).isoformat(timespec="seconds")
        for u, r in res.items():
            if r.kind == "skip":
                continue
            h = health.setdefault(u, {"fails": 0, "ok": 0, "last": ""})
            if r.ok:
                h["ok"] = int(h.get("ok", 0)) + 1
                h["fails"] = 0
                h["last_ok"] = now
            else:
                h["fails"] = int(h.get("fails", 0)) + 1
            h["last"] = now
        health_path.write_text(json.dumps(health, ensure_ascii=False, indent=0), encoding="utf-8")
    else:
        log("== 3/5 跳过探测 ==")

    log("== 4/5 排序与选取 ==")
    order = channels_cfg.get("group_order", [])
    for e in kept:
        e.score = score_entry(e, health, probe_active)

    grouped_main: dict[str, list[tuple[str, list[str]]]] = defaultdict(list)
    grouped_full: dict[str, list[tuple[str, list[str]]]] = defaultdict(list)
    logos: dict[str, str] = {}

    def pick(es: list[Entry], limit: int):
        # 可用 > 不可用；TS 直连 > HLS；再按实测速度和延迟
        es = sorted(
            es,
            key=lambda x: (
                0 if x.verified else 1,
                0 if (getattr(x, "kind", "") == "raw") else 1,
                -(getattr(x, "speed", 0) or 0),
                x.latency or 9999,
                -x.score,
            ),
        )
        out: list[Entry] = []
        hosts = set()
        # 优先保证不同 host，避免同一台服务器多线路
        for e in es:
            host = re.sub(r"^https?://([^/:]+).*$", r"\1", e.url)
            if host in hosts and len(out) >= max(1, limit - 1):
                continue
            out.append(e)
            hosts.add(host)
            if len(out) >= limit:
                break
        if len(out) < limit:
            for e in es:
                if e not in out:
                    out.append(e)
                if len(out) >= limit:
                    break
        return out

    for name, es in by_name.items():
        # 严格模式剔除失败线路
        usable = es
        if args.probe == "strict" and probe_active:
            usable = [e for e in es if e.verified is not False] or es
        cat = usable[0].category or "其他频道"
        main_pick = pick(usable, args.max_per_channel)
        full_pick = pick(usable, args.max_full)
        grouped_main[cat].append((name, [e.url for e in main_pick]))
        grouped_full[cat].append((name, [e.url for e in full_pick]))
        for e in usable:
            if e.logo and name not in logos:
                logos[name] = e.logo

    # 排序频道：实测可用的排前面；本地置顶源视为始终可用
    alive_map = {
        name: any(e.verified is True or e.source_id == "pinned" for e in es)
        for name, es in by_name.items()
    }
    for g in list(grouped_main.keys()):
        if g == "赣州频道":
            grouped_main[g].sort(key=lambda kv: sort_key_for_channel(kv[0], g, {}))
            grouped_full[g].sort(key=lambda kv: sort_key_for_channel(kv[0], g, {}))
            continue
        grouped_main[g].sort(
            key=lambda kv: (
                0 if alive_map.get(kv[0]) else 1,
                sort_key_for_channel(kv[0], g, {}),
            )
        )
        grouped_full[g].sort(
            key=lambda kv: (
                0 if alive_map.get(kv[0]) else 1,
                sort_key_for_channel(kv[0], g, {}),
            )
        )

    order = [g for g in order if g in grouped_main] + [
        g for g in grouped_main if g not in order
    ]

    log("== 5/5 输出 ==")
    # 精选白名单：只保留实测可播的频道，避免用户点开一片转圈
    wl_path = ROOT / "config" / "verified_channels.json"
    whitelist: set[str] = set()
    if args.strict_featured:
        whitelist = {n for n, es in by_name.items() if any(e.verified for e in es)}
        wl_path.write_text(json.dumps(sorted(whitelist), ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"  严格模式：实测可播 {len(whitelist)} 个频道，白名单已更新")
    elif wl_path.exists():
        try:
            whitelist = set(json.loads(wl_path.read_text(encoding="utf-8")))
            log(f"  精选白名单 {len(whitelist)} 个频道")
        except Exception:
            whitelist = set()
    pinned_names = {n for n, es in by_name.items() if any(e.source_id == "pinned" for e in es)}

    featured: dict[str, list] = {}
    for g in order:
        items = grouped_main.get(g) or []
        if whitelist:
            # 白名单兜底 + 本次探测通过的新频道也放行，保证源里新增的台能自动进来
            items = [
                x for x in items
                if x[0] in whitelist or x[0] in pinned_names or alive_map.get(x[0])
            ]
        if not items:
            continue
        if g in FEATURED_ALWAYS:
            featured[g] = items
        elif g in FEATURED_LIMIT:
            featured[g] = items[: FEATURED_LIMIT[g]]
    featured_order = [g for g in order if g in featured]

    n1 = write_txt(OUT_DIR / "live.txt", featured, featured_order)
    n2 = write_txt(OUT_DIR / "live_full.txt", grouped_full, order)
    n3 = write_m3u(OUT_DIR / "live.m3u", featured, featured_order, logos)
    n4 = write_m3u(OUT_DIR / "live_full.m3u", grouped_full, order, logos)

    total_channels = sum(len(v) for v in grouped_main.values())
    featured_channels = sum(len(v) for v in featured.values())
    total_lines = sum(len(u) for v in grouped_full.values() for _, u in v)
    stat = {
        "updated": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
        "channels": total_channels,
        "channels_featured": featured_channels,
        "lines_full": total_lines,
        "groups": {g: len(featured.get(g, [])) for g in featured_order},
        "groups_full": {g: len(grouped_main[g]) for g in order},
        "sources": src_stats,
        "probe": {"mode": args.probe, "active": probe_active},
        "build_seconds": round(time.time() - t_start, 1),
    }
    (OUT_DIR / "stats.json").write_text(json.dumps(stat, ensure_ascii=False, indent=2), encoding="utf-8")

    log(f"  精选 {featured_channels} 个频道 / 全量 {total_channels} 个频道，线路 {total_lines} 条")
    for g in order:
        mark = "✓" if g in featured else " "
        shown = len(featured.get(g, []))
        log(f"   {mark} {g:<10} 精选{shown:>4} / 全量{len(grouped_main[g]):>4}")
    log(f"完成，用时 {time.time() - t_start:.1f}s")


if __name__ == "__main__":
    main()
