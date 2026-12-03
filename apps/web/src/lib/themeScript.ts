// On its own: the root layout runs on the server and can't import theme.ts, which uses React hooks.

export const THEME_KEY = 'pd-theme'
export const DARK_DEVICE = '(prefers-color-scheme: dark)'

/**
 * Runs in the page head, before anything is drawn, so a dark choice never flashes white.
 * Must match shownTheme() in theme.ts.
 */
export const THEME_SCRIPT = `(function(){var t=null;try{t=localStorage.getItem('${THEME_KEY}')}catch(e){}var d=t==='dark'||(t!=='light'&&!!window.matchMedia&&matchMedia('${DARK_DEVICE}').matches);document.documentElement.setAttribute('data-theme',d?'dark':'light')})()`
