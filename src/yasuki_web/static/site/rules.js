export function toggleRevisions(section) {
  const text = section.querySelector('.rule-text');
  const view = section.querySelector('.revision-view');
  const button = section.querySelector('.revisions-toggle');
  const opening = view.hidden;
  view.hidden = !opening;
  text.hidden = opening;
  button.textContent = opening ? 'Hide revisions' : 'See revisions';
  button.setAttribute('aria-expanded', String(opening));
}

export function showVersion(view, version) {
  for (const diff of view.querySelectorAll('.revision-diff')) {
    diff.hidden = diff.dataset.version !== version;
  }
}

document.addEventListener('click', (event) => {
  const button = event.target.closest?.('.revisions-toggle');
  if (button) toggleRevisions(button.closest('.rule'));
});

document.addEventListener('change', (event) => {
  const select = event.target.closest?.('.revision-select');
  if (select) showVersion(select.closest('.revision-view'), select.value);
});
