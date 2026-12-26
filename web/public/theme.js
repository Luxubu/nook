// Runs before the page is drawn, so it never flashes in the wrong colours.
(() => {
  const system = matchMedia('(prefers-color-scheme: dark)')
  const set = () => { document.documentElement.dataset.theme = localStorage.getItem('nook-theme') || (system.matches ? 'dark' : 'light') }
  system.addEventListener('change', set)
  addEventListener('storage', set) // chosen in another tab
  set()
})()
