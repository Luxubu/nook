// Fonts, sizes and colours, after verity-light but calmer. The colours are variables
// (src/index.css), so that each has a light and a dark value.
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['selector', '[data-theme="dark"]'],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        brand: { 50: '#eef2ff', 100: '#e0e7ff', 200: '#c7d2fe', 300: '#a5b4fc', 400: '#818cf8', 500: '#6366f1', 600: '#4f46e5', 700: '#4338ca' },
        surface: { DEFAULT: v('surface'), subtle: v('surface-subtle'), muted: v('surface-muted') },
        side: v('side'),
        ink: { DEFAULT: v('ink'), secondary: v('ink-secondary'), muted: v('ink-muted') },
        border: { DEFAULT: v('border'), strong: v('border-strong') },
        link: v('link'),
        ok: { DEFAULT: v('ok'), soft: v('ok-soft') },
        bad: { DEFAULT: v('bad'), soft: v('bad-soft') },
        warn: { DEFAULT: v('warn'), soft: v('warn-soft') },
        run: { DEFAULT: v('run'), soft: v('run-soft') },
      },
      fontSize: { xs: ['13px', '18px'], sm: ['15px', '22px'] },
      borderColor: { DEFAULT: v('border') },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
        mono: ['IBM Plex Mono', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      boxShadow: {
        card: '0 1px 3px 0 rgb(0 0 0 / 0.06), 0 1px 2px -1px rgb(0 0 0 / 0.06)',
        'card-hover': '0 4px 6px -1px rgb(0 0 0 / 0.08), 0 2px 4px -2px rgb(0 0 0 / 0.06)',
        modal: '0 20px 60px -12px rgb(0 0 0 / 0.25)',
      },
      keyframes: {
        rise: { from: { opacity: '0', transform: 'translateY(6px)' } },
        pop: { from: { opacity: '0', transform: 'scale(.98)' } },
        slide: { from: { transform: 'translateX(-100%)' }, to: { transform: 'translateX(300%)' } },
      },
      animation: { rise: 'rise .16s ease-out', pop: 'pop .12s ease-out', slide: 'slide 1.4s ease-in-out infinite' },
    },
  },
}
