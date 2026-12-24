/* The page's connection to the hub, one for everything on it. A request that got no answer proves nothing: the hub may
   only be slow. So the hub is asked for a sign of life, and only when that fails twice is the connection lost. Then the
   page says so in one place, and whatever missed its data loads by itself as soon as the hub answers again. */
const waits = [1, 2, 4, 8, 15, 30];
const pause = tries => waits[Math.min(tries, waits.length - 1)] * 1000;
const goneAfter = 60_000;

// `alive` asks for the sign of life. `show` gets 'ok', 'lost', or 'gone' once the hub has been away for long.
export function makeConnection({alive, show}) {
  let state = 'ok', since = 0, tries = 0, timer, asking = null;
  const behind = new Set();

  function enter(next) {
    if (next === state) return;
    state = next;
    show(state);
  }

  function ask() {
    clearTimeout(timer);
    return asking ??= alive().then(answered => {
      asking = null;
      const away = since;
      if (answered) {
        since = tries = 0;
        enter('ok');
        if (away) for (const load of [...behind]) load();
        return true;
      }
      since ||= Date.now();
      if (tries) enter(Date.now() - since < goneAfter ? 'lost' : 'gone');
      if (!document.hidden) timer = setTimeout(ask, pause(tries));
      tries++;
      return false;
    });
  }

  // A request got no answer. While the hub is known to be away, its next sign of life is already asked for.
  const check = () => asking ?? (since ? Promise.resolve(false) : ask());

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(timer);
    else if (since) ask();
    else for (const load of [...behind]) load();
  });

  // Something on the page that reads from the hub, and reads again by itself after a miss.
  function reader() {
    let misses = 0, timer, waiting = null;
    function stop() { clearTimeout(timer); behind.delete(run); waiting = null; }
    function run() {
      if (document.hidden) return;
      const load = waiting;
      stop(); load();
    }
    return {
      trying: () => Boolean(misses || waiting),
      settle() { stop(); misses = 0; },
      // Resolves to how many times in a row this read failed although the hub is there, and to 0 while the hub is away.
      async missed(load) {
        stop();
        waiting = load; behind.add(run);
        const answered = await check();
        if (waiting !== load || !answered) return 0;
        timer = setTimeout(run, pause(misses));
        return ++misses;
      },
    };
  }

  return {check, reader, heard() { if (since) ask(); }};
}
