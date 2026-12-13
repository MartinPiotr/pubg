import './style.css'
import { applyFilters, loadIndex, loadMap, url, type Filters, type MapData, type MapInfo, type Match, type Score } from './data'
import { COLORS, MapView } from './mapview'
import { density, distanceQuantiles, maxReach, room, rulesFrom, samplePoints, WaterMask, type Density, type Rules } from './predict'

// --- État, gardé dans l'URL -------------------------------------------------------------------

type Mode = 'matches' | 'predict'

interface State extends Filters {
  map: string
  mode: Mode
  match: string // début de l'identifiant de la partie sélectionnée
  pred: [number, number][] // centres connus, phase 1 d'abord
  target: number // phase à prévoir (0 = la dernière)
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
  return s
}

function writeHash(s: State) {
  const p = new URLSearchParams({ map: s.map })
  if (s.mode === 'predict') {
    p.set('mode', 'predict')
    if (s.pred.length) p.set('pred', s.pred.map(([x, y]) => `${x.toFixed(4)},${y.toFixed(4)}`).join(';'))
    if (s.target) p.set('target', String(s.target))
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
      <button data-mode="predict" role="tab">Prévision</button>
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
let forecast: { dens: Density; image: HTMLCanvasElement; known: number; target: number; d50: number; d90: number } | null = null
let note = '' // message après un clic corrigé
const state: State = {
  map: 'Baltic_Main', mode: 'predict', type: 'all', persp: 'all', days: 0, match: '', pred: [], target: 0,
  ...readHash(),
}

const lastPhase = () => rules?.radii.length ?? 9
const targetPhase = () => {
  const k = state.pred.length
  const t = state.target || lastPhase()
  return Math.min(Math.max(t, k + 1), lastPhase())
}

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
        ? `<span><i class="band50"></i>Le centre de ${zoneName(forecast.target)} a 50 % de chances d'être ici</span>
           <span><i class="band90"></i>90 %</span>
           ${(rules?.radii[forecast.target - 1] ?? 0) * meters() >= 1 ? `<span><i class="ring"></i>Taille de ${zoneName(forecast.target)}</span>` : ''}`
        : `<span><i style="background:${COLORS.circle}"></i>Zones connues</span>
           <span class="hint">Cliquez le centre de la zone actuelle.</span>`
      : `<span><i style="background:${COLORS.scrim}"></i>Scrim</span>
         <span><i style="background:${COLORS.tournoi}"></i>Tournoi</span>
         <span class="hint">Un point = le centre de la phase 1 d'une partie. Cliquez-en un pour voir ses zones.</span>`
  view.onMapClick = state.mode === 'predict' ? placeCenter : null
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

// --- Mode « Prévision » -------------------------------------------------------------------------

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
      note = `Le centre de la phase ${k} est forcément à moins de ${fmtMeters(rm * meters())} de celui de la phase ${k - 1} : point ramené au bord.`
    }
  }
  if (mask?.water(x, y)) note = 'Ce point est dans l’eau : le centre d’une zone ne tombe jamais dans l’eau. Vérifiez votre clic.'
  state.pred.push([x, y])
  if (state.target && state.target <= state.pred.length) state.target = 0
  compute()
  render()
  if (state.pred.length === 1 && rules) view.focus(x, y, rules.radii[0])
}

function compute() {
  forecast = null
  if (!rules || !state.pred.length) return
  const known = state.pred.length
  if (known >= lastPhase()) return
  const target = targetPhase()
  const [x, y] = state.pred[known - 1]
  const pts = samplePoints(rules, mask, x, y, known, target)
  const dens = density(pts, [x, y])
  const [d50, d90] = distanceQuantiles(pts, x, y, [0.5, 0.9])
  forecast = { dens, image: heatmap(dens), known, target, d50, d90 }
}

function heatmap(d: Density): HTMLCanvasElement {
  const c = document.createElement('canvas')
  c.width = c.height = d.grid
  const ctx = c.getContext('2d')!
  const img = ctx.createImageData(d.grid, d.grid)
  for (let i = 0; i < d.values.length; i++) {
    const v = d.values[i]
    const a = v >= d.t50 ? 150 : v >= d.t90 ? 70 : 0
    img.data.set(v >= d.t50 ? [255, 92, 122, a] : [245, 185, 66, a], i * 4)
  }
  ctx.putImageData(img, 0, 0)
  return c
}

function drawForecast(ctx: CanvasRenderingContext2D, v: MapView) {
  if (!rules) return
  // Zones connues
  state.pred.forEach(([x, y], i) => {
    const [cx, cy] = v.toCanvas(x, y)
    const r = rules!.radii[i] * v.scale
    ctx.beginPath()
    ctx.arc(cx, cy, Math.max(r, 2), 0, Math.PI * 2)
    ctx.strokeStyle = COLORS.circle
    ctx.globalAlpha = i === state.pred.length - 1 ? 0.95 : 0.45
    ctx.lineWidth = i === state.pred.length - 1 ? 2 : 1.2
    ctx.stroke()
    ctx.beginPath()
    ctx.arc(cx, cy, 3, 0, Math.PI * 2)
    ctx.fillStyle = COLORS.circle
    ctx.fill()
    if (r > 16) {
      ctx.font = '600 11px system-ui, sans-serif'
      ctx.textAlign = 'center'
      ctx.fillText(String(i + 1), cx, cy - r + 14)
    }
  })
  ctx.globalAlpha = 1
  if (!forecast) return
  const { dens } = forecast
  // Densité des centres possibles
  const [x0, y0] = v.toCanvas(dens.x0, dens.y0)
  ctx.imageSmoothingEnabled = true
  ctx.drawImage(forecast.image, x0, y0, dens.size * v.scale, dens.size * v.scale)
  // Limite : le centre prévu ne peut pas être plus loin que ce cercle
  const [kx, ky] = state.pred[forecast.known - 1]
  const reach = maxReach(rules, forecast.known, forecast.target)
  if (reach > 0) {
    const [cx, cy] = v.toCanvas(kx, ky)
    ctx.beginPath()
    ctx.arc(cx, cy, reach * v.scale, 0, Math.PI * 2)
    ctx.setLineDash([6, 5])
    ctx.strokeStyle = COLORS.final
    ctx.lineWidth = 1.3
    ctx.stroke()
    ctx.setLineDash([])
  }
  // Taille réelle de la zone prévue, autour du point le plus probable
  const [mx, my] = v.toCanvas(...dens.mode)
  const tr = rules.radii[forecast.target - 1] * v.scale
  if (tr > 3) {
    ctx.beginPath()
    ctx.arc(mx, my, tr, 0, Math.PI * 2)
    ctx.setLineDash([2, 4])
    ctx.strokeStyle = COLORS.circle
    ctx.globalAlpha = 0.9
    ctx.lineWidth = 1.5
    ctx.stroke()
    ctx.setLineDash([])
    ctx.globalAlpha = 1
  }
  // Point le plus probable (ou centre exact quand il n'y a plus de déplacement possible)
  ctx.beginPath()
  ctx.arc(mx, my, 4, 0, Math.PI * 2)
  ctx.fillStyle = COLORS.final
  ctx.fill()
}

function scoreFor(known: number, target: number): Score | undefined {
  return data?.scores.find((s) => s.known === known && s.target === target)
}

function renderPredict() {
  view.setMatches(data!.matches, null, true)
  view.overlay = drawForecast
  const el = $<HTMLElement>('.mode-predict')
  const k = state.pred.length
  const last = lastPhase()
  if (!rules) {
    el.innerHTML = '<p class="warn">Règles indisponibles pour cette carte.</p>'
    return
  }
  const steps = `<ol class="steps">${Array.from({ length: Math.min(k + 1, last - 1) }, (_, i) =>
    i < k
      ? `<li class="done">Phase ${i + 1} placée</li>`
      : `<li class="todo">Cliquez le centre de la <strong>phase ${i + 1}</strong>${i === 0 ? ' (la zone actuelle)' : ' quand elle est annoncée'}</li>`,
  ).join('')}</ol>`
  const actions = k
    ? `<div class="actions"><button class="undo">Annuler la dernière</button><button class="reset">Recommencer</button></div>`
    : ''
  let body = ''
  if (k === 0) {
    body = `<p class="lead">Placez le centre de la zone actuelle sur la carte : le site montre où les zones suivantes peuvent aller.</p>`
  } else if (k >= last) {
    body = `<p class="lead">La phase ${last} est la dernière : la partie se termine à son centre.</p>`
  } else if (forecast) {
    const t = forecast.target
    const m = meters()
    const reach = maxReach(rules, k, t)
    const sc = scoreFor(k, t)
    const area = forecast.dens.area50 * m * m
    const targets = Array.from({ length: last - k }, (_, i) => k + 1 + i)
      .map((p) => `<button data-t="${p}" aria-pressed="${p === t}" title="${zoneName(p)}">${p === last ? 'Finale' : p}</button>`)
      .join('')
    const zone = zoneName(t)
    const radius = rules.radii[t - 1] * m
    body = `
      <div class="field"><span>Prévoir</span><div class="seg targets">${targets}</div></div>
      <div class="result">
        <h3>Où tombera le centre de ${zone}${t === last ? ` (phase ${t})` : ''}</h3>
        ${
          reach === 0
            ? `<p class="big">Au <strong>même endroit</strong> que le centre de la phase ${k} : ${zone} se referme sur ce point.</p>`
            : `<table class="dist">
                 <tr><td>Dans 50 % des cas</td><td>à moins de <strong>${fmtMeters(forecast.d50 * m)}</strong></td></tr>
                 <tr><td>Dans 90 % des cas</td><td>à moins de <strong>${fmtMeters(forecast.d90 * m)}</strong></td></tr>
                 <tr><td>Au maximum</td><td><strong>${fmtMeters(reach * m)}</strong></td></tr>
               </table>
               <p class="sub">Distances mesurées depuis le centre de la phase ${k}. Rouge : la région où le centre a 50 % de
               chances de tomber (${fmtArea(area)}) ; jaune : 90 % ; pointillés rouges : la limite qu'il ne peut pas dépasser.</p>`
        }
        <p class="sub">${zone[0].toUpperCase() + zone.slice(1)} elle-même ${
          radius >= 1 ? `aura un rayon de <strong>${fmtMeters(radius)}</strong> (cercle en pointillés blancs autour du point le plus probable).` : 'se referme en un point.'
        }</p>
        ${
          sc
            ? `<p class="reliability">Mesuré sur ${sc.n_test} parties récentes : le vrai centre est tombé dans la région rouge
                 dans <strong>${Math.round(sc.rules.hit50 * 100)} %</strong> des cas
                 (${fmtGain(sc.gain_rules)} qu'un tirage au hasard).</p>`
            : ''
        }
      </div>`
  }
  el.innerHTML = `
    ${steps}
    ${note ? `<p class="warn">${note}</p>` : ''}
    ${body}
    ${actions}
    <details class="how"><summary>Comment c'est calculé</summary>
      <p>Chaque nouvelle zone est tirée au hasard par le jeu, à l'intérieur de la précédente. Les règles mesurées sur
      toutes les parties depuis juin 2026 réduisent les possibilités : le centre ne tombe jamais dans l'eau, la phase 8
      reste près du centre de la phase 7, et la phase 9 se referme sur le centre de la phase 8.</p>
      <p>L'endroit où la partie a commencé n'apporte, pour l'instant, rien de mesurable en plus : le site ne l'utilise pas.</p>
    </details>`
  el.querySelector('.undo')?.addEventListener('click', () => {
    state.pred.pop()
    note = ''
    compute()
    render()
  })
  el.querySelector('.reset')?.addEventListener('click', () => {
    state.pred = []
    state.target = 0
    note = ''
    compute()
    render()
    view.fit()
  })
  el.querySelector('.targets')?.addEventListener('click', (e) => {
    const b = (e.target as Element).closest<HTMLButtonElement>('button[data-t]')
    if (!b) return
    state.target = Number(b.dataset.t)
    compute()
    render()
  })
}

const meters = () => (data ? data.size_cm / 100 : 8160)
const zoneName = (p: number) => (p === lastPhase() ? 'la zone finale' : `la zone ${p}`)

// --- Chargement d'une carte ---------------------------------------------------------------------

async function showMap(map: string) {
  const info = index.find((m) => m.map === map) ?? index[0]
  if (info.map !== state.map) state.pred = []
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
function fmtArea(m2: number) {
  return m2 >= 100_000
    ? `${(m2 / 1e6).toLocaleString('fr-FR', { maximumFractionDigits: 2 })} km²`
    : `${Math.round(m2).toLocaleString('fr-FR')} m²`
}
function fmtGain(g: number) {
  return g >= 1.05 ? `${g.toLocaleString('fr-FR', { maximumFractionDigits: 1 })} fois mieux` : 'à peine mieux'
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
