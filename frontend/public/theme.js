// The theme of the last visit, before anything is drawn. src/core/theme.ts writes what this reads.
;(function () {
  try {
    var kept = JSON.parse(localStorage.getItem('podium.theme')) || {}
    var dark = matchMedia('(prefers-color-scheme: dark)').matches
    document.documentElement.dataset.theme = (dark ? kept.dark : kept.light) || (dark ? 'podium-dark' : 'podium')
  } catch {}
})()
