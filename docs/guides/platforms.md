# Platforms

**Little of this has been proven on real applications.** Submitting has worked with the app's browser on
Greenhouse, where the confirmation was recognised. Nothing has been sent with the helper extension yet, and its
recognition of a confirmation is unverified. "Tested on saved pages" means a copy of a real
response kept with the code, not the live site.

## Summary

| Platform | What is monitored | How you apply |
|---|---|---|
| Greenhouse | The public job feed and each job's question list | The app's browser fills the hosted form, or your own browser: your choice. Your own browser when the form is on the employer's site |
| Ashby | The public job feed | Your own browser: filled in by the helper extension, or with the answer sheet |
| Lever | The public job feed | Your own browser, with the answer sheet |
| Workday | The employer's sitemap | Your own browser, with the answer sheet |

The app's browser fills Greenhouse forms only; the helper extension also fills Ashby's. Employers' forms differ
and few real ones have been tried, so check every field.

Any other system (and LinkedIn or Indeed) is not supported.

## The risk of the app's browser

Sites check for bots and spam. The app's browser window is controlled by software, and the app
does not hide that. An application sent from it may be flagged or rejected even when you press
Submit. An application sent from your own browser is an ordinary one.

## Greenhouse

- **Monitoring:** feed reading and question lists are tested on saved real responses.
- **Applying:** the hosted form on `greenhouse.io` is filled in the app's browser, or by the helper extension
  in your own. The two forms inspected on real sites load an invisible reCAPTCHA, so flagging is possible in
  the app's browser; choose the helper or your own browser under **Filling in forms** on **Apply** if that
  worries you. Greenhouse may ask for a code from your email after Submit; type it into the form.
- Your resume is uploaded to Greenhouse as soon as it is attached to the form, before you press
  Submit. To avoid that, apply in your own browser and attach it yourself.
- Some employers limit applications. Figma's postings, for example, allow 5 in 30 days. Read the
  posting before you apply to many jobs at one employer.
- Some employers send the hosted address to their own careers site. Where the posting's address
  is the employer's site, you apply in your own browser. Where a redirect happens only when the
  app opens the page, filling on that site is untried and may fail.

## Ashby

- **Monitoring:** tested on saved real feeds.
- **Applying:** in your own browser, filled in by the helper extension if you chose it. This was tested with
  Ashby's own page script and made-up questions, away from Ashby's servers; **no real application has been sent
  this way**. Ashby documents spam protection on submitted applications, and its pages load reCAPTCHA; an
  application may be refused, and Ashby then suggests pausing browser extensions. Its questions are not known
  ahead of time.
- Each entry and your resume are saved with Ashby as they are filled in, before you press Submit.

## Lever

- **Monitoring:** tested on saved real feeds. An unknown board and an empty one look the same.
- **Applying:** in your own browser. Lever uses hCaptcha; you may be asked to solve it.

## Workday

- **Monitoring:** only from a sitemap the employer's own `robots.txt` names; titles and places
  come from page addresses. Tested on one saved real sitemap. An employer that shows a human
  check or refuses access is marked **Not monitored**.
- **Applying:** in your own browser, signed in to an account with that employer. The app never asks
  for, types or stores that password, and never creates an account.

## Employers' application limits

Some employers take only so many applications, for example 5 in 30 days. The app uses that
figure for every company unless you change it (**Jobs → Companies**, **Edit**).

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

In the app's browser and with the helper, a resume is sent to the job board **as soon as it is attached to the
form**, before anyone presses Submit. Closing the form does not take it back.

## Human checks

The app never solves, bypasses or hides from a human check. In its browser a blocking check stops
filling and leaves the page for you.
