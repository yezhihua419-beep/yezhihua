#!/usr/bin/env node
/**
 * 一次性探针：验证 GitHub 托管 runner 能否拿到 jrkan / websports 的数据。
 *
 * 只测连通性，不做解密：
 *   1. 列表脚本（阿里云 OSS，全球可达，理论上任何出口都能拉）
 *   2. 各播放入口页（play.sportsteam368.com 等，源码注释要求大陆/香港出口）
 *   3. 从入口页取到的线路页
 *
 * 任何一步的非 200 都原样打印出来，供判断是否需要改成自建 runner。
 */

const UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'

const LIST_URL = 'https://im-imgs-bucket.oss-accelerate.aliyuncs.com/index.js?t_5'
const HOME = 'https://www.jrkan.com/'
const PLAY_HOSTS = [
  'http://play.sportsteam368.com',
  'http://play.jgdhds.com',
  'http://play.sportsteam7777.com',
]

async function probe(url, { referer, timeout = 10000 } = {}) {
  const startedAt = Date.now()
  const headers = { 'User-Agent': UA, Accept: '*/*', 'Accept-Language': 'zh-CN,zh;q=0.9' }
  if (referer) headers.Referer = referer
  try {
    const res = await fetch(url, { headers, redirect: 'follow', signal: AbortSignal.timeout(timeout) })
    const text = await res.text()
    return { status: res.status, ms: Date.now() - startedAt, len: text.length, text }
  } catch (err) {
    return { status: 0, ms: Date.now() - startedAt, len: 0, text: '', error: String(err?.message || err) }
  }
}

function parseFirstMatches(script, max = 3) {
  const out = []
  for (const block of script.split(/<ul class="item play/).slice(1)) {
    const id = block.match(/getPlayUrl\("\w+",\s*"(\d{1,12})"\)/)?.[1]
    const time = block.match(/lab_time">(\d{2}-\d{2} \d{2}:\d{2})/)?.[1]
    const league = block.match(/lab_events"[^>]*><span class="name">([^<]*)/)?.[1]
    const home = block.match(/lab_team_home"><strong class="name">([^<]*)/)?.[1]
    const away = block.match(/lab_team_away"><strong class="name">([^<]*)/)?.[1]
    if (!id) continue
    out.push({ id, time, league: (league || '').trim(), home: (home || '').trim(), away: (away || '').trim() })
    if (out.length >= max) break
  }
  return out
}

function linePaths(html) {
  const cleaned = html.replace(/<!--[\s\S]*?-->/g, ' ')
  const paths = [...cleaned.matchAll(/\bdata-play="(\/[^"]+)"/g)].map((m) => m[1].replace(/&amp;/g, '&'))
  return [...new Set(paths)]
}

function wrappedPlayerUrl(html) {
  const base = html.match(/playerUrlBase64\s*:\s*"([A-Za-z0-9+/=]+)"/)?.[1]
  const param = html.match(/encodedStr\s*=\s*"([^"]+)"/)?.[1]
  if (!base || !param) return ''
  const prefix = Buffer.from(base, 'base64').toString().trim()
  return /^https?:\/\/[a-z0-9.-]+\/\S*[?&]id=$/i.test(prefix) ? `${prefix}${param}` : ''
}

function report(label, r) {
  const extra = r.error ? ` error=${r.error}` : ''
  console.log(`${label} => status=${r.status} ${r.ms}ms len=${r.len}${extra}`)
}

const ip = await probe('https://ipinfo.io/json', { timeout: 8000 })
let country = '?'
try {
  country = JSON.parse(ip.text).country || '?'
} catch {}
console.log(`runner egress country=${country} (ip probe status=${ip.status})`)
console.log(`node=${process.version} platform=${process.platform}`)
console.log('')

const list = await probe(LIST_URL, { referer: HOME, timeout: 15000 })
report('list', list)
if (list.status !== 200) {
  console.log('\n列表都拉不到，后面不用测了')
  process.exit(0)
}

const matches = parseFirstMatches(list.text)
console.log(`首屏场次: ${JSON.stringify(matches)}`)
if (!matches.length) {
  console.log('没解析出场次，列表结构可能变了')
  process.exit(0)
}

const id = matches[0].id
console.log('')
for (const host of PLAY_HOSTS) {
  const entryUrl = `${host}/play/steam${id}.html`
  const entry = await probe(entryUrl, { referer: HOME })
  report(`entry ${host}`, entry)
  if (entry.status !== 200) continue

  const paths = linePaths(entry.text)
  console.log(`  lines=${paths.length} ${JSON.stringify(paths.slice(0, 4))}`)
  if (!paths.length) continue

  const lineUrl = new URL(paths[0], entryUrl).href
  const line = await probe(lineUrl, { referer: entryUrl })
  report(`  line ${paths[0]}`, line)
  if (line.status !== 200) continue

  const player = wrappedPlayerUrl(line.text)
  console.log(`  player=${player ? player.slice(0, 120) : '(未解析到)'}`)
  if (!player) continue

  const page = await probe(player, { referer: lineUrl })
  report('  playerPage', page)
}
