# IPTV Live · 自动更新的电视直播源

给**影视仓 / TVBox** 用的直播源，每 6 小时自动抓取、去重、测速、分类。
重点做了**江西赣州本地台**，市级 3 套 + 章贡 + 赣县共 5 个，实测首包 50ms。

---

## 一、订阅地址（复制其中一个）

**首选（国内快，实时回源）**

```
https://ghfast.top/https://raw.githubusercontent.com/twh808/iptv-live/main/output/live.txt
```

**备用线路**

```
https://raw.gitmirror.com/twh808/iptv-live/main/output/live.txt
https://gh-proxy.com/https://raw.githubusercontent.com/twh808/iptv-live/main/output/live.txt
https://raw.githubusercontent.com/twh808/iptv-live/main/output/live.txt
```

**m3u 格式**（部分播放器用得上，把上面地址里的 `live.txt` 换成 `live.m3u`）

**全量版**（1575 个频道，含各县市小台，列表较长）

```
https://ghfast.top/https://raw.githubusercontent.com/twh808/iptv-live/main/output/live_full.txt
```

> 建议先用 `live.txt`。它只保留央视频道、卫视、赣州、江西、体育、影视、少儿、纪录、新闻、港澳台这几类，打开快、不臃肿。

---

## 二、影视仓怎么加

1. 打开影视仓，进 **设置**（右上角齿轮）
2. 找到 **直播** → **直播源**（有的版本叫「接口设置 → 直播源」）
3. 点 **添加**，名称随便填（比如「自动源」），地址粘贴上面任意一条
4. 返回首页，进 **直播**，等列表加载完即可

加载不出来就换一条订阅地址，多半是那条 CDN 被限速了。

---

## 三、频道覆盖

| 分组 | 数量 | 说明 |
|---|---|---|
| 央视频道 | 30 | CCTV-1～17、CCTV-5+、CGTN 各语种 |
| 卫视频道 | 46 | 全国省级卫视 + 深圳/厦门/大湾区/三沙等 |
| **赣州频道** | 5 | **赣州新闻综合、赣州公共、赣州教育、章贡综合、赣县综合** |
| 江西频道 | 15 | 江西台各频道 + 南昌/上饶/萍乡/新余/抚州等地市台 |
| 体育频道 | 34 | |
| 影视剧场 | 60 | |
| 少儿频道 | 33 | |
| 纪录频道 | 9 | |
| 新闻频道 | 30 | |
| 港澳台 | 9 | |

每个频道默认给 **4 条线路**，第一条打不开就在播放器里切下一条（影视仓长按频道或播放中按菜单键可以换线）。

### 关于赣州台为什么快

赣州这 5 个台，加上央视 1～13、CCTV-5+ 和 16 个卫视，走的是**赣州本地 IPTV 网关**（`115.150.63.77:9902`），实测首包 50–70ms、未加密 TS 流、1080i 画质。
它只对江西本地网络友好，外地可能连不上，所以公网源会自动作为备用线路兜底。

---

## 四、本地跑 / 自己改

```bash
# 需要 Python 3.9+，无第三方依赖
git clone https://github.com/twh808/iptv-live.git
cd iptv-live

# 严格模式：逐条测速，打不开的直接剔除（适合在自己电脑上跑一份精准列表）
python scripts/build.py --probe strict

# 快速生成，不测速
python scripts/build.py --probe off

# 自检：看看生成结果里有多少频道真能打开
python scripts/check.py
```

产物在 `output/`：

- `live.txt` — 影视仓主订阅（txt 格式）
- `live.m3u` — m3u 格式
- `live_full.txt` / `live_full.m3u` — 全量版
- `stats.json` — 本次构建统计

### 加自己的台

编辑 `config/pinned.json`，照着已有格式加一条，push 后 Actions 会自动带上：

```json
{
  "name": "南康综合",
  "group": "赣州频道",
  "aliases": ["南康电视台", "南康一套"],
  "urls": ["http://你的源地址.m3u8"]
}
```

`aliases` 里的名字会自动合并到同一个频道下，变成备用线路。

### 换源 / 调优先级

`config/sources.json`，`priority` 越大越优先。`enabled: false` 可以临时停用某个源。

---

## 五、它是怎么工作的

```
每 6 小时 GitHub Actions 触发
        ↓
抓取 11 个公开源（GitHub / Gitee）
        ↓
频道名归一化：CCTV-1 / CCTV1 / 中央1套 → CCTV-1 综合
        ↓
同频道同地址去重，黑名单过滤
        ↓
并发探测每条线路（首包延迟 + 是否真能拉到 m3u8）
        ↓
按「源优先级 + 画质 + 实测延迟 + 历史健康分」打分排序
        ↓
输出 live.txt / live.m3u，自动 commit
```

几个细节：

- **源缓存回退**：某个源抓取失败时，自动用上次缓存的副本，不会因为一个源挂掉就少一堆台
- **探测自适应**：如果整体可用率低于 25%（比如在境外服务器上跑），说明探测环境不代表你的网络，此时只记录不排序，避免误杀
- **健康分**：`data/health.json` 记录每条线路连续失败次数，长期失效的线路会自然沉底

---

## 六、常见问题

**订阅加载失败 / 一直转圈**
换一条订阅地址。`raw.githubusercontent.com` 在国内经常超时，优先用 `ghfast.top` 或 `raw.gitmirror.com`。

**某个台黑屏**
先切线路。四条都不行说明这个源确实挂了，等下一轮自动更新（最多 6 小时），或者本地跑一次 `--probe strict` 看最新情况。

**想只保留央视和赣州**
编辑 `scripts/build.py` 里的 `FEATURED_ALWAYS`，只留 `{"央视频道", "赣州频道"}`。

**Actions 会跑失败吗**
单个源超时不会导致失败；只有产物为空或频道数低于 60 才会报错，避免把坏数据推上去。

---

## 七、免责声明

本项目只做**公开网络直播源的聚合与格式转换**，不存储、不转播、不破解任何内容。
所有频道版权归原电视台所有，仅供个人学习与测试使用，请在 24 小时内删除。
如有侵权，请开 issue，会立即移除相关源。
