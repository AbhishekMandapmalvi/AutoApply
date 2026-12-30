# Outbound requests

Every request the app makes to a job site for monitoring goes through one "request guard":

- It reads the host's `robots.txt` first and does not request what it disallows. If the rules
  cannot be read because of a server or network error, it requests nothing.
- At most one request per second per host, slower if the site asks.
- It identifies itself as `job-feed-probe/0.1`, with no personal data.
- A human check is never retried or worked around; the host is left alone for a day.
- Only public `http` and `https` addresses; never your computer or local network.
- Temporary errors are retried at most twice, with a pause.
- It connects directly and does not use a proxy.

**The app's browser** is different: it is a real browser. Before opening a form
the app checks the address against the site's rules, but the page then loads its own resources,
and redirects are checked only after they happen.

**Your own browser** is yours; the app only opens an address in it. With the helper extension, the employer's
form is loaded inside the Apply page by your browser, as if you had opened it. The helper fills that form in and
contacts no other site. The LinkedIn search links open only when you click them.

Other traffic: the dashboard loads one script from a public CDN.
