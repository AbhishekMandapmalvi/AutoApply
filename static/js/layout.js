export function updateScrollPadding() {
  const height = document.getElementById('navbar').getBoundingClientRect().height;
  document.documentElement.style.setProperty('--navbar-height', `${height}px`);
}

export function revealBelowNavbar(element) {
  // A layout change can occur before the next ResizeObserver delivery.
  updateScrollPadding();
  element.scrollIntoView({ block: 'start' });
}
