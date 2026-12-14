import './style.css'
import { applyFilters, loadIndex, loadMap, url, type Filters, type MapData, type MapInfo, type Match } from './data'
import { COLORS, MapView } from './mapview'
import { chanceInside, maxReach, room, rulesFrom, safetyGrid, sampleChains, WaterMask, type Rules, type SafetyGrid } from './predict'

// --- État, gardé dans l'URL -------------------------------------------------------------------

type Mode = 'matches' | 'predict'

interface State extends Filters {
  map: string
  mode: Mode
  match: string // début de l'identifiant de la partie sélectionnée
  pred: [number, number][] // centres connus, phase 1 d'abord
  target: number // zone affichée sur la carte (0 = la suivante)
  pos: [number, number] | null // ma position
}

function readHash(): Partial<State> {
  const p = new URLSearchParams(location.hash.slice(1))
  const s: Partial<State> = {}
  if (p.get('map')) s.map = p.get('map')!
  if (p.get('mode') === 'predict') s.mode = 'predict'
  if (['all', 's', 't'].includes(p.get('type') ?? '')) s.type = p.get('type') as State['type']
  if (['all', 'tpp', 'fpp'].includes(p.get('persp') ?? '')) s.persp = p.get('persp') as State['persp']
  if (p.get('days')) s.days = Number(p.get('days')) || 0
  if (p.get('match')) s.match = p.get('match')!
  if (p.get('pred'))
    s.pred = p
      .get('pred')!
      .split(';')
      .map((xy) => xy.split(',').map(Number) as [number, number])
      .filter(([x, y]) => x >= 0 && x <= 1 && y >= 0 && y <= 1)
  if (p.get('target')) s.target = Number(p.get('target')) || 0
  if (p.get('pos')) {
    const [x, y] = p.get('pos')!.split(',').map(Number)
    if (x >= 0 && x <= 1 && y >= 0 && y <= 1) s.pos = [x, y]
  }
  return s
}

function writeHash(s: State) {
  const p = new URLSearchParams({ map: s.map })
  if (s.mode === 'predict') {
    p.set('mode', 'predict')
    if (s.pred.length) p.set('pred', s.pred.map(([x, y]) => `${x.toFixed(4)},${y.toFixed(4)}`).join(';'))
    if (s.target) p.set('target', String(s.target))
    if (s.pos) p.set('pos', `${s.pos[0].toFixed(4)},${s.pos[1].toFixed(4)}`)
  } else {
    p.set('type', s.type)
    p.set('persp', s.persp)
    p.set('days', String(s.days))
    if (s.match) p.set('match', s.match)
  }
  history.replaceState(null, '', `#${p}`)
}

// --- Mise en page -------------------------------------------------------------------------------

const app = document.querySelector<HTMLDivElement>('#app')!
app.innerHTML = `
  <aside class="panel">
    <header>
      <h1>Zonecast</h1>
      <p class="tagline">Où va la zone en compétition : scrims et tournois PUBG, avec les réglages actuels.</p>
    </header>
    <nav class="maps" aria-label="Carte"></nav>
    <div class="modes seg" role="tablist">
      <button data-mode="predict" role="tab">Risque selon la position</button>
      <button data-mode="matches" role="tab">Parties passées</button>
    </div>
    <div class="mode-matches">
      <section class="filters">
        <div class="field"><span>Type</span><div class="seg" data-key="type">
          <button data-v="all">Tous</button><button data-v="s">Scrims</button><button data-v="t">Tournois</button></div></div>
        <div class="field"><span>Vue</span><div class="seg" data-key="persp">
          <button data-v="all">Toutes</button><button data-v="tpp">TPP</button><button data-v="fpp">FPP</button></div></div>
        <div class="field"><span>Période</span><div class="seg" data-key="days">
          <button data-v="0">Tout</button><button data-v="30">30 jours</button><button data-v="14">14 jours</button></div></div>
      </section>
      <section class="summary" aria-live="polite"></section>
      <section class="detail" hidden></section>
    </div>
    <div class="mode-predict" aria-live="polite"></div>
    <footer>
      <p>Données : API officielle PUBG. Images de cartes : pubg/api-assets.
      Réglages de zone depuis le 10 juin 2026 ; parties d'au moins 12 équipes et 6 phases.</p>
      <p>Site non affilié à PUBG / KRAFTON. PUBG, PLAYERUNKNOWN'S BATTLEGROUNDS and all related logos are
      trademarks of PUBG Corporation or its affiliates.</p>
    </footer>
  </aside>
  <main class="stage">
    <canvas aria-label="Carte"></canvas>
    <div class="legend"></div>
    <div class="zoom">
      <button data-z="in" aria-label="Zoomer">+</button>
      <button data-z="out" aria-label="Dézoomer">−</button>
      <button data-z="fit" aria-label="Toute la carte">⤢</button>
    </div>
  </main>
`

const $ = <T extends Element>(sel: string) => app.querySelector<T>(sel)!
const canvas = $<HTMLCanvasElement>('canvas')
const view = new MapView(canvas)

let index: MapInfo[] = []
let data: MapData | null = null
let rules: Rules | null = null
let mask: WaterMask | null = null
let forecast: {
  chains: Map<number, Float64Array>
  known: number
  grids: Map<number, { grid: SafetyGrid; image: HTMLCanvasElement }>
} | null = null
let note = '' // message après un clic corrigé
const state: State = {
  map: 'Baltic_Main', mode: 'predict', type: 'all', persp: 'all', days: 0, match: '', pred: [], target: 0, pos: null,
  ...readHash(),
}

const lastPhase = () => rules?.radii.length ?? 9

// --- Rendu commun -------------------------------------------------------------------------------

function renderMaps() {
  $('.maps').innerHTML = index
    .map(
      (m) => `<button data-map="${m.map}" aria-pressed="${m.map === state.map}">
        <strong>${m.name}</strong><small>${m.count} parties</small></button>`,
    )
    .join('')
}

function renderChrome() {
  app.querySelectorAll<HTMLButtonElement>('.modes button').forEach((b) => {
    b.setAttribute('aria-selected', String(b.dataset.mode === state.mode))
    b.setAttribute('aria-pressed', String(b.dataset.mode === state.mode))
  })
  $<HTMLElement>('.mode-matches').hidden = state.mode !== 'matches'
  $<HTMLElement>('.mode-predict').hidden = state.mode !== 'predict'
  app.querySelectorAll<HTMLElement>('.filters .seg').forEach((seg) => {
    const key = seg.dataset.key as 'type' | 'persp' | 'days'
    seg.querySelectorAll<HTMLButtonElement>('button').forEach((b) => {
      b.setAttribute('aria-pressed', String(String(state[key]) === b.dataset.v))
    })
  })
  $('.legend').innerHTML =
    state.mode === 'predict'
      ? forecast
        ? `<span>Chances d'être dans la zone ${targetZone()} :</span>
           <span><i class="s90"></i>90 % et plus</span><span><i class="s50"></i>50-90 %</span>
           <span><i class="s20"></i>20-50 %</span><span><i class="s0"></i>moins de 20 %</span>`
        : `<span class="hint">Cliquez le centre de la zone actuelle.</span>`
      : `<span><i style="background:${COLORS.scrim}"></i>Scrim</span>
         <span><i style="background:${COLORS.tournoi}"></i>Tournoi</span>
         <span class="hint">Un point = le centre de la phase 1 d'une partie. Cliquez-en un pour voir ses zones.</span>`
  view.onMapClick = state.mode === 'predict' ? onMapClickPredict : null
  canvas.style.cursor = state.mode === 'predict' ? 'crosshair' : 'grab'
}

function render() {
  if (!data) return
  renderChrome()
  if (state.mode === 'matches') renderMatches()
  else renderPredict()
  writeHash(state)
}

// --- Mode « Parties passées » ---------------------------------------------------------------------

function selectedMatch(): Match | null {
  return (state.match && data?.matches.find((m) => m.id.startsWith(state.match))) || null
}

function renderMatches() {
  const visible = applyFilters(data!, state)
  const sel = selectedMatch()
  view.overlay = null
  view.setMatches(visible, sel)
  const s = visible.filter((m) => m.type === 's').length
  $('.summary').innerHTML = `
    <p class="count"><strong>${visible.length}</strong> parties affichées
      <span>(${s} scrims, ${visible.length - s} tournois)</span></p>
    ${visible.length < 30 ? '<p class="warn">Moins de 30 parties : tendance peu fiable.</p>' : ''}
    <p class="updated">Données du ${fmtDate(data!.generated_at)}</p>`
  renderDetail(sel)
}

function renderDetail(m: Match | null) {
  const el = $<HTMLElement>('.detail')
  el.hidden = !m
  if (!m || !data) return
  const size = data.size_cm / 100
  el.innerHTML = `
    <div class="detail-head">
      <h2>${m.type === 't' ? 'Tournoi' : 'Scrim'} · ${m.fpp ? 'FPP' : 'TPP'}</h2>
      <button class="close" aria-label="Fermer">×</button>
    </div>
    <p class="meta">${m.date} UTC · ${m.phases[0][4]} équipes</p>
    <table>
      <thead><tr><th>Phase</th><th>Annonce</th><th>Rayon</th><th>Équipes</th></tr></thead>
      <tbody>${m.phases
        .map((p, i) => `<tr><td>${i + 1}</td><td>${fmtTime(p[3])}</td><td>${fmtMeters(p[2] * size)}</td><td>${p[4]}</td></tr>`)
        .join('')}</tbody>
    </table>
    <p class="id">Partie ${m.id}</p>`
  el.querySelector('.close')!.addEventListener('click', () => select(null))
}

function select(m: Match | null) {
  state.match = m ? m.id.slice(0, 8) : ''
  render()
  if (m) {
    const last = m.phases[Math.min(2, m.phases.length - 1)]
    view.focus(m.phases[0][0], m.phases[0][1], Math.max(m.phases[0][2], last[2]))
  }
}

// --- Mode « Risque selon la position » -----------------------------------------------------------
// On place le centre de la zone actuelle ; la carte montre, pour chaque endroit, les chances d'être dans la zone
// choisie (la suivante par défaut). Un clic place « ma position » : ses chances zone par zone, comparées au centre.

type ClickTarget = 'zone' | 'pos'
let clickTarget: ClickTarget = 'zone'

function onMapClickPredict(x: number, y: number) {
  if (clickTarget === 'pos' && state.pred.length) {
    state.pos = [x, y]
    note = ''
    render()
  } else placeCenter(x, y)
}

function placeCenter(x: number, y: number) {
  if (!rules || !data) return
  const k = state.pred.length + 1 // phase que l'on place
  if (k >= lastPhase()) return // la dernière phase a le centre de l'avant-dernière
  note = ''
  if (k > 1) {
    // Le nouveau centre est forcément dans la place disponible autour du précédent.
    const [px, py] = state.pred[k - 2]
    const rm = room(rules, k)
    const d = Math.hypot(x - px, y - py)
    if (d > rm) {
      const f = rm / d
      x = px + (x - px) * f
      y = py + (y - py) * f
      note = `Le centre de la zone ${k} est forcément à moins de ${fmtMeters(rm * meters())} de celui de la zone ${k - 1} : point ramené au bord.`
    }
  }
  if (mask?.water(x, y)) note = 'Ce point est dans l’eau : le centre d’une zone ne tombe jamais dans l’eau. Vérifiez votre clic.'
  state.pred.push([x, y])
  state.target = 0
  clickTarget = 'pos'
  compute()
  render()
  if (rules) view.focus(x, y, rules.radii[k - 1])
}

const lastZone = () => lastPhase() - 1 // la dernière zone qui a un rayon (la suivante se referme en un point)

function targetZone() {
  const k = state.pred.length
  const t = state.target || k + 1
  return Math.min(Math.max(t, k + 1), lastZone())
}

function compute() {
  forecast = null
  if (!rules || !state.pred.length) return
  const known = state.pred.length
  if (known >= lastZone()) return
  const [x, y] = state.pred[known - 1]
  const chains = sampleChains(rules, mask, x, y, known)
  forecast = { chains, known, grids: new Map() }
}

function gridFor(t: number) {
  if (!forecast || !rules) return null
  if (!forecast.grids.has(t)) {
    const [x, y] = state.pred[forecast.known - 1]
    const g = safetyGrid(forecast.chains.get(t)!, rules.radii[t - 1], x, y, maxReach(rules, forecast.known, t))
    forecast.grids.set(t, { grid: g, image: safetyImage(g) })
  }
  return forecast.grids.get(t)!
}

const BANDS: [number, [number, number, number, number]][] = [
  [0.9, [72, 199, 116, 120]], // vert : 90 % et plus
  [0.5, [245, 185, 66, 110]], // jaune : 50 à 90 %
  [0.2, [255, 140, 66, 95]], // orange : 20 à 50 %
  [0.02, [255, 92, 122, 70]], // rouge : moins de 20 %
]

function safetyImage(g: SafetyGrid): HTMLCanvasElement {
  const c = document.createElement('canvas')
  c.width = c.height = g.grid
  const ctx = c.getContext('2d')!
  const img = ctx.createImageData(g.grid, g.grid)
  for (let i = 0; i < g.values.length; i++) {
    const band = BANDS.find(([min]) => g.values[i] >= min)
    if (band) img.data.set(band[1], i * 4)
  }
  ctx.putImageData(img, 0, 0)
  return c
}

function drawForecast(ctx: CanvasRenderingContext2D, v: MapView) {
  if (!rules) return
  const t = targetZone()
  const g = forecast ? gridFor(t) : null
  if (g) {
    const [x0, y0] = v.toCanvas(g.grid.x0, g.grid.y0)
    ctx.imageSmoothingEnabled = true
    ctx.drawImage(g.image, x0, y0, g.grid.size * v.scale, g.grid.size * v.scale)
  }
  // Zones connues
  state.pred.forEach(([x, y], i) => {
    const [cx, cy] = v.toCanvas(x, y)
    const r = rules!.radii[i] * v.scale
    const current = i === state.pred.length - 1
    ctx.beginPath()
    ctx.arc(cx, cy, Math.max(r, 2), 0, Math.PI * 2)
    ctx.strokeStyle = COLORS.circle
    ctx.globalAlpha = current ? 0.95 : 0.35
    ctx.lineWidth = current ? 2 : 1.2
    ctx.stroke()
    if (current) {
      ctx.beginPath()
      ctx.arc(cx, cy, 3, 0, Math.PI * 2)
      ctx.fillStyle = COLORS.circle
      ctx.fill()
    }
    if (r > 16) {
      ctx.font = '600 11px system-ui, sans-serif'
      ctx.textAlign = 'center'
      ctx.fillStyle = COLORS.circle
      ctx.fillText(String(i + 1), cx, cy - r + 14)
    }
  })
  ctx.globalAlpha = 1
  // Ma position
  if (state.pos) {
    const [px, py] = v.toCanvas(...state.pos)
    ctx.beginPath()
    ctx.arc(px, py, 7, 0, Math.PI * 2)
    ctx.fillStyle = '#0b0f14'
    ctx.fill()
    ctx.lineWidth = 2.5
    ctx.strokeStyle = '#7cc4ff'
    ctx.stroke()
    ctx.beginPath()
    ctx.arc(px, py, 2.5, 0, Math.PI * 2)
    ctx.fillStyle = '#7cc4ff'
    ctx.fill()
  }
}

function chancesAt(px: number, py: number) {
  const out: [number, number][] = []
  if (!forecast || !rules) return out
  for (let t = forecast.known + 1; t <= lastZone(); t++)
    out.push([t, chanceInside(forecast.chains.get(t)!, rules.radii[t - 1], px, py)])
  return out
}

function renderPredict() {
  view.setMatches(data!.matches, null, true)
  view.overlay = drawForecast
  const el = $<HTMLElement>('.mode-predict')
  const k = state.pred.length
  if (!rules) {
    el.innerHTML = '<p class="warn">Règles indisponibles pour cette carte.</p>'
    return
  }
  const m = meters()
  let body = ''
  if (k === 0) {
    body = `<p class="lead">Cliquez le <strong>centre de la zone actuelle</strong>. La carte montrera, pour chaque endroit,
      les chances d'être dans les zones suivantes.</p>`
  } else if (k >= lastZone()) {
    body = `<p class="lead">C'est la dernière zone : la partie se termine en son centre.</p>`
  } else if (forecast) {
    const t = targetZone()
    const zones = Array.from({ length: lastZone() - k }, (_, i) => k + 1 + i)
      .map((p) => `<button data-t="${p}" aria-pressed="${p === t}">${p}</button>`)
      .join('')
    const [cx, cy] = state.pred[k - 1]
    const atCenter = chancesAt(cx, cy)
    const atPos = state.pos ? chancesAt(...state.pos) : null
    const dist = state.pos ? Math.hypot(state.pos[0] - cx, state.pos[1] - cy) * m : 0
    const rows = atCenter
      .map(
        ([z, c], i) => `<tr${z === t ? ' class="sel"' : ''}><td>Zone ${z}</td>
          ${atPos ? `<td class="pct ${band(atPos[i][1])}">${fmtPct(atPos[i][1])}</td>` : ''}
          <td class="pct ${band(c)}">${fmtPct(c)}</td></tr>`,
      )
      .join('')
    body = `
      <div class="click-mode seg">
        <button data-click="pos" aria-pressed="${clickTarget === 'pos'}">Placer ma position</button>
        <button data-click="zone" aria-pressed="${clickTarget === 'zone'}">Nouvelle zone (${k + 1})</button>
      </div>
      <div class="field"><span>Carte</span><div class="seg targets">${zones}</div></div>
      <div class="result">
        <h3>Chances d'être dans chaque zone</h3>
        <table class="chances">
          <thead><tr><th></th>${atPos ? '<th>Ma position</th>' : ''}<th>Au centre</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
        ${
          atPos
            ? `<p class="sub">Ma position est à <strong>${fmtMeters(dist)}</strong> du centre de la zone ${k}.</p>`
            : `<p class="sub">Cliquez la carte pour placer votre position et comparer avec le centre.</p>`
        }
        <p class="sub">La carte colore chaque endroit selon ses chances d'être dans la <strong>zone ${t}</strong> :
          vert 90 % et plus, jaune 50 à 90 %, orange 20 à 50 %, rouge moins de 20 %.</p>
      </div>`
  }
  const actions = k
    ? `<div class="actions"><button class="undo">Annuler la dernière zone</button><button class="reset">Recommencer</button></div>`
    : ''
  el.innerHTML = `
    ${k ? `<p class="known">Zone actuelle : <strong>zone ${k}</strong> (${k} centre${k > 1 ? 's' : ''} placé${k > 1 ? 's' : ''})</p>` : ''}
    ${note ? `<p class="warn">${note}</p>` : ''}
    ${body}
    ${actions}
    <details class="how"><summary>Comment c'est calculé</summary>
      <p>Le jeu tire chaque nouvelle zone au hasard, entièrement à l'intérieur de la précédente. Les règles mesurées sur
      toutes les parties depuis juin 2026 s'y ajoutent : le centre ne tombe jamais dans l'eau, la zone 8 reste près du
      centre de la zone 7, et la partie se termine au centre de la zone 8. Le site simule 20 000 suites de zones possibles
      et compte, pour chaque endroit, la part où il reste dans la zone.</p>
      <p>Conséquence : le centre de la zone actuelle est toujours dans la zone suivante (100 %). Au-delà, plus personne
      n'est sûr de rien : le placement est conçu pour être imprévisible.</p>
    </details>`
  el.querySelector('.undo')?.addEventListener('click', () => {
    state.pred.pop()
    state.pos = null
    note = ''
    clickTarget = state.pred.length ? 'pos' : 'zone'
    compute()
    render()
  })
  el.querySelector('.reset')?.addEventListener('click', () => {
    state.pred = []
    state.pos = null
    state.target = 0
    note = ''
    clickTarget = 'zone'
    compute()
    render()
    view.fit()
  })
  el.querySelector('.targets')?.addEventListener('click', (e) => {
    const b = (e.target as Element).closest<HTMLButtonElement>('button[data-t]')
    if (!b) return
    state.target = Number(b.dataset.t)
    render()
  })
  el.querySelector('.click-mode')?.addEventListener('click', (e) => {
    const b = (e.target as Element).closest<HTMLButtonElement>('button[data-click]')
    if (!b) return
    clickTarget = b.dataset.click as ClickTarget
    render()
  })
}

function band(p: number) {
  return p >= 0.9 ? 'b90' : p >= 0.5 ? 'b50' : p >= 0.2 ? 'b20' : 'b0'
}

const meters = () => (data ? data.size_cm / 100 : 8160)

// --- Chargement d'une carte ---------------------------------------------------------------------

async function showMap(map: string) {
  const info = index.find((m) => m.map === map) ?? index[0]
  if (info.map !== state.map) {
    state.pred = []
    state.pos = null
  }
  clickTarget = state.pred.length ? 'pos' : 'zone'
  state.map = info.map
  renderMaps()
  canvas.classList.add('loading')
  const [d, , m] = await Promise.all([
    loadMap(info),
    view.setMap(url(info.image)),
    WaterMask.load(url(info.mask)).catch(() => null),
  ])
  data = d
  mask = m
  rules = rulesFrom(d)
  canvas.classList.remove('loading')
  compute()
  render()
  const sel = state.mode === 'matches' ? selectedMatch() : null
  if (sel) view.focus(sel.phases[0][0], sel.phases[0][1], sel.phases[0][2])
  else if (state.mode === 'predict' && state.pred.length && rules) {
    const k = state.pred.length - 1
    view.focus(state.pred[k][0], state.pred[k][1], rules.radii[k])
  }
}

// --- Événements ---------------------------------------------------------------------------------

$('.maps').addEventListener('click', (e) => {
  const b = (e.target as Element).closest<HTMLButtonElement>('button[data-map]')
  if (b && b.dataset.map !== state.map) {
    state.match = ''
    state.pred = []
    state.pos = null
    state.target = 0
    void showMap(b.dataset.map!)
  }
})

$('.modes').addEventListener('click', (e) => {
  const b = (e.target as Element).closest<HTMLButtonElement>('button[data-mode]')
  if (!b) return
  state.mode = b.dataset.mode as Mode
  state.match = ''
  note = ''
  render()
})

$('.filters').addEventListener('click', (e) => {
  const b = (e.target as Element).closest<HTMLButtonElement>('button[data-v]')
  if (!b) return
  const key = b.closest<HTMLElement>('.seg')!.dataset.key as 'type' | 'persp' | 'days'
  if (key === 'days') state.days = Number(b.dataset.v)
  else (state as unknown as Record<string, string>)[key] = b.dataset.v!
  render()
})

$('.zoom').addEventListener('click', (e) => {
  const z = (e.target as HTMLElement).dataset.z
  const r = canvas.getBoundingClientRect()
  if (z === 'fit') view.fit()
  else if (z) view.zoomAt(r.width / 2, r.height / 2, z === 'in' ? 1.6 : 1 / 1.6)
})

view.onSelect = (m) => select(m)
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return
  if (state.mode === 'matches') select(null)
})

// --- Formats ------------------------------------------------------------------------------------

function fmtTime(s: number) {
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
function fmtMeters(m: number) {
  return m < 1 ? '0 m' : `${Math.round(m).toLocaleString('fr-FR')} m`
}
function fmtPct(p: number) {
  return p >= 0.995 ? '100 %' : p < 0.005 ? '0 %' : `${Math.round(p * 100)} %`
}
function fmtDate(iso: string) {
  return new Date(iso).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' })
}

// --- Démarrage ----------------------------------------------------------------------------------

loadIndex()
  .then(async (idx) => {
    index = idx.maps
    await showMap(state.map)
  })
  .catch((err) => {
    $('.mode-predict').innerHTML = `<p class="warn">Données indisponibles : ${err.message}</p>`
  })
