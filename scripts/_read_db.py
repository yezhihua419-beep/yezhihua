import sqlite3, os, sys

p = os.path.expandvars(r"%TEMP%\hs.db")
con = sqlite3.connect(p)
cur = con.cursor()
print("--- tv_playlists ---")
for row in cur.execute("select id,url,enabled,last_at,last_result,fail_count from tv_playlists"):
    print(row)
print("--- world 组频道数 ---")
for row in cur.execute("select group_name,count(*) from tv_channels group by group_name order by 2 desc limit 12"):
    print(row)
print("--- 线上补充 频道 ---")
for row in cur.execute("select name from tv_channels where group_name like '%线上补充%' limit 40"):
    print(" ", row[0])
print("频道总数", cur.execute("select count(*) from tv_channels").fetchone()[0])
print("线路总数", cur.execute("select count(*) from tv_streams").fetchone()[0])
