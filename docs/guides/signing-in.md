# Signing In to Employer Sites

Some employers (currently those on Workday) let you apply only with an account
on their own site.

**You sign in yourself. AutoApply never types, reads or stores your password, and
never creates an account.** If you have no account there, create it on the
employer's page.

## Sign in

1. Open **Sign-ins**. It lists the watched companies that need an account.
2. Press **Sign in** next to a company. Its site opens in a second tab of the
   app's browser.
3. Sign in there. The status changes on its own. The app watches the tab for 15
   minutes; press **Sign in** again if it takes longer.

This is for applying in the app's browser. If you apply in your own browser,
sign in there as usual; nothing on this screen is needed.

## Waiting applications

When a form asks for a sign-in, that company's applications wait under **Waiting
for sign-in** on the Apply queue while the others carry on. They return to the
queue when the app sees you signed in, or when you press **I have signed in**.

## What the status means

| Status | Meaning |
|---|---|
| Signed in | The sign-in was seen the last time the app looked. |
| Sign-in expired | It was seen before and is gone now. |
| Not signed in | No sign-in has been seen. |

The app looks only when you press **Sign in** and when it prepares a form, so a
status can be out of date. Recognising a signed-in page has not been checked
against a real Workday account.

## What is kept on your computer

- The status of each company and when it was seen.
- The app's browser profile in the data folder (`~/.autoapply/browser_profile`),
  which holds the sites' sign-in cookies. Anyone who can use your computer
  account can use those sign-ins. Deleting the folder signs you out everywhere.
- If your browser offers to save the password and you accept, the browser saves
  it in that profile. Decline to keep it out.
