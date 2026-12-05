"""自检：验证输出列表里每个频道的线路可用性

用法:
    python scripts/check.py                 # 检查 output/live.txt
    python scripts/check.py --file output/live_full.txt --first-only
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe import probe_one  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def read_txt(path: Path):
    channels = []
    group = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.endswith(",#genre#"):
            group = line[: -len(",#genre#")]
            continue
        if "," not in line:
            continue
        name, rest = line.split(",", 1)
        urls = [u for u in rest.split("#") if u.strip()]
        if name and urls:
            channels.append((group, name.strip(), urls))
    return channels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(ROOT / "output" / "live.txt"))
    ap.add_argument("--first-only", action="store_true", help="只测每条频道的第一路")
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--timeout", type=float, default=4.0)
    args = ap.parse_args()

    channels = read_txt(Path(args.file))
    tasks = []
    for gi, (g, name, urls) in enumerate(channels):
        use = urls[:1] if args.first_only else urls
        for ui, u in enumerate(use):
            tasks.append((gi, ui, name, u))

    print(f"频道 {len(channels)} 个，待测线路 {len(tasks)} 条 …")
    results = {}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(probe_one, u, args.timeout): (gi, ui, name, u) for gi, ui, name, u in tasks}
        for f in futs:
            pass
        for f, meta in futs.items():
            results[(meta[0], meta[1])] = f.result()

    by_channel = defaultdict(list)
    for (gi, ui), r in results.items():
        by_channel[gi].append(r)

    first_ok = 0
    any_ok = 0
    for gi, (g, name, urls) in enumerate(channels):
        rs = by_channel.get(gi, [])
        if rs and rs[0].ok:
            first_ok += 1
        if any(r.ok for r in rs):
            any_ok += 1

    ok_lat = [r.latency for r in results.values() if r.ok and r.latency is not None]
    print(f"\n首路可用: {first_ok}/{len(channels)} = {first_ok / max(1, len(channels)):.0%}")
    print(f"任一可用: {any_ok}/{len(channels)} = {any_ok / max(1, len(channels)):.0%}")
    if ok_lat:
        ok_lat.sort()
        p50 = ok_lat[len(ok_lat) // 2]
        p90 = ok_lat[int(len(ok_lat) * 0.9) - 1]
        print(f"可用线路延迟: 中位数 {p50}ms, P90 {p90}ms, 平均 {sum(ok_lat) // len(ok_lat)}ms")

    bad = [(channels[gi][1], rs) for gi, rs in by_channel.items() if not any(r.ok for r in rs)]
    if bad:
        print(f"\n全部不可用频道 {len(bad)} 个（前 30）:")
        for name, rs in bad[:30]:
            err = rs[0].error or rs[0].status
            print(f"  - {name}  [{err}]")


if __name__ == "__main__":
    main()
