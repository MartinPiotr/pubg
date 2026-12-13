import './style.css'

// Squelette (étape 1) : l'écran carte arrive à l'étape 7 de docs/SPEC.md.
document.querySelector<HTMLDivElement>('#app')!.innerHTML = `
  <h1>Zones PUBG</h1>
  <p>Évolution de la zone selon la position de la première zone, sur les scrims et les parties pro.</p>
  <p class="note">Site non affilié à PUBG / KRAFTON.</p>
`
