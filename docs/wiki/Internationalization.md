# Internationalization

The dashboard is available in English and Spanish (**Settings → Language**).

- `static/locales/<locale>.json` holds the main strings.
- `static/locales/<locale>/<area>.json` holds one file per area, read under the area name:
  `watchlist.json` is used as `t('watchlist.add')`.
- Python: `from core.i18n import t`. JavaScript: `import { t } from './i18n.js'`. HTML:
  `data-i18n` attributes.

To add a language, copy `en.json` and the `en/` folder, translate, and keep the `{placeholders}`.
