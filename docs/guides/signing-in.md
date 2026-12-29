# Signing in

Workday employers require an account. **You sign in yourself**, on the employer's page. AutoApply
never asks for, types or stores your password, and never creates an account.

## When you need this

Only when you apply in the **app's browser**. The default for Workday is your own browser; sign
in there as usual, and you can ignore this page. Signing in to the app's browser does not sign
you in to your normal browser, or the other way round.

## Sign in to the app's browser

1. Open **Sign-ins** (under **More** in the top bar). It lists watched companies that need an account.
2. Choose **Sign in**. A browser window opens at the employer's careers page.
3. Sign in there, or create your account there.

The app watches that window for up to 15 minutes and updates the status:

| Status | Meaning |
|---|---|
| Not signed in | No session seen |
| Signed in | A signed-in page was recognised |
| Sign-in expired | A session seen earlier is gone |
| Status unknown | The page was not recognised |

The recognition has not been verified on a real signed-in Workday page. If you are signed in but
the status does not change, use **I have signed in** on the waiting list.

The app only looks at whether certain elements are present. It reads no values or page text while
you sign in. The session is kept by the app's browser profile, in `browser_profile` in the data
folder, like any browser keeps cookies. Delete that folder while the app is closed to sign out
everywhere in the app's browser.

## Applications waiting for sign-in

If an application finds it needs a sign-in, it moves to **Waiting for sign-in** under the apply
queue, with that employer's others. The rest of the queue carries on. After you sign in, choose
**I have signed in** if it does not return by itself.
