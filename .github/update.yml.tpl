name: 自动更新直播源

on:
  schedule:
    # 每 6 小时跑一次（UTC 时间，对应北京时间 02/08/14/20 点）
    - cron: "0 18,0,6,12 * * *"
  workflow_dispatch:
    inputs:
      probe:
        description: "探测模式"
        required: false
        default: "loose"
        type: choice
        options: [off, loose, strict]
  push:
    branches: [main]
    paths:
      - "config/**"
      - "scripts/**"
      - ".github/workflows/update.yml"

permissions:
  contents: write

concurrency:
  group: build-live
  cancel-in-progress: false

jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 25

    steps:
      - name: 检出仓库
        uses: actions/checkout@v4

      - name: 安装 Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: 构建直播源
        env:
          PROBE_MODE: ${{ github.event.inputs.probe || 'loose' }}
        run: |
          python scripts/build.py \
            --probe "$PROBE_MODE" \
            --max-per-channel 4 \
            --max-full 8 \
            --workers 64 \
            --timeout 3

      - name: 结果校验
        run: |
          python - <<'PY'
          import json, pathlib, sys
          out = pathlib.Path("output")
          for f in ("live.txt", "live.m3u", "live_full.txt", "stats.json"):
              p = out / f
              if not p.exists() or p.stat().st_size == 0:
                  sys.exit(f"缺少产物: {f}")
          stat = json.loads((out / "stats.json").read_text(encoding="utf-8"))
          n = stat["channels_featured"]
          print(f"精选频道 {n} 个，全量 {stat['channels']} 个")
          if n < 60:
              sys.exit(f"频道数异常偏低: {n}")
          txt = (out / "live.txt").read_text(encoding="utf-8")
          if "赣州" not in txt:
              sys.exit("赣州频道丢失")
          print("校验通过")
          PY

      - name: 提交更新
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add output data
          if git diff --staged --quiet; then
            echo "本次无变化"
            exit 0
          fi
          git commit -m "chore: 自动更新直播源 $(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M')"
          git push
