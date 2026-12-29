# Platforms

**No real application has been submitted with this version, on any platform.** The confirmation
patterns for all platforms are unverified. "Tested on saved pages" means a copy of a real
response kept with the code, not the live site.

## Summary

| Platform | What is monitored | How you apply by default | Form filling in the app's browser |
|---|---|---|---|
| Greenhouse | The public job feed and each job's question list | App's browser (hosted forms); your own browser when the form is on the employer's site | Checked on one real form with made-up data and nothing sent. Never submitted. |
| Ashby | The public job feed | Your own browser | **Unverified.** Written from documentation; never tried on a real form. |
| Lever | The public job feed | Your own browser | **Unverified.** Written from documentation; no real Lever form has been loaded. |
| Workday | The employer's sitemap | Your own browser | **Unverified.** Never tried on a real form. |

Any other system (and LinkedIn or Indeed) is not supported.

## Why the default differs

Sites check for bots and spam. The app's browser window is controlled by software, and the app
does not hide that. An application sent from it may be flagged or rejected even when you press
Submit. An application sent from your own browser is an ordinary one.

## Greenhouse

- **Monitoring:** feed reading and question lists are tested on saved real responses.
- **Applying:** the hosted form on `greenhouse.io` is filled in the app's browser. The two forms
  inspected on real sites load an invisible reCAPTCHA, so flagging is possible; switch to your own
  browser in **Where to apply** if that worries you.
- Your resume is uploaded to Greenhouse as soon as it is attached to the form, before you press
  Submit. To avoid that, apply in your own browser and attach it yourself.
- Some employers limit applications. Figma's postings, for example, allow 5 in 30 days. Read the
  posting before you apply to many jobs at one employer.
- Some employers send the hosted address to their own careers site. Where the posting's address
  is the employer's site, you apply in your own browser. Where a redirect happens only when the
  app opens the page, filling on that site is untried and may fail.

## Ashby

- **Monitoring:** tested on saved real feeds.
- **Applying:** Ashby documents spam protection on submitted applications, and its pages load
  reCAPTCHA. A third-party report, not verified by us, says an application from a
  software-controlled window was flagged as spam. The filling code has only run on pages written
  for its tests. The app's browser does not use Ashby's "Autofill from resume".

## Lever

- **Monitoring:** tested on saved real feeds. An unknown board and an empty one look the same.
- **Applying:** Lever uses hCaptcha and reports scoring visitors. You may be asked to solve it.
  The app never touches it. The filling code has only run on pages written for its tests.

## Workday

- **Monitoring:** only from a sitemap the employer's own `robots.txt` names; titles and places
  come from page addresses. Tested on one saved real sitemap. An employer that shows a human
  check or refuses access is marked **Not monitored**.
- **Applying:** you need an account with that employer, and by default you apply in your own
  browser.
- If you choose the app's browser, the app presses **Apply** (or **Apply Manually**), fills the
  steps it recognises and moves on with **Next**, **Continue** or **Save and Continue**, which
  may save a draft in your Workday account. It stops before Submit, and at any step it does not
  recognise. This has been run only on pages written for its tests, never on a signed-in Workday
  page: watch it and check every step. You [sign in](signing-in.md) yourself first.

## Employers' application limits

Some employers take only so many applications, for example 5 in 30 days. The app uses that
figure for every company unless you change it (**Watched companies**, **Edit**).

- Everything recorded for the company counts: from the app's browser, your own browser, entries
  you type in and **Mark applied**. Failed attempts do not count; one with an unknown result does,
  because it may have arrived. An application you
  do not record is not counted.
- Places left go to the highest-scoring, then newest, postings. The others wait under
  **Held by the company's limit**, with the date each can go.
- **Go ahead anyway** releases one posting after a warning.
- If a posting states a limit, the queue shows that sentence. The app does not read a number from
  it: change the company's limit yourself.
- The same posting is never queued again while you have an application for it.

Check the employer's own rules. Some also refuse a new application for the same role for some
months after a rejection; the app cannot know that.

## Resumes are uploaded before Submit

In the app's browser, a resume is sent to the job board **as soon as it is attached to the form**,
before anyone presses Submit. Closing the form does not take it back.

## Human checks

The app never solves, bypasses or hides from a human check. In its browser a blocking check stops
filling and leaves the page for you.
