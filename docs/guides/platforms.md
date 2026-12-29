# Hiring Platforms

What AutoApply can do on each platform. On every platform **you** press Submit:
AutoApply never sends an application, and never solves or gets around a
"verify you are human" check.

You choose per platform where to apply (Apply queue, "Where to apply, per
platform"):

- **My own browser** (default except Greenhouse): AutoApply opens the page in
  your browser and shows an answer sheet to copy from. It records an application
  only when you say you applied.
- **The app's browser** (default for Greenhouse): AutoApply fills the form and
  stops. Some sites check for automated browsers and may reject or flag such an
  application.

| | Greenhouse | Ashby | Lever | Workday |
|---|---|---|---|---|
| New postings are found | Yes | Yes | Yes | Yes, from the employer's sitemap |
| Questions known before you open the form | Yes | No | No | No |
| App fills the form | Yes | Yes, unverified | Yes, unverified | Yes, unverified |
| Sign-in needed | No | No | No | Yes, yours |

"Unverified" means the filling was built without a saved real form and is tested
only on pages written for it. Check every field before you submit.

## What does not work

**All platforms**
- No unattended submitting.
- Confirmation detection has not been checked against a real confirmation page.
  If an application is not recognised, it becomes "unknown" and you record the
  outcome yourself.

**Greenhouse**
- Forms an employer hosts on its own site are applied to in your own browser.

**Ashby**
- Buttons are never clicked, including yes/no buttons: answer those yourself.
- "Autofill from resume" is not used.
- Every form is reported as having a human check, because Ashby loads one on all
  application pages.

**Lever**
- The European Lever site is not supported in the app's browser.
- A location is filled only if exactly one suggestion matches it.

**Workday**
- Titles and places are read from the page address, so punctuation is lost, only
  the main location is known and there is no description to match against.
- Only English step and button names are recognised. Anything else stops the
  filling and leaves the rest to you.
- Dates and search boxes are not filled.
- You create your account and sign in yourself. See
  [Signing in](signing-in.md).
