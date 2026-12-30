"""An Ashby application page WRITTEN FOR THE TESTS, not a saved one.

Element names, classes and attributes are those Ashby's own page script produced when it
was run offline with made-up questions (#258, 2026-12-30). The small script below stands
in for what that page does with them.
"""

from __future__ import annotations

HEADERS = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors *"}  # as sent
_C = "ashby-application-form"


def _entry(path: str, title: str, control: str, *, required: bool, group: str = "",
           description: str = "") -> str:
    head = (f'<label class="_heading_f7cvd_52 {"_required_f7cvd_91" if required else ""} '
            f'{_C}-question-title" for="{path}">{title}</label>')
    if description:
        head += f'<div class="{_C}-question-description"><p>{description}</p></div>'
    ids = f'data-field-path="{path}" data-field-entry-id="entry-{path}"'
    if group:
        return f'<div {ids}><fieldset class="{group}">{head}{control}</fieldset></div>'
    return f'<div class="{_C}-field-entry" {ids}>{head}{control}</div>'


def text(path, title, *, kind="text", required=True) -> str:
    return _entry(path, title, f'<input type="{kind}" name="{path}" id="{path}">',
                  required=required)


def long_text(path, title, *, required=True, description="") -> str:
    return _entry(path, title, f'<textarea name="{path}" id="{path}"></textarea>',
                  required=required, description=description)


def yes_no(path, title, *, required=True) -> str:
    buttons = "".join(f'<button type="button" class="{_C}-input-yesno-option" '
                      f'aria-pressed="false" data-option="{x.lower()}">{x}</button>'
                      for x in ("Yes", "No"))
    return _entry(path, title, f'<div role="group" class="{_C}-input-yesno">{buttons}'
                  f'<input type="checkbox" tabindex="-1" name="{path}"></div>', required=required)


def choices(path, title, labels, *, several=False, required=True, description="") -> str:
    kind, group = ("checkbox", "checkbox") if several else ("radio", "radio")
    rows = "".join(
        f'<div><input type="{kind}" id="{path}-labeled-{kind}-{i}" '
        f'name="{label if several else path}">'
        f'<label for="{path}-labeled-{kind}-{i}">{label}</label></div>'
        for i, label in enumerate(labels))
    return _entry(path, title, rows, required=required, description=description,
                  group=f"{_C}-input-{group}-group")


def combobox(path, title, options, *, lookup=False, required=True) -> str:
    """A long list (in a fieldset), or a place that is looked up."""
    control = (f'<div><input class="{_C}-input-autocomplete" role="combobox" value="" '
               f'aria-expanded="false" aria-autocomplete="list" data-lookup="{int(lookup)}" '
               f'data-options="{"|".join(options)}"><button type="button">v</button></div>')
    return _entry(path, title, control, required=required, group="" if lookup else "_group")


def date(path, title, *, required=True) -> str:
    return _entry(path, title, '<div class="react-datepicker-wrapper"><input type="text" '
                  f'class="{_C}-input-date"></div>', required=required)


def resume() -> str:
    return _entry("_systemfield_resume", "Resume", f'<div class="{_C}-input-file">'
                  '<input type="file" id="_systemfield_resume" style="display:none">'
                  '<div class="names"></div><button>Upload File</button></div>', required=True)


_SCRIPT = """<script>
window.__clicks = []; window.__saved = {};
const C = 'ashby-application-form', q = (s, r = document) => [...r.querySelectorAll(s)];
document.addEventListener('click', e => { const b = e.target.closest('button');
  if (b) window.__clicks.push([b.className || b.textContent, e.isTrusted]); }, true);
q('[data-option]').forEach(b => b.addEventListener('click', () => {
  const on = b.getAttribute('aria-pressed') === 'true';
  q('[data-option]', b.parentElement).forEach(x => x.setAttribute('aria-pressed', 'false'));
  b.setAttribute('aria-pressed', String(!on)); }));
q('input[type=text], input[type=email], input[type=tel], input[type=url], textarea').forEach(i =>
  i.addEventListener('focusout', () => { window.__saved[i.id] = i.value; }));
q('[role=combobox]').forEach((input, n) => {
  const all = input.dataset.options.split('|'), lookup = input.dataset.lookup === '1';
  let chosen = '';
  const show = open => {
    document.getElementById('list' + n)?.remove();
    input.setAttribute('aria-expanded', String(open));
    if (!open) return;
    const list = document.createElement('div'); list.id = 'list' + n; list.setAttribute('role', 'listbox');
    input.setAttribute('aria-controls', list.id);
    const wanted = input.value.toLowerCase();
    for (const label of all.filter(x => lookup ? wanted && x.toLowerCase().startsWith(wanted) : true)) {
      const o = document.createElement('div'); o.setAttribute('role', 'option'); o.textContent = label;
      o.addEventListener('click', () => { chosen = input.value = label; show(false); });
      list.append(o); }
    document.body.append(list); };
  input.addEventListener('input', () => setTimeout(() => show(!!input.value), 200));
  input.addEventListener('focusout', () => { input.value = chosen; });
  input.nextElementSibling.addEventListener('click', () =>
    show(input.getAttribute('aria-expanded') !== 'true')); });
q('input[type=file]').forEach(i => i.addEventListener('change', () => {
  const n = document.createElement('span'); n.className = C + '-input-file-item-name';
  n.textContent = i.files[0].name; i.parentElement.querySelector('.names')?.replaceChildren(n); }));
document.querySelector('.' + C + '-submit-button').addEventListener('click', () => setTimeout(() => {
  const box = document.createElement('div');
  if (window.__refuse) { box.className = C + '-failure-container';
    box.textContent = "We couldn't submit your application. Flagged as possible spam.";
    document.querySelector('#form').append(box); return; }
  box.className = C + '-success-container'; box.textContent = 'Success. Speak soon!';
  document.querySelector('#form').replaceChildren(box); }, 200));
</script>"""


def page(*entries: str, survey: str = "", refuse: bool = False) -> str:
    asked = (f'<div class="ashby-survey-form-container"><div class="{_C}-container">{survey}'
             "</div></div>") if survey else ""
    return (
        '<!DOCTYPE html><meta charset="utf-8"><title>Role @ Example</title>'
        "<style>._required_f7cvd_91::after{content:'*'}</style><nav>Overview Application</nav>"
        '<div id="form"><div class="ashby-application-form-autofill-uploader">'
        '<h3>Autofill from resume</h3><input type="file" id="autofill"><button>Upload file</button>'
        f'</div><div class="{_C}-container"><div class="{_C}-section-container">'
        + "".join(entries) + f"</div></div>{asked}"
        f'<button class="{_C}-submit-button">Submit Application</button></div>'
        f"<script>window.__refuse = {str(refuse).lower()}</script>{_SCRIPT}")
