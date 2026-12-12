# -*- coding: utf-8 -*-
"""从 tv/builtin.json 的 world 清单里删掉指定名字的台（手动兜底用）。"""
import json
import sys

DROP = ["American Ninja Warrior", "AntenaPlay Events"]

p = "tv/builtin.json"
d = json.load(open(p, encoding="utf-8"))
lines = d["lists"]["builtin:world"].splitlines()
out, dropped, i = [], [], 0
while i < len(lines):
    line = lines[i]
    if line.startswith("#EXTINF") and any(k in line for k in DROP):
        dropped.append(line.split(",", 1)[-1])
        i += 2          # EXTINF + 紧跟的地址行
        continue
    out.append(line)
    i += 1
print("删掉:", dropped)
d["lists"]["builtin:world"] = "\n".join(out).rstrip() + "\n"
d["version"] = int(d["version"]) + 1
with open(p, "w", encoding="utf-8", newline="\n") as f:
    json.dump(d, f, ensure_ascii=False, indent=2)
    f.write("\n")
print("version ->", d["version"], "world 行数 ->", len([x for x in out if x.strip()]))
