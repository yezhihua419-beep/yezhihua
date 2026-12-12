# -*- coding: utf-8 -*-
"""
把 builtin.json 里已有的「线上补充 · Sports」这类英文分组名改成中文。

只跑一次的一次性迁移：refresh_tv.py 以后生成的条目直接就是中文，
所以再跑这个脚本会显示「没有需要改的」。
"""
import json

CN = {
    "Sports": "体育", "News": "新闻", "Documentary": "纪实", "Movies": "电影",
    "Kids": "儿童", "Entertainment": "娱乐", "Music": "音乐", "Culture": "文化",
    "Education": "教育", "Lifestyle": "生活", "Religious": "宗教", "Weather": "天气",
    "Shopping": "购物", "Travel": "旅行", "Science": "科教", "Auto": "汽车",
    "Cooking": "美食", "Family": "家庭", "Animation": "动画", "Series": "剧集",
}

P = "tv/builtin.json"

d = json.load(open(P, encoding="utf-8"))
w = d["lists"]["builtin:world"]
n = 0
for en, cn in CN.items():
    old = 'group-title="线上补充 · %s"' % en
    if old in w:
        n += w.count(old)
        w = w.replace(old, 'group-title="线上补充 · %s"' % cn)

if not n:
    print("没有需要改的分组名")
else:
    d["lists"]["builtin:world"] = w
    d["version"] = int(d["version"]) + 1
    with open(P, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("改了 %d 条分组名，version -> %s" % (n, d["version"]))
