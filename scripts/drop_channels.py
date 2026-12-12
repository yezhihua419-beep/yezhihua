# -*- coding: utf-8 -*-
"""
从 tv/builtin.json 的 world 清单里删掉指定名字的台（手动兜底用）。

  python scripts/drop_channels.py                    # 按 scripts/blocklist.txt 清
  python scripts/drop_channels.py "某个台" "另一个"   # 按命令行给的名字清

只动 world 那一份，别的清单不碰。
"""
import json
import sys

P = "tv/builtin.json"


def keys_from_blocklist():
    out = []
    try:
        with open("scripts/blocklist.txt", encoding="utf-8") as f:
            for raw in f:
                s = raw.strip()
                if not s or s.startswith("#"):
                    continue
                s = s.split("#", 1)[0].strip()
                if s:
                    out.append(s)
    except FileNotFoundError:
        pass
    return out


def main():
    drop = [d.lower() for d in (sys.argv[1:] or keys_from_blocklist())]
    if not drop:
        print("没有要删的名字")
        return 0

    d = json.load(open(P, encoding="utf-8"))
    lines = d["lists"]["builtin:world"].splitlines()
    out, dropped, i = [], [], 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXTINF") and any(k in line.lower() for k in drop):
            dropped.append(line.split(",", 1)[-1])
            i += 2          # EXTINF + 紧跟的地址行
            continue
        out.append(line)
        i += 1

    if not dropped:
        print("world 里没有命中这些名字的台")
        return 0

    d["lists"]["builtin:world"] = "\n".join(out).rstrip() + "\n"
    d["version"] = int(d["version"]) + 1
    with open(P, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("删掉 %d 条：%s" % (len(dropped), dropped))
    print("version ->", d["version"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
