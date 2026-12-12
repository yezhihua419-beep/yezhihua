#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给「只有一条线路」的台补备用地址（只增不删）。

问题：内置清单 188 个台里有 157 个只有一条线。那一条挂了，这个台就彻底看不了，
客户端的「换线兜底」根本没有第二条可选 —— 这是「所有线路都播不了」最直接的结构性原因。

做法：
  1. 统计每个台（canon 名）在所有清单里已有的地址条数；
  2. 只挑「恰好 1 条」的台当目标（已有 2 条以上的不碰，避免越堆越乱）；
  3. 去 iptv-org 全量索引里按 canon 名**完全相等**地找同名台的其它地址（URL 去重）；
  4. 探通（列表 → 分片 → 分片有料）才追加，追加到 builtin:world，
     分组「线上补充 · 备用」，台名用**原清单里的名字**；
  5. version +1。

严格的地方：**名字必须 canon 后完全相等**。宁可漏，不可错配 ——
把别家的「新闻综合」挂到本地台名下，比没有备用线路更糟：用户会以为台换了内容。

用法：
  python scripts/add_backups.py --dry-run
  python scripts/add_backups.py
"""

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

from refresh_tv import (
    BAD_TAGS,
    GROUP_CN,
    PROGRAM_HINTS,
    UA,
    canon,
    fetch,
    load_blocklist,
    parse_m3u,
    probe,
)

# 本机（广电家宽）直连 GitHub 会超时，gh-proxy 能通；Actions 上直连也没问题，
# 所以三个都留着，谁先通用谁。
UPSTREAM = [
    "https://iptv-org.github.io/iptv/index.m3u",
    "https://gh-proxy.com/https://raw.githubusercontent.com/iptv-org/iptv/master/index.m3u",
    "https://fastly.jsdelivr.net/gh/iptv-org/iptv@master/index.m3u",
    "https://raw.githubusercontent.com/iptv-org/iptv/master/index.m3u",
]

GROUP_TAG = "线上补充 · 备用"


def load_upstream():
    for u in UPSTREAM:
        for _ in (1, 2):
            try:
                text = fetch(u, limit=8_000_000, timeout=60).decode("utf-8", "ignore")
                if "#EXTM3U" in text:
                    print("上游 %s：%d 条" % (u, text.count("#EXTINF")))
                    return text
            except Exception as e:
                print("上游失败 %s：%s" % (u, str(e)[:60]))
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="tv/builtin.json")
    ap.add_argument("--max-backup", type=int, default=6, help="一轮最多给几个台补线")
    ap.add_argument("--max-probe", type=int, default=60, help="一轮最多探测多少条候选")
    ap.add_argument("--per-channel", type=int, default=3, help="每个台最多试几条候选")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    with open(a.json, encoding="utf-8") as f:
        doc = json.load(f)
    lists = doc.setdefault("lists", {})
    world_key = "builtin:world"
    if world_key not in lists:
        print("没有 %s，退出" % world_key)
        return 0

    # 1) 每个 canon 名 → 原始名 / 已有地址
    name_of, urls_of = {}, {}
    for text in lists.values():
        for name, _attrs, url in parse_m3u(text):
            c = canon(name)
            if not c:
                continue
            name_of.setdefault(c, name)
            urls_of.setdefault(c, set()).add(url)

    targets = {c for c, us in urls_of.items() if len(us) == 1}
    print("单线台 %d 个（总台数 %d）" % (len(targets), len(urls_of)))
    if not targets:
        return 0

    up = load_upstream()
    if not up:
        print("所有上游都拉不到，退出")
        return 0

    # 2) 候选：canon 完全相等、URL 没在库里出现过
    all_urls = {u for us in urls_of.values() for u in us}
    block = load_blocklist()
    cand = {}
    for name, attrs, url in parse_m3u(up):
        if not url.startswith("http"):
            continue
        c = canon(name)
        if c not in targets:
            continue
        if url in urls_of[c] or url in all_urls:
            continue
        low = name.lower()
        if any(t in low for t in BAD_TAGS):
            continue
        if any(h in " " + low + " " for h in PROGRAM_HINTS):
            continue
        if any(b in low for b in block):
            continue
        if re.search(r"\(\s*(19|20)\d{2}\s*\)", name) or re.search(r"\b(season|episode|ep\.)\s*\d+", low):
            continue
        if any(k in url for k in ("youtube", "twitch", "dailymotion")):
            continue
        cand.setdefault(c, []).append((name, attrs, url))

    if not cand:
        print("没有找到任何同名台的备用地址")
        return 0

    # 每个台按 iptv-org 里的出现顺序取前 per_channel 条，总数受 max_probe 限制
    flat = []
    for c in sorted(cand):
        for i, item in enumerate(cand[c][: a.per_channel]):
            flat.append((c, i, item))
    flat = flat[: a.max_probe]
    print("候选 %d 条，覆盖 %d 个单线台（探测上限 %d）" % (len(flat), len({x[0] for x in flat}), len(flat)))

    # 3) 探测：每个台只认第一条通过的
    best = {}
    with ThreadPoolExecutor(max_workers=20) as ex:
        futs = {ex.submit(probe, it[2][2]): it for it in flat}
        for fut in as_completed(futs):
            ok, why = fut.result()
            if not ok:
                continue
            c, i, item = futs[fut]
            if c not in best or i < best[c][0]:
                best[c] = (i, item, why)

    picked = sorted(best.items(), key=lambda kv: kv[1][0])[: a.max_backup]
    if not picked:
        print("这一轮没有探测通过的备用线路")
        return 0

    add = []
    for c, (_i, (name, attrs, url), why) in picked:
        orig = name_of.get(c) or name
        tid = (attrs.get("tvg-id") or "").strip()
        logo = (attrs.get("tvg-logo") or "").strip()
        ext = "#EXTINF:-1"
        if tid:
            ext += ' tvg-id="%s"' % tid
        if logo:
            ext += ' tvg-logo="%s"' % logo
        ext += ' group-title="%s",%s' % (GROUP_TAG, orig)
        add.append(ext)
        add.append(url)
        print("  + [%s] %s  ← %s" % (why, orig, url[:70]))

    if a.dry_run:
        print("dry-run：以上 %d 条不会写入" % len(picked))
        return 0

    world = lists[world_key]
    if not world.endswith("\n"):
        world += "\n"
    world += "\n".join(add) + "\n"
    lists[world_key] = world
    doc["version"] = int(doc.get("version") or 0) + 1
    doc["updated"] = date.today().isoformat()

    with open(a.json, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("已写入：给 %d 个单线台补了备用地址，version → %s" % (len(picked), doc["version"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
