// Carte sur un canvas : image, zoom à la molette, déplacement à la souris ou au doigt,
// points des premières zones et cercles de la partie sélectionnée.
// Coordonnées de la carte : 0-1, origine en haut à gauche, y vers le bas (comme la télémétrie).

import type { Match } from './data'

export const COLORS = { scrim: '#f5b942', tournoi: '#4fd1c5', circle: '#ffffff', final: '#ff5c7a' }

interface View {
  scale: number // pixels canvas par unité de carte (1 = toute la carte)
  ox: number // position canvas du coin haut-gauche de la carte
  oy: number
}

export class MapView {
  private canvas: HTMLCanvasElement
  private ctx: CanvasRenderingContext2D
  private img: HTMLImageElement | null = null
  private view: View = { scale: 1, ox: 0, oy: 0 }
  private matches: Match[] = []
  private selected: Match | null = null
  private dpr = Math.max(1, window.devicePixelRatio || 1)
  onSelect: (m: Match | null) => void = () => {}
  /** Si défini, un clic donne ses coordonnées de carte au lieu de sélectionner une partie. */
  onMapClick: ((x: number, y: number) => void) | null = null
  /** Couche dessinée par-dessus la carte (prévision). */
  overlay: ((ctx: CanvasRenderingContext2D, view: MapView) => void) | null = null
  private dimPoints = false

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas
    this.ctx = canvas.getContext('2d')!
    new ResizeObserver(() => this.resize()).observe(canvas)
    this.bindInput()
  }

  async setMap(src: string) {
    this.img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const im = new Image()
      im.onload = () => resolve(im)
      im.onerror = () => reject(new Error(`image introuvable : ${src}`))
      im.src = src
    })
    this.fit()
  }

  setMatches(ms: Match[], selected: Match | null, dimPoints = false) {
    this.matches = ms
    this.selected = selected
    this.dimPoints = dimPoints
    this.draw()
  }

  get scale() {
    return this.view.scale
  }

  // --- Conversions ----------------------------------------------------------------------

  toCanvas(x: number, y: number): [number, number] {
    return [this.view.ox + x * this.view.scale, this.view.oy + y * this.view.scale]
  }

  toMap(cx: number, cy: number): [number, number] {
    return [(cx - this.view.ox) / this.view.scale, (cy - this.view.oy) / this.view.scale]
  }

  // --- Vue ------------------------------------------------------------------------------

  private resize() {
    const r = this.canvas.getBoundingClientRect()
    const first = this.canvas.width === 0
    this.canvas.width = Math.round(r.width * this.dpr)
    this.canvas.height = Math.round(r.height * this.dpr)
    if (first) this.fit()
    else this.draw()
  }

  fit() {
    const w = this.canvas.width / this.dpr
    const h = this.canvas.height / this.dpr
    const s = Math.min(w, h) * 0.96
    this.view = { scale: s, ox: (w - s) / 2, oy: (h - s) / 2 }
    this.draw()
  }

  zoomAt(cx: number, cy: number, factor: number) {
    const w = this.canvas.width / this.dpr
    const min = Math.min(w, this.canvas.height / this.dpr) * 0.9
    const scale = Math.min(Math.max(this.view.scale * factor, min), min * 60)
    const k = scale / this.view.scale
    this.view = { scale, ox: cx - (cx - this.view.ox) * k, oy: cy - (cy - this.view.oy) * k }
    this.draw()
  }

  focus(x: number, y: number, r: number) {
    const w = this.canvas.width / this.dpr
    const h = this.canvas.height / this.dpr
    const scale = Math.min(Math.max(Math.min(w, h) / (r * 2.6), Math.min(w, h) * 0.96), Math.min(w, h) * 54)
    this.view = { scale, ox: w / 2 - x * scale, oy: h / 2 - y * scale }
    this.draw()
  }

  private bindInput() {
    const c = this.canvas
    c.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault()
        this.zoomAt(e.offsetX, e.offsetY, Math.exp(-e.deltaY * 0.0015))
      },
      { passive: false },
    )
    const pointers = new Map<number, [number, number]>()
    let moved = 0
    let pinch = 0
    c.addEventListener('pointerdown', (e) => {
      c.setPointerCapture(e.pointerId)
      pointers.set(e.pointerId, [e.offsetX, e.offsetY])
      moved = 0
      if (pointers.size === 2) pinch = dist([...pointers.values()])
    })
    c.addEventListener('pointermove', (e) => {
      const prev = pointers.get(e.pointerId)
      if (!prev) return
      pointers.set(e.pointerId, [e.offsetX, e.offsetY])
      if (pointers.size === 1) {
        const dx = e.offsetX - prev[0]
        const dy = e.offsetY - prev[1]
        moved += Math.abs(dx) + Math.abs(dy)
        this.view.ox += dx
        this.view.oy += dy
        this.draw()
      } else if (pointers.size === 2) {
        const pts = [...pointers.values()]
        const d = dist(pts)
        if (pinch > 0) this.zoomAt((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2, d / pinch)
        pinch = d
        moved += 10
      }
    })
    const up = (e: PointerEvent) => {
      if (pointers.size === 1 && moved < 5) this.click(e.offsetX, e.offsetY)
      pointers.delete(e.pointerId)
      pinch = 0
    }
    c.addEventListener('pointerup', up)
    c.addEventListener('pointercancel', (e) => pointers.delete(e.pointerId))
    c.addEventListener('dblclick', (e) => this.zoomAt(e.offsetX, e.offsetY, 2))
  }

  private click(cx: number, cy: number) {
    if (this.onMapClick) {
      const [x, y] = this.toMap(cx, cy)
      if (x >= 0 && x <= 1 && y >= 0 && y <= 1) this.onMapClick(x, y)
      return
    }
    let best: Match | null = null
    let bestD = 12 // pixels
    for (const m of this.matches) {
      const [px, py] = this.toCanvas(m.phases[0][0], m.phases[0][1])
      const d = Math.hypot(px - cx, py - cy)
      if (d < bestD) {
        bestD = d
        best = m
      }
    }
    this.onSelect(best)
  }

  // --- Dessin ---------------------------------------------------------------------------

  draw() {
    const { ctx, dpr } = this
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.fillStyle = '#0b0f14'
    ctx.fillRect(0, 0, this.canvas.width, this.canvas.height)
    if (!this.img) return
    const { ox, oy, scale } = this.view
    ctx.imageSmoothingQuality = 'high'
    ctx.globalAlpha = this.selected ? 0.75 : 0.9
    ctx.drawImage(this.img, ox, oy, scale, scale)
    ctx.globalAlpha = 1

    const r = Math.max(2.2, Math.min(4, scale / 300))
    for (const m of this.matches) {
      if (m === this.selected) continue
      const [x, y] = this.toCanvas(m.phases[0][0], m.phases[0][1])
      ctx.beginPath()
      ctx.arc(x, y, r, 0, Math.PI * 2)
      ctx.fillStyle = m.type === 't' ? COLORS.tournoi : COLORS.scrim
      ctx.globalAlpha = this.selected || this.dimPoints ? 0.18 : 0.7
      ctx.fill()
    }
    ctx.globalAlpha = 1
    if (this.selected) this.drawMatch(this.selected)
    if (this.overlay) {
      ctx.save()
      this.overlay(ctx, this)
      ctx.restore()
    }
  }

  private drawMatch(m: Match) {
    const { ctx } = this
    m.phases.forEach((p, i) => {
      const [x, y] = this.toCanvas(p[0], p[1])
      const rad = p[2] * this.view.scale
      const last = i === m.phases.length - 1
      ctx.beginPath()
      ctx.arc(x, y, Math.max(rad, 1.5), 0, Math.PI * 2)
      ctx.strokeStyle = last ? COLORS.final : COLORS.circle
      ctx.lineWidth = i === 0 ? 2 : 1.4
      ctx.globalAlpha = 0.95
      ctx.stroke()
      if (rad > 14) {
        ctx.fillStyle = COLORS.circle
        ctx.font = '600 11px system-ui, sans-serif'
        ctx.textAlign = 'center'
        ctx.fillText(String(i + 1), x, y - rad + 13)
      }
    })
    const f = m.phases[m.phases.length - 1]
    const [fx, fy] = this.toCanvas(f[0], f[1])
    ctx.beginPath()
    ctx.arc(fx, fy, 3.5, 0, Math.PI * 2)
    ctx.fillStyle = COLORS.final
    ctx.fill()
    ctx.globalAlpha = 1
  }
}

function dist(p: [number, number][]) {
  return Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1])
}
