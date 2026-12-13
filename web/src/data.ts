// Données exportées par le collecteur (python -m pubg_zones export). Voir docs/SPEC.md, « Export pour le site ».

export type Phase = [x: number, y: number, r: number, t: number, alive: number] // x, y, r en 0-1

export interface Match {
  id: string
  date: string // « AAAA-MM-JJ HH:MM », UTC
  type: 's' | 't' // scrim ou tournoi
  fpp: 0 | 1
  shard: string
  phases: Phase[]
}

export interface MapInfo {
  map: string
  name: string
  size_cm: number
  count: number
  scrims: number
  tournois: number
  latest: string
  image: string
  mask: string
  file: string
}

export interface Score {
  known: number
  target: number
  n_test: number
  gain_rules: number
  gain_neighbors: number
  rules: { dist_m: number; hit50: number; area50_km2: number }
}

export interface RuleCheck {
  rule: string
  scope: string
  n: number
  seen: string | number
  expected: string
  ok: boolean
}

export interface MapData {
  map: string
  name: string
  size_cm: number
  count: number
  generated_at: string
  scores: Score[]
  rules_check: RuleCheck[]
  matches: Match[]
}

const BASE = `${import.meta.env.BASE_URL}data/`

export const url = (path: string) => BASE + path

export async function loadIndex(): Promise<{ generated_at: string; maps: MapInfo[] }> {
  const r = await fetch(url('maps.json'))
  if (!r.ok) throw new Error(`maps.json : HTTP ${r.status}`)
  return r.json()
}

const cache = new Map<string, Promise<MapData>>()

export function loadMap(info: MapInfo): Promise<MapData> {
  if (!cache.has(info.map)) {
    cache.set(
      info.map,
      fetch(url(info.file)).then((r) => {
        if (!r.ok) throw new Error(`${info.file} : HTTP ${r.status}`)
        return r.json()
      }),
    )
  }
  return cache.get(info.map)!
}

export interface Filters {
  type: 'all' | 's' | 't'
  persp: 'all' | 'tpp' | 'fpp'
  days: number // 0 = toute la période
}

export function applyFilters(data: MapData, f: Filters): Match[] {
  const last = data.matches.length ? data.matches[data.matches.length - 1].date : ''
  const since = f.days && last ? shiftDays(last, -f.days) : ''
  return data.matches.filter(
    (m) =>
      (f.type === 'all' || m.type === f.type) &&
      (f.persp === 'all' || (f.persp === 'fpp') === (m.fpp === 1)) &&
      (!since || m.date >= since),
  )
}

function shiftDays(date: string, days: number): string {
  const d = new Date(date.replace(' ', 'T') + ':00Z')
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 16).replace('T', ' ')
}
