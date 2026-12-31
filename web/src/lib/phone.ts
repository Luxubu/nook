// Whether this page is on a phone. The server writes it into the page for everything that comes in
// through the phone's address, and only answers questions there. So what is hidden with this is
// left out because it wouldn't work, not to keep it safe.
const said = document.documentElement.dataset.phone
export const PHONE = !!said
export const NEW_PHONE = said === 'new' // not let in yet
