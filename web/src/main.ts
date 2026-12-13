import './style.css'
import { applyFilters, loadIndex, loadMap, url, type Filters, type MapData, type MapInfo, type Match } from './data'
import { COLORS, MapView } from './mapview'

// --- État, gardé dans l'URL (#map=…&type=…&persp=…&days=…&match=…) --------------------------

interface State extends Filters {
  map: string
  match: string // début de l'identifiant de la partie sélectionnée
}

function readHash(): Partial<State> {
  const p = new URLSearchParams(location.hash.slice(1))
  const s: Partial<State> = {}
  if (p.get('map')) s.map = p.get('map')!
  if (['all', 's', 't'].includes(p.get('type') ?? '')) s.type = p.get('type') as State['type']
  if (['all', 'tpp', 'fpp'].includes(p.get('persp') ?? '')) s.persp = p.get('persp') as State['persp']
  if (p.get('days')) s.days = Number(p.get('days')) || 0
  if (p.get('match')) s.match = p.get('match')!
  return s
}

function writeHash(s: State) {
  const p = new URLSearchParams({ map: s.map, type: s.type, persp: s.persp, days: String(s.days) })
  if (s.match) p.set('match', s.match)
  history.replaceState(null, '', `#${p}`)
}

// --- Mise en page ---------------------------------------------------------------------------

const app = document.querySelector<HTMLDivElement>('#app')!
app.innerHTML = `
  <aside class="panel">
    <header>
      <h1>Zonecast</h1>
      <p class="tagline">Où va la zone en compétition : scrims et tournois PUBG, avec les réglages actuels.</p>
    </header>
    <nav class="maps" aria-label="Carte"></nav>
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
    <footer>
      <p>Données : API officielle PUBG. Images de cartes : pubg/api-assets.
      Réglages de zone depuis le 10 juin 2026 ; parties d'au moins 12 équipes et 6 phases.</p>
      <p>Site non affilié à PUBG / KRAFTON. PUBG, PLAYERUNKNOWN'S BATTLEGROUNDS and all related logos are
      trademarks of PUBG Corporation or its affiliates.</p>
    </footer>
  </aside>
  <main class="stage">
    <canvas aria-label="Carte des premières zones"></canvas>
    <div class="legend">
      <span><i style="background:${COLORS.scrim}"></i>Scrim</span>
      <span><i style="background:${COLORS.tournoi}"></i>Tournoi</span>
      <span class="hint">Un point = le centre de la phase 1 d'une partie. Cliquez-en un pour voir ses zones.</span>
    </div>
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
let visible: Match[] = []
const state: State = { map: 'Baltic_Main', type: 'all', persp: 'all', days: 0, match: '', ...readHash() }

// --- Rendu --------------------------------------------------------------------------------

function renderMaps() {
  $('.maps').innerHTML = index
    .map(
      (m) => `<button data-map="${m.map}" aria-pressed="${m.map === state.map}">
        <strong>${m.name}</strong><small>${m.count} parties</small></button>`,
    )
    .join('')
}

function renderFilters() {
  app.querySelectorAll<HTMLElement>('.seg').forEach((seg) => {
    const key = seg.dataset.key as 'type' | 'persp' | 'days'
    seg.querySelectorAll<HTMLButtonElement>('button').forEach((b) => {
      b.setAttribute('aria-pressed', String(String(state[key]) === b.dataset.v))
    })
  })
}

function selectedMatch(): Match | null {
  return (state.match && data?.matches.find((m) => m.id.startsWith(state.match))) || null
}

function render() {
  if (!data) return
  visible = applyFilters(data, state)
  const sel = selectedMatch()
  view.setMatches(visible, sel)
  const s = visible.filter((m) => m.type === 's').length
  $('.summary').innerHTML = `
    <p class="count"><strong>${visible.length}</strong> parties affichées
      <span>(${s} scrims, ${visible.length - s} tournois)</span></p>
    ${visible.length < 30 ? '<p class="warn">Moins de 30 parties : tendance peu fiable.</p>' : ''}
    <p class="updated">Données du ${fmtDate(data.generated_at)}</p>`
  renderDetail(sel)
  writeHash(state)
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
        .map(
          (p, i) => `<tr><td>${i + 1}</td><td>${fmtTime(p[3])}</td><td>${fmtMeters(p[2] * size)}</td><td>${p[4]}</td></tr>`,
        )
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

async function showMap(map: string) {
  const info = index.find((m) => m.map === map) ?? index[0]
  state.map = info.map
  renderMaps()
  canvas.classList.add('loading')
  ;[data] = await Promise.all([loadMap(info), view.setMap(url(info.image))])
  canvas.classList.remove('loading')
  render()
  const sel = selectedMatch()
  if (sel) view.focus(sel.phases[0][0], sel.phases[0][1], sel.phases[0][2])
}

// --- Événements ---------------------------------------------------------------------------

$('.maps').addEventListener('click', (e) => {
  const b = (e.target as Element).closest<HTMLButtonElement>('button[data-map]')
  if (b && b.dataset.map !== state.map) {
    state.match = ''
    void showMap(b.dataset.map!)
  }
})

$('.filters').addEventListener('click', (e) => {
  const b = (e.target as Element).closest<HTMLButtonElement>('button[data-v]')
  if (!b) return
  const key = b.closest<HTMLElement>('.seg')!.dataset.key as 'type' | 'persp' | 'days'
  if (key === 'days') state.days = Number(b.dataset.v)
  else (state as unknown as Record<string, string>)[key] = b.dataset.v!
  renderFilters()
  render()
})

$('.zoom').addEventListener('click', (e) => {
  const z = (e.target as HTMLElement).dataset.z
  const r = canvas.getBoundingClientRect()
  if (z === 'fit') view.fit()
  else if (z) view.zoomAt(r.width / 2, r.height / 2, z === 'in' ? 1.6 : 1 / 1.6)
})

view.onSelect = (m) => select(m)
document.addEventListener('keydown', (e) => e.key === 'Escape' && select(null))

// --- Formats ------------------------------------------------------------------------------

function fmtTime(s: number) {
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
function fmtMeters(m: number) {
  return m < 1 ? '0 m' : `${Math.round(m).toLocaleString('fr-FR')} m`
}
function fmtDate(iso: string) {
  return new Date(iso).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' })
}

// --- Démarrage ----------------------------------------------------------------------------

loadIndex()
  .then(async (idx) => {
    index = idx.maps
    renderFilters()
    await showMap(state.map)
  })
  .catch((err) => {
    $('.summary').innerHTML = `<p class="warn">Données indisponibles : ${err.message}</p>`
  })
