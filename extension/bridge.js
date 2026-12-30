/* On the AutoApply page: hands messages between the page and the extension. Only the
   page itself is listened to, never the form in the frame. */
(() => {
  if (window.top !== window) return;
  const say = message => window.postMessage({ ...message, autoapply: 'helper' }, location.origin);

  window.addEventListener('message', event => {
    if (event.source !== window || event.origin !== location.origin
        || !event.data || event.data.autoapply !== 'page') return;
    try {
      const { version } = chrome.runtime.getManifest();   // throws after an update
      if (event.data.type === 'ping') {
        say({ type: 'pong', version });
        return;
      }
      chrome.runtime.sendMessage({ ...event.data, to: 'form' })
        .catch(e => console.debug('[helper] Not delivered:', e.message));
    } catch (e) {
      console.debug('[helper] The extension was updated; reload the page:', e.message);
    }
  });

  chrome.runtime.onMessage.addListener(message => {
    if (message.to === 'page') say(message);
  });
})();
