# Architecture

A Flask and Socket.IO server on `127.0.0.1` with a vanilla JavaScript dashboard and a SQLite
database. An optional PyWebView window and tray icon wrap it (frozen). Playwright drives the
app's browser; the helper extension in `extension/` fills forms in the owner's own.

See [Application flow](https://github.com/AbhishekMandapmalvi/AutoApply/blob/master/docs/architecture/application-flow.md) for the diagrams and the folder
map.
