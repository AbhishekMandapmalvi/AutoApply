import { loadAssistant } from './assistant.js';

const tabs = [...document.querySelectorAll('#navbar [role="tab"]')];

const initialView = loadAssistant(tabs[0].dataset.page);

async function activateTab(tab) {
  for (const item of tabs) {
    const selected = item === tab;
    item.setAttribute('aria-selected', String(selected));
    item.tabIndex = selected ? 0 : -1;
  }
  await initialView;
  await loadAssistant(tab.dataset.page);
}


for (const [index, tab] of tabs.entries()) {
  tab.addEventListener('click', () => activateTab(tab));
  tab.addEventListener('keydown', (event) => {
    const next = {
      ArrowLeft: (index - 1 + tabs.length) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
      Enter: index,
      ' ': index,
    }[event.key];
    if (next === undefined) return;

    event.preventDefault();
    tabs[next].focus();
    activateTab(tabs[next]);
  });
}
