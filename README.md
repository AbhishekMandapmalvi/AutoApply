# AutoApply

**Watches the career sites of the companies you choose, and prepares applications for you to send.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

AutoApply runs on your own computer. It reads the job feeds of the companies on your list, scores
each posting against your preferences, matches the application questions to answers you have
stored, and helps you apply. **You press Submit.** Nothing is sent by the app on its own.

> **Status.** This version is new. On Greenhouse, filling a real form in the app's browser, submitting it
> and recognising the confirmation has worked, but it has been tried very little. No real application has been
> sent with the helper extension yet. Read [Platforms](docs/guides/platforms.md) before you rely on any of it.

## What it does

- **Watches companies** on Greenhouse, Ashby, Lever and Workday, a few times a day.
- **Scores postings** from 0 to 100 against your titles, locations, salary and keywords.
- **Remembers your answers** and asks you about a new question once. It does not guess
  work-authorization or legal answers.
- **Puts the best fits first**: compares each job with your resume, on your computer, and says why.
- **Helps you ask for a referral**: LinkedIn search links that you open yourself, your own message and
  reminders. It never signs in to LinkedIn, reads it or sends anything.
- **Prepares applications** for you to check and submit: filled in on the Apply page, by the app's browser
  (Greenhouse) or by a helper extension in your own browser (Greenhouse and Ashby), or, for every
  platform, with an answer sheet to copy from.
- **Records what you applied to**, with the confirmation page or your own statement as proof.

It does not search job boards such as LinkedIn or Indeed, does not store job-site passwords,
does not create accounts, does not solve or hide from human checks, and does not use an AI
model for anything.

## Install from source

You need Python 3.11 or newer. Google Chrome is used if you have it.

```bash
git clone https://github.com/AbhishekMandapmalvi/AutoApply.git
cd AutoApply
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # macOS/Linux
python setup_env.py
python run.py --gui            # desktop window
python run.py                  # or: server only, then open the address it prints
```

More in [Setup](docs/guides/setup.md). Then follow the
[first day walkthrough](docs/guides/first-day.md).

Packaged desktop downloads are **frozen**: they are still in the code but are not being developed or
checked in this version. Applications attach the [resume you upload](docs/guides/resume.md), unchanged.

## Documentation

See [docs/README.md](docs/README.md).

## Your data

Everything is stored in the `.autoapply` folder of your home directory. It leaves your computer only when a
form you open is filled in or sent; some forms save entries and the resume before you press Submit. The app contacts the job sites you add (see
[Outbound requests](docs/guides/outbound-requests.md)). The dashboard loads one script from a
public CDN.

## Disclaimer

This software is provided "as is", for personal use, without warranty. Job sites and employers
have their own terms and may reject or flag applications; you are responsible for what you send.

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md). MIT License, see [LICENSE](LICENSE).
