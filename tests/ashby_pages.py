"""Ashby application pages WRITTEN FOR THE TESTS. They are not saved Ashby pages.

No rendered Ashby form has been saved (SPIKE-TASK-032-ashby.md 5.5). These pages use the
documented ``.ashby-application-form-*`` class hooks and field types (5.3, 5.4); the markup
of each control is a guess from ordinary HTML and ARIA. Passing tests show that the
preparer handles this markup, not that Ashby uses it.
"""

from __future__ import annotations


def entry(title: str, control: str, *, required: bool = True, description: str = "",
          path: str = "") -> str:
    star = "*" if required else ""
    attr = f' data-field-path="{path}"' if path else ""
    text = (f'<div class="ashby-application-form-question-description">{description}</div>'
            if description else "")
    return (f'<div class="ashby-application-form-field-entry"{attr}>'
            f'<label class="ashby-application-form-question-title">{title}{star}</label>'
            f"{text}{control}</div>")


def text_input(field_id: str, kind: str = "text") -> str:
    return f'<input type="{kind}" id="{field_id}" name="{field_id}">'


def choices(name: str, labels: list[str], kind: str = "radio") -> str:
    return "".join(
        f'<span><input type="{kind}" id="{name}-{i}" name="{name}">'
        f'<label for="{name}-{i}">{label}</label></span>'
        for i, label in enumerate(labels)
    )


def combobox(field_id: str, options: list[str]) -> str:
    items = ",".join(repr(o) for o in options)
    return (
        f'<input type="text" role="combobox" id="{field_id}" aria-controls="{field_id}-list">'
        f'<div role="listbox" id="{field_id}-list"></div><script>(() => {{'
        f"const input = document.getElementById('{field_id}');"
        f"const list = document.getElementById('{field_id}-list');"
        "input.addEventListener('input', () => { list.textContent = '';"
        f"for (const label of [{items}]) {{"
        "if (!input.value || !label.toLowerCase().startsWith(input.value.toLowerCase()))"
        " continue;"
        "const o = document.createElement('div'); o.setAttribute('role', 'option');"
        "o.textContent = label; o.onclick = () => { input.value = label;"
        " list.textContent = ''; }; list.append(o); } });"
        "})();</script>"
    )


# Ashby's autofill box stands outside the questions and has a file input of its own.
AUTOFILL = ('<div class="autofill"><p>Autofill from resume</p>'
            '<input type="file" id="autofill-file"><button>Upload file</button></div>')
YES_NO_BUTTONS = ('<input type="checkbox" tabindex="-1" name="yesno">'
                  "<button>Yes</button><button>No</button>")


def page(*entries: str, survey: str = "", after: str = "") -> str:
    attached = (f'<div class="ashby-survey-form-container">{survey}</div>' if survey else "")
    return (
        '<!DOCTYPE html><meta charset="utf-8"><div id="root">'
        '<div class="ashby-application-form-container">' + AUTOFILL +
        '<div class="ashby-application-form-section-container">'
        + "".join(entries) + "</div></div>" + attached +
        '<button class="ashby-application-form-submit-button">Submit Application</button>'
        f"</div>{after}"
    )
