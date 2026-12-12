#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动补充内置清单里的直播源（只增不删）。

跑在 GitHub Actions 上，每天一次：
  1. 读 tv/builtin.json，取出所有清单里已有的频道名；
  2. 拉 iptv-org 的全球清单，挑出「名字没出现过」的候选；
  3. 逐个探测：能下到播放列表、列表里真有分片、分片真下得回来，才算过；
  4. 通过的追加进 builtin:world（group-title="线上补充"），version 加一。

刻意不做的事：
  - 不删任何已有条目。GitHub runner 在海外机房，国内运营商 IPTV 源从那儿一律超时，
    自动删会把一堆家里能看的台删掉。死链交给客户端的换线兜底和失败冷却处理。
  - 不整份重排。只在文本末尾追加，diff 干净，出问题一眼能看出加了什么。

用法：
  python scripts/refresh_tv.py            # 真跑，改文件
  python scripts/refresh_tv.py --dry-run  # 只打印会加什么
"""

import argparse
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from urllib.parse import urljoin

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

# iptv-org 全球索引（约 1.1 万条，已做过一轮可用性筛选）
# 依次试：Pages 直连 → jsDelivr 镜像（国内和机房都稳一些）→ raw
UPSTREAM = [
    "https://iptv-org.github.io/iptv/index.m3u",
    "https://fastly.jsdelivr.net/gh/iptv-org/iptv@master/index.m3u",
    "https://raw.githubusercontent.com/iptv-org/iptv/master/index.m3u",
]

# 分类优先级：体育、新闻最缺，先补；其余按需
GROUP_ORDER = ["Sports", "News", "Documentary", "Movies", "Kids", "Entertainment"]

# iptv-org 的分类名翻成中文：新加进来的台分组名不能中英混排
GROUP_CN = {
    "Sports": "体育", "News": "新闻", "Documentary": "纪实", "Movies": "电影",
    "Kids": "儿童", "Entertainment": "娱乐", "Music": "音乐", "Culture": "文化",
    "Education": "教育", "Lifestyle": "生活", "Religious": "宗教", "Weather": "天气",
    "Shopping": "购物", "Travel": "旅行", "Science": "科教", "Auto": "汽车",
    "Cooking": "美食", "Family": "家庭", "Animation": "动画", "Series": "剧集",
}

MEDIA_EXT = (".mp4", ".mkv", ".flv", ".mov", ".avi", ".m4v", ".wmv")

# 名字里带这些的多半是「一档节目」而不是「一个台」，直播清单里不要
PROGRAM_HINTS = (" vs ", " vs. ", "full match", "replay", "highlights", "classic match")

# iptv-org 在台名后面打的标记：非全天、锁区、已下线，都不收
BAD_TAGS = ("[not 24/7]", "[geo-blocked]", "[offline]", "[defunct]", "[discontinued]", "[dead]")

BLOCKLIST = "scripts/blocklist.txt"


def load_blocklist():
    """人工累计的排除名单：一行一个片段，`#` 后面是注释。"""
    out = []
    try:
        with open(BLOCKLIST, encoding="utf-8") as f:
            for raw in f:
                s = raw.strip()
                if not s or s.startswith("#"):
                    continue
                s = s.split("#", 1)[0].strip().lower()
                if s:
                    out.append(s)
    except FileNotFoundError:
        pass
    return out


def fetch(url, limit=120_000, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit)


def canon(name):
    """把台名压成可比较的键：去括号注释、去画质后缀、去标点。"""
    n = name.lower()
    n = re.sub(r"[\(\[（【].*?[\)\]）】]", "", n)
    n = re.sub(r"\b(uhd|fhd|hd|sd|4k|8k|1080p?|720p?|540p?|hevc|h265|h264)\b", "", n)
    n = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", n)
    return n


def split_extinf(line):
    """
    切出 #EXTINF 行末尾的台名。
    属性区里的 UA 常带逗号（`http-user-agent="Mozilla/5.0 (X11; Linux) ... Safari/537.3"`），
    直接 split(',', 1) 会切在引号里，所以只认**引号外**的第一个逗号。
    """
    inq = False
    for i, ch in enumerate(line):
        if ch == '"':
            inq = not inq
        elif ch == "," and not inq:
            return line[:i], line[i + 1:].strip()
    return line, ""


def parse_m3u(text):
    """→ [(name, attrs, url)]"""
    out, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            head, name = split_extinf(line)
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', head))
            cur = (name, attrs)
        elif line.startswith("#"):
            continue
        else:
            if cur:
                out.append((cur[0], cur[1], line))
                cur = None
    return out


def probe(url, depth=0):
    """
    真探测：播放列表 → 有分片 → 分片能下回来且有料。
    master playlist 会下钻一层子列表：很多「节目点播」是把 VOD 挂在 master 后面，
    ENDLIST 只出现在子列表里，不下钻就会放过一堆录像。
    返回 (ok, 说明)。
    """
    if url.lower().split("?")[0].endswith(MEDIA_EXT):
        return False, "录像文件"
    try:
        data = fetch(url, limit=150_000, timeout=8)
    except Exception as e:
        return False, "列表失败 " + str(e)[:30]
    if len(data) < 20:
        return False, "列表为空"
    t = data.decode("utf-8", "ignore")
    if "#EXTM3U" not in t:
        return False, "不是 HLS"
    if "#EXT-X-ENDLIST" in t:
        return False, "点播回放"
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    if depth < 2 and any(l.startswith("#EXT-X-STREAM-INF") for l in lines):
        subs = [l for l in lines if not l.startswith("#")]
        if not subs:
            return False, "master 没有子流"
        return probe(urljoin(url, subs[0]), depth + 1)
    segs = [l for l in lines if not l.startswith("#")]
    if not segs:
        return False, "没有分片"
    seg = urljoin(url, segs[-1])
    try:
        d = fetch(seg, limit=200_000, timeout=8)
    except Exception as e:
        return False, "分片失败 " + str(e)[:30]
    if len(d) < 2000:
        return False, "分片太小 %dB" % len(d)
    ts_ok = d[0] == 0x47 and (len(d) < 400 or d[188] == 0x47)
    fmp4 = b"moof" in d[:128] or b"styp" in d[:128]
    return True, ("ts" if ts_ok else "fmp4" if fmp4 else "%dB" % len(d))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="tv/builtin.json")
    ap.add_argument("--max-new", type=int, default=8, help="一轮最多新增几个台")
    ap.add_argument("--max-probe", type=int, default=80, help="一轮最多探测多少个候选")
    ap.add_argument("--max-world", type=int, default=120, help="world 清单超过这个条数就不再新增")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    with open(a.json, encoding="utf-8") as f:
        doc = json.load(f)
    lists = doc.setdefault("lists", {})
    world_key = "builtin:world"
    if world_key not in lists:
        print("没有 %s，退出" % world_key)
        return 0
    world = lists[world_key]

    # 已有台名：所有清单一起算，避免同一个台换个清单重复进
    have = set()
    for text in lists.values():
        for name, _, _ in parse_m3u(text):
            c = canon(name)
            if c:
                have.add(c)
    have_urls = {u for text in lists.values() for _, _, u in parse_m3u(text)}
    world_lines = [l for l in world.splitlines() if l.strip()]

    if len(world_lines) >= a.max_world * 2:
        print("world 已有 %d 行（≥%d），本轮不新增" % (len(world_lines), a.max_world * 2))
        return 0

    # 拉上游（每个地址试两次：国内直连 GitHub 的域名时通时断）
    up_text, up_url = "", ""
    for u in UPSTREAM:
        for attempt in (1, 2):
            try:
                up_text = fetch(u, limit=8_000_000, timeout=60).decode("utf-8", "ignore")
                if "#EXTM3U" in up_text:
                    up_url = u
                    break
            except Exception as e:
                print("上游失败 %s（第 %d 次）：%s" % (u, attempt, e))
        if up_url:
            break
    if not up_text:
        print("所有上游都拉不到，退出")
        return 0
    print("上游 %s：%d 条" % (up_url, up_text.count("#EXTINF")))

    # 候选：名字没出现过、地址没出现过、是 m3u8、同 tvg-id 只留一条
    def rank(g):
        g = (g or "").strip()
        try:
            return GROUP_ORDER.index(g)
        except ValueError:
            return len(GROUP_ORDER)

    block = load_blocklist()
    seen_id, cand = set(), []
    for name, attrs, url in parse_m3u(up_text):
        if not url.startswith("http"):
            continue
        c = canon(name)
        if not c or c in have or url in have_urls:
            continue
        tid = (attrs.get("tvg-id") or "").strip()
        # 没有 tvg-id 的多半是「单个节目 / 活动流」而不是电视台
        if not tid:
            continue
        low = name.lower()
        # iptv-org 的标记：非全天 / 锁区 / 已下线
        if any(t in low for t in BAD_TAGS):
            continue
        # 节目/赛事回放类的命名
        if any(h in " " + low + " " for h in PROGRAM_HINTS):
            continue
        if any(b in low for b in block):
            continue
        # 剧集/赛季/年份类命名，也是节目不是台
        if re.search(r"\(\s*(19|20)\d{2}\s*\)", name) or re.search(r"\b(season|episode|ep\.)\s*\d+", low):
            continue
        if tid in seen_id:
            continue
        bad = any(k in url for k in ("youtube", "twitch", "dailymotion"))
        if bad:
            continue
        seen_id.add(tid)
        cand.append((rank(attrs.get("group-title")), name, attrs, url))

    cand.sort(key=lambda x: x[0])
    cand = cand[:a.max_probe]
    print("候选 %d 个待探测（优先体育/新闻）" % len(cand))

    passed = []
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs = {ex.submit(probe, c[3]): (i, c) for i, c in enumerate(cand)}
        for fut in as_completed(futs):
            ok, why = fut.result()
            if ok:
                i, c = futs[fut]
                passed.append((i, c, why))
    # 按候选原有顺序取前 N 个：并发完成的先后是随机的，用完成顺序会导致每轮加进来的台不一样
    passed.sort(key=lambda x: x[0])
    passed = passed[:a.max_new]

    if not passed:
        print("这一轮没有探测通过的新台")
        return 0

    add = []
    for _, (rk, name, attrs, url), why in passed:
        g = (attrs.get("group-title") or "").strip()
        g = GROUP_CN.get(g, g)
        tag = "线上补充 · " + g if g else "线上补充"
        logo = (attrs.get("tvg-logo") or "").strip()
        ext = '#EXTINF:-1'
        if logo:
            ext += ' tvg-logo="%s"' % logo
        ext += ' group-title="%s",%s' % (tag, name)
        add.append(ext)
        add.append(url)
        print("  + [%s] %s (%s)" % (why, name, url[:70]))

    if a.dry_run:
        print("dry-run：以上 %d 条不会写入" % len(passed))
        return 0

    if not world.endswith("\n"):
        world += "\n"
    world += "\n".join(add) + "\n"
    lists[world_key] = world
    doc["version"] = int(doc.get("version") or 0) + 1
    doc["updated"] = date.today().isoformat()

    with open(a.json, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("已写入：新增 %d 条，version → %s" % (len(passed), doc["version"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
