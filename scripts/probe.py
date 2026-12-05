"""并发探测直播源可用性与首包延迟"""
from __future__ import annotations

import socket
import ssl
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SKIP_SCHEMES = ("rtp://", "udp://", "rtsp://", "p3p://", "mitv://")


@dataclass
class ProbeResult:
    url: str
    ok: bool
    latency: int | None = None
    status: int | None = None
    kind: str = ""
    error: str = ""
    speed: float = 0.0  # KB/s，仅 TS 直连有意义


def probe_one(url: str, timeout: float = 4.0) -> ProbeResult:
    if url.lower().startswith(SKIP_SCHEMES):
        return ProbeResult(url=url, ok=False, kind="skip", error="scheme-skip")

    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            head = r.read(2048)
            dt = int((time.perf_counter() - t0) * 1000)
            ctype = (r.headers.get("Content-Type") or "").lower()
            ok = r.status in (200, 206) and len(head) > 0
            kind = "hls" if (b"#EXTM3U" in head or "mpegurl" in ctype or url.lower().endswith(".m3u8")) else "raw"
            if b"#EXTM3U" not in head and url.lower().endswith(".m3u8"):
                ok = False
                kind = "bad-playlist"
            speed = 0.0
            # TS 直连额外测 0.8 秒下载量，用于识别"能连但码率不够会卡"的源
            if ok and kind == "raw":
                t1 = time.perf_counter()
                got = len(head)
                try:
                    while time.perf_counter() - t1 < 0.8:
                        chunk = r.read(65536)
                        if not chunk:
                            break
                        got += len(chunk)
                        if got > 512 * 1024:
                            break
                except Exception:  # noqa: BLE001
                    pass
                el = max(time.perf_counter() - t1, 0.001)
                speed = round(got / el / 1024, 1)
            return ProbeResult(url=url, ok=ok, latency=dt, status=r.status, kind=kind, speed=speed)
    except urllib.error.HTTPError as e:
        dt = int((time.perf_counter() - t0) * 1000)
        return ProbeResult(url=url, ok=False, latency=dt, status=e.code, error=f"http-{e.code}")
    except (urllib.error.URLError, socket.timeout, TimeoutError, ssl.SSLError, ConnectionError, OSError) as e:
        dt = int((time.perf_counter() - t0) * 1000)
        return ProbeResult(url=url, ok=False, latency=dt, error=type(e).__name__)
    except Exception as e:  # noqa: BLE001
        return ProbeResult(url=url, ok=False, error=type(e).__name__)


def probe_many(urls, workers: int = 32, timeout: float = 4.0, progress=None):
    results: dict[str, ProbeResult] = {}
    total = len(urls)
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(probe_one, u, timeout): u for u in urls}
        for f in as_completed(futs):
            r = f.result()
            results[r.url] = r
            done += 1
            if progress and done % 50 == 0:
                progress(done, total)
    return results
