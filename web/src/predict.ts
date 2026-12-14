// Prévision par les règles du jeu, dans le navigateur. Même modèle que collector/pubg_zones/predict.py
// (rules_points) : toute modification de l'un doit être reportée dans l'autre.
//
// À partir du centre réel de la phase `known`, chaque phase suivante est tirée uniformément dans la place
// disponible (r[n] - r[n+1]), réduite par CENTER_SPREAD (phase 8 : 45 %, phase 9 : 0) ; un centre qui tombe
// dans l'eau est retiré. On obtient N centres possibles pour la phase cible, transformés en densité.

import type { MapData } from './data'

export const SAMPLES = 20000
const SMOOTH = 0.3 // largeur du noyau, en part de l'écart-type des points
const TIE_BREAK = 0.2 // départage des endroits également probables : 20 % de moins au bord de la fenêtre
const GRID = 160 // cases de la fenêtre de densité, par côté
const H_MIN = 0.0008 // largeur minimale du noyau, environ 6,5 m sur une carte de 8 km

export interface Rules {
  radii: number[] // rayon de chaque phase (index 0 = phase 1), en coordonnées 0-1
  spread: Record<number, number> // décalage maximal en part de la place disponible (1 si absent)
}

export function rulesFrom(data: MapData): Rules {
  // Les rayons sont fixes pour le profil actuel : ceux de la partie la plus longue suffisent.
  const longest = data.matches.reduce((a, m) => (m.phases.length > a.phases.length ? m : a))
  const spread: Record<number, number> = {}
  const cs = (data as unknown as { method?: { rules?: { center_spread?: Record<string, number> } } }).method?.rules
    ?.center_spread
  for (const [k, v] of Object.entries(cs ?? { 8: 0.45, 9: 0 })) spread[Number(k)] = v
  return { radii: longest.phases.map((p) => p[2]), spread }
}

/** Place disponible pour passer de la phase `phase - 1` à `phase` (1-indexée), règles comprises. */
export function room(rules: Rules, phase: number): number {
  const r = rules.radii
  return Math.max(r[phase - 2] - r[phase - 1], 0) * (rules.spread[phase] ?? 1)
}

/** Distance maximale entre le centre de la phase `known` et celui de la phase `target`. */
export function maxReach(rules: Rules, known: number, target: number): number {
  let d = 0
  for (let p = known + 1; p <= target; p++) d += room(rules, p)
  return d
}

export class WaterMask {
  private bits: Uint8Array
  private size: number

  constructor(bits: Uint8Array, size: number) {
    this.bits = bits
    this.size = size
  }

  static async load(src: string): Promise<WaterMask> {
    const img = new Image()
    img.src = src
    await img.decode()
    const c = document.createElement('canvas')
    c.width = img.width
    c.height = img.height
    const ctx = c.getContext('2d')!
    ctx.drawImage(img, 0, 0)
    const px = ctx.getImageData(0, 0, c.width, c.height).data
    const bits = new Uint8Array(c.width * c.height)
    for (let i = 0; i < bits.length; i++) bits[i] = px[i * 4] > 127 ? 1 : 0 // blanc = eau
    return new WaterMask(bits, c.width)
  }

  water(x: number, y: number): boolean {
    if (x < 0 || x > 1 || y < 0 || y > 1) return true
    const n = this.size
    return this.bits[Math.min(n - 1, Math.floor(y * n)) * n + Math.min(n - 1, Math.floor(x * n))] === 1
  }
}

/** Centres possibles de la phase `target`, à partir du centre (x, y) de la phase `known`. */
export function samplePoints(
  rules: Rules,
  mask: WaterMask | null,
  x: number,
  y: number,
  known: number,
  target: number,
  n = SAMPLES,
  rand: () => number = Math.random,
): Float64Array {
  const pts = new Float64Array(n * 2)
  for (let i = 0; i < n; i++) {
    let cx = x
    let cy = y
    for (let p = known + 1; p <= target; p++) {
      const rm = room(rules, p)
      if (rm === 0) continue
      for (let tries = 0; tries < 60; tries++) {
        const a = rand() * 2 * Math.PI
        const d = rm * Math.sqrt(rand())
        const nx = cx + Math.cos(a) * d
        const ny = cy + Math.sin(a) * d
        if (!mask || !mask.water(nx, ny)) {
          cx = nx
          cy = ny
          break
        }
      } // sans terre trouvée, le centre reste où il était
    }
    pts[i * 2] = cx
    pts[i * 2 + 1] = cy
  }
  return pts
}

export interface Density {
  x0: number // coin haut-gauche de la fenêtre, coordonnées 0-1
  y0: number
  size: number // côté de la fenêtre
  grid: number
  values: Float64Array // somme 1, index [y * grid + x]
  t50: number // seuil de densité de la région 50 %
  t90: number
  area50: number // part de la carte couverte par la région 50 %
  mode: [number, number] // point le plus probable
}

/** Densité (histogramme lissé par un noyau gaussien) sur une fenêtre carrée autour des points.
 * `from` : le centre connu. Quand plusieurs endroits sont également probables (tirage uniforme), la région à 50 %
 * n'est pas unique ; on retient alors la plus centrée sur ce point (léger départage, TIE_BREAK), au lieu de suivre
 * le bruit des tirages. */
export function density(pts: Float64Array, from?: [number, number]): Density {
  const n = pts.length / 2
  let minX = 1, maxX = 0, minY = 1, maxY = 0, sx = 0, sy = 0, sxx = 0, syy = 0
  for (let i = 0; i < n; i++) {
    const x = pts[i * 2], y = pts[i * 2 + 1]
    minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y)
    sx += x; sy += y; sxx += x * x; syy += y * y
  }
  const varx = sxx / n - (sx / n) ** 2
  const vary = syy / n - (sy / n) ** 2
  const sigma = Math.sqrt(Math.max((varx + vary) / 2, 0))
  const h = Math.max(H_MIN, sigma * SMOOTH)
  const size = Math.max(maxX - minX, maxY - minY) + 8 * h
  const x0 = (minX + maxX) / 2 - size / 2
  const y0 = (minY + maxY) / 2 - size / 2
  const cell = size / GRID
  const hist = new Float64Array(GRID * GRID)
  for (let i = 0; i < n; i++) {
    const gx = Math.min(GRID - 1, Math.max(0, Math.floor((pts[i * 2] - x0) / cell)))
    const gy = Math.min(GRID - 1, Math.max(0, Math.floor((pts[i * 2 + 1] - y0) / cell)))
    hist[gy * GRID + gx] += 1
  }
  const values = blur(hist, GRID, h / cell)
  if (from) {
    const half = size / 2
    for (let gy = 0; gy < GRID; gy++)
      for (let gx = 0; gx < GRID; gx++) {
        const d = Math.hypot(x0 + (gx + 0.5) * cell - from[0], y0 + (gy + 0.5) * cell - from[1])
        values[gy * GRID + gx] *= 1 - TIE_BREAK * Math.min(1, d / half)
      }
  }
  let total = 0
  for (const v of values) total += v
  let best = 0
  for (let i = 0; i < values.length; i++) {
    values[i] /= total
    if (values[i] > values[best]) best = i
  }
  const sorted = Float64Array.from(values).sort().reverse()
  let cum = 0, t50 = 0, t90 = 0, cells50 = 0
  for (let i = 0; i < sorted.length; i++) {
    cum += sorted[i]
    if (!t50 && cum >= 0.5) { t50 = sorted[i]; cells50 = i + 1 }
    if (!t90 && cum >= 0.9) { t90 = sorted[i]; break }
  }
  return {
    x0, y0, size, grid: GRID, values, t50, t90,
    area50: cells50 * cell * cell,
    mode: [x0 + ((best % GRID) + 0.5) * cell, y0 + (Math.floor(best / GRID) + 0.5) * cell],
  }
}

/** Flou gaussien séparable, sigma en cases. */
function blur(src: Float64Array, g: number, sigma: number): Float64Array {
  const rad = Math.max(1, Math.ceil(sigma * 3))
  const k = new Float64Array(rad * 2 + 1)
  for (let i = -rad; i <= rad; i++) k[i + rad] = Math.exp(-(i * i) / (2 * sigma * sigma))
  const tmp = new Float64Array(src.length)
  const out = new Float64Array(src.length)
  for (let y = 0; y < g; y++)
    for (let x = 0; x < g; x++) {
      let s = 0
      for (let i = -rad; i <= rad; i++) {
        const xx = x + i
        if (xx >= 0 && xx < g) s += src[y * g + xx] * k[i + rad]
      }
      tmp[y * g + x] = s
    }
  for (let y = 0; y < g; y++)
    for (let x = 0; x < g; x++) {
      let s = 0
      for (let i = -rad; i <= rad; i++) {
        const yy = y + i
        if (yy >= 0 && yy < g) s += tmp[yy * g + x] * k[i + rad]
      }
      out[y * g + x] = s
    }
  return out
}

/** Distances (en coordonnées 0-1) entre (x, y) et les points, aux quantiles demandés. */
export function distanceQuantiles(pts: Float64Array, x: number, y: number, qs: number[]): number[] {
  const n = pts.length / 2
  const d = new Float64Array(n)
  for (let i = 0; i < n; i++) d[i] = Math.hypot(pts[i * 2] - x, pts[i * 2 + 1] - y)
  d.sort()
  return qs.map((q) => d[Math.min(n - 1, Math.floor(q * n))])
}

// --- Risque selon la position ------------------------------------------------------------------
// Pour un endroit de la carte : la part des tirages où il se trouve dans la zone t (distance au centre ≤ rayon).

/** Tirages complets à partir du centre connu de la phase `known` : centres[t] pour t = known+1 … dernière phase. */
export function sampleChains(
  rules: Rules,
  mask: WaterMask | null,
  x: number,
  y: number,
  known: number,
  n = SAMPLES,
  rand: () => number = Math.random,
): Map<number, Float64Array> {
  const last = rules.radii.length
  const out = new Map<number, Float64Array>()
  for (let t = known + 1; t <= last; t++) out.set(t, new Float64Array(n * 2))
  for (let i = 0; i < n; i++) {
    let cx = x
    let cy = y
    for (let p = known + 1; p <= last; p++) {
      const rm = room(rules, p)
      if (rm > 0) {
        for (let tries = 0; tries < 60; tries++) {
          const a = rand() * 2 * Math.PI
          const d = rm * Math.sqrt(rand())
          const nx = cx + Math.cos(a) * d
          const ny = cy + Math.sin(a) * d
          if (!mask || !mask.water(nx, ny)) {
            cx = nx
            cy = ny
            break
          }
        }
      }
      const arr = out.get(p)!
      arr[i * 2] = cx
      arr[i * 2 + 1] = cy
    }
  }
  return out
}

/** Chances que le point (px, py) soit dans la zone de rayon r dont les centres possibles sont `centers`. */
export function chanceInside(centers: Float64Array, r: number, px: number, py: number): number {
  const n = centers.length / 2
  const r2 = r * r
  let k = 0
  for (let i = 0; i < n; i++) {
    const dx = centers[i * 2] - px
    const dy = centers[i * 2 + 1] - py
    if (dx * dx + dy * dy <= r2) k++
  }
  return k / n
}

export interface SafetyGrid {
  x0: number
  y0: number
  size: number
  grid: number
  values: Float32Array // chances 0-1, index [y * grid + x]
}

const SAFETY_GRID = 140
const SAFETY_SAMPLES = 5000 // sous-échantillon pour la carte ; les chances affichées en chiffres utilisent tout

/** Carte des chances d'être dans la zone de rayon r : chaque tirage « allume » les cases de son disque. */
export function safetyGrid(centers: Float64Array, r: number, cx: number, cy: number, reach: number): SafetyGrid {
  const g = SAFETY_GRID
  const size = 2 * (reach + r) * 1.04
  const x0 = cx - size / 2
  const y0 = cy - size / 2
  const cell = size / g
  const counts = new Float32Array(g * g)
  const total = Math.min(SAFETY_SAMPLES, centers.length / 2)
  const step = centers.length / 2 / total
  const rc = r / cell
  for (let s = 0; s < total; s++) {
    const i = Math.floor(s * step)
    const gx = (centers[i * 2] - x0) / cell
    const gy = (centers[i * 2 + 1] - y0) / cell
    const yMin = Math.max(0, Math.ceil(gy - rc - 0.5))
    const yMax = Math.min(g - 1, Math.floor(gy + rc - 0.5))
    for (let yy = yMin; yy <= yMax; yy++) {
      const dy = yy + 0.5 - gy
      const half = Math.sqrt(Math.max(0, rc * rc - dy * dy))
      const xMin = Math.max(0, Math.ceil(gx - half - 0.5))
      const xMax = Math.min(g - 1, Math.floor(gx + half - 0.5))
      for (let xx = xMin; xx <= xMax; xx++) counts[yy * g + xx] += 1
    }
  }
  for (let i = 0; i < counts.length; i++) counts[i] /= total
  return { x0, y0, size, grid: g, values: counts }
}
