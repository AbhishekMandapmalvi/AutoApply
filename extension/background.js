/* Passes messages between the AutoApply page and the form shown inside it, in the same
   tab only. Nothing is stored and nothing is sent anywhere else. */
chrome.runtime.onMessage.addListener((message, sender) => {
  if (sender.id !== chrome.runtime.id || !sender.tab) return;
  const toPage = message.to === 'page' && sender.frameId !== 0;
  const toForm = message.to === 'form' && sender.frameId === 0 && message.frame > 0;
  if (!toPage && !toForm) return;
  chrome.tabs.sendMessage(sender.tab.id, { ...message, frame: sender.frameId || message.frame },
    { frameId: toPage ? 0 : message.frame })
    // Usual when an employer shows its form on its own site: no AutoApply page is there.
    .catch(e => console.debug('[helper] Nobody to tell:', e.message));
});
