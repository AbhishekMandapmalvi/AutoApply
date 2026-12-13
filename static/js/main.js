import { loadAssistant } from './assistant.js';
import { updateScrollPadding } from './layout.js';

const navbar = document.getElementById('navbar');
const tabs = [...navbar.querySelectorAll('[role="tab"]')];

updateScrollPadding();
new ResizeObserver(updateScrollPadding).observe(navbar, { box: 'border-box' });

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

document.querySelectorAll('[data-assistant-tab]').forEach(button => {
  button.addEventListener('click', async () => {
    const tab = tabs.find(item => item.dataset.page === button.dataset.assistantTab);
    await activateTab(tab);
    if (button.hasAttribute('data-open-contacts')) {
      document.getElementById('contact-first_name').focus();
    } else document.getElementById('assistant-title').focus();
  });
});



document.getElementById('screen-assistant').addEventListener('assistant-open-profile-import', async () => {
  await activateTab(tabs.find(item => item.dataset.page === 'profile'));
  document.getElementById('assistant-import-block').open = true;
  document.getElementById('assistant-import').focus();
});
