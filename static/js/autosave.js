export function createAutosaver(write, report, delay = 650) {
  const pending = new Map();
  let timer;
  let inFlight;

  function mark(page) {
    pending.set(page, Symbol());
    report('pending');
    clearTimeout(timer);
    timer = setTimeout(() => flush().catch(() => {}), delay);
  }

  async function drain() {
    if (!pending.size) return;
    while (pending.size) {
      const snapshot = new Map(pending);
      report('saving');
      try {
        await write(new Set(snapshot.keys()));
      } catch (error) {
        report('error', error);
        throw error;
      }
      for (const [page, revision] of snapshot) {
        if (pending.get(page) === revision) pending.delete(page);
      }
    }
    report('saved');
  }

  function flush() {
    clearTimeout(timer);
    if (!inFlight) inFlight = drain().finally(() => { inFlight = undefined; });
    return inFlight;
  }

  return {pending, mark, flush};
}