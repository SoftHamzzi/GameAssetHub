/* GameAssetHub's add-on for omp: the answers a user sends from the hub reach the running session here, not through its
   input line.

   Load it with one line in `.omp/extensions/game-asset-hub.js` of the project:
     export {default} from 'C:/path/to/GameAssetHub/static/omp/game-asset-hub.js';

   An omp in a Tern terminal listens on this computer only, and leaves the port and a password in a file named after the
   terminal, where the hub looks (`omp_session` in ai_bridge.py). A text that arrives is handed to omp as a message of the
   user. It joins the work at the next step, or starts a turn, and never touches what stands in the input line. */

import {createHmac, randomBytes} from 'node:crypto';
import {mkdirSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {join} from 'node:path';

const FOLDER = join(homedir(), '.gameassethub', 'omp');
// While a turn runs, omp says at once whether it took a message. Without one its promise lasts for the whole new turn, so
// a message that was not refused within this time counts as taken.
const REFUSAL_LIMIT = 1000;

/* Shows whoever knows the password that this listener knows it too, and tells it to nobody. */
const proof = (token, challenge) => createHmac('sha256', token).update(challenge).digest('hex');

/* Whether another omp, one that started this one, already listens for this terminal. */
async function served(file) {
  try {
    const {port, token} = JSON.parse(readFileSync(file, 'utf8')), challenge = randomBytes(16).toString('hex');
    const answer = await fetch(`http://127.0.0.1:${port}/?${challenge}`, {signal: AbortSignal.timeout(500)});
    return await answer.text() === proof(token, challenge);
  } catch { return false; }
}

async function take(request, pi, token) {
  if (request.method !== 'POST') return new Response(proof(token, new URL(request.url).search.slice(1)));
  if (request.headers.get('authorization') !== `Bearer ${token}`) return new Response(null, {status: 401});
  try {
    const {text} = await request.json();
    if (typeof text !== 'string' || !text) return new Response(null, {status: 400});
    // 'aside' neither breaks off a running tool nor waits among the messages that Esc puts back into the input line.
    await Promise.race([pi.sendUserMessage(text, {deliverAs: 'aside'}), Bun.sleep(REFUSAL_LIMIT)]);
    return new Response(null, {status: 204});
  } catch { return new Response(null, {status: 409}); }
}

export default function gameAssetHub(pi) {
  const pane = process.env.TERN_PANE ?? '';
  if (!/^[A-Za-z0-9][\w-]{0,127}$/.test(pane)) return;
  const file = join(FOLDER, `${pane}.json`);
  let server = null, outer = null;

  pi.on('session_start', async (_event, ctx) => {
    if (server || outer || ctx.mode !== 'tui' || ctx.agent?.kind !== 'main') return;
    if (await served(file)) {
      // The hub knows the terminal of a question, not which of the two asked it. While both are there it types its line,
      // which goes to the one the terminal shows.
      outer = readFileSync(file);
      rmSync(file);
      return;
    }
    const token = randomBytes(32).toString('hex');
    server = Bun.serve({hostname: '127.0.0.1', port: 0, fetch: request => take(request, pi, token)});
    server.unref();
    mkdirSync(FOLDER, {recursive: true, mode: 0o700});
    writeFileSync(file, JSON.stringify({port: server.port, token}), {mode: 0o600});
  });

  pi.on('session_shutdown', (_event, ctx) => {
    if (ctx.agent?.kind !== 'main') return;
    if (outer) writeFileSync(file, outer, {mode: 0o600});
    outer = null;
    if (!server) return;
    server.stop(true);
    server = null;
    rmSync(file, {force: true});
  });
}
