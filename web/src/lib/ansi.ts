// Turns one line of terminal output into coloured text.
const COLORS = ['k', 'r', 'g', 'y', 'b', 'm', 'c', 'w']
export interface Ink { color?: string; bold?: boolean }

export function ansi(line: string, state: Ink) {
  const cr = line.replace(/\r+$/, '').lastIndexOf('\r')
  if (cr >= 0) line = line.slice(cr + 1)
  const row = document.createElement('div')
  // eslint-disable-next-line no-control-regex
  for (const part of line.replace(/\r/g, '').split(/(\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07)/)) {
    if (!part) continue
    if (part[0] === '\x1b') {
      if (!part.endsWith('m')) continue
      for (const c of part.slice(2, -1).split(';').map(Number)) {
        if (!c) { state.color = ''; state.bold = false }
        else if (c === 1) state.bold = true
        else if (c === 22) state.bold = false
        else if (c === 39) state.color = ''
        else if (c >= 30 && c <= 37) state.color = COLORS[c - 30]
        else if (c >= 90 && c <= 97) state.color = COLORS[c - 90]
      }
      continue
    }
    if (!state.color && !state.bold) { row.append(part); continue }
    const s = document.createElement('span')
    s.textContent = part
    s.className = [state.color && 't-' + state.color, state.bold && 't-bold'].filter(Boolean).join(' ')
    row.append(s)
  }
  if (!row.hasChildNodes()) row.append('\u00a0')
  return row
}
