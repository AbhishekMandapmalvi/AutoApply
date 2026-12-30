# Setup

## What you need

- Python 3.11 or newer.
- Google Chrome, if you have it. Without it the app uses the Chromium that setup installs.

No AI key is needed. An AI provider is only used by the frozen [resume builder](knowledge-base.md).

## Install

```bash
git clone https://github.com/AbhishekMandapmalvi/AutoApply.git
cd AutoApply
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # macOS/Linux
python setup_env.py
```

`setup_env.py` installs the Python packages and the Playwright Chromium browser, and creates the
data folder.

## Start

```bash
python run.py --gui            # desktop window with a tray icon
python run.py                  # server only: open the address it prints
```

The server picks the first free port from 5000 to 5010, and listens on this computer only. Set
`AUTOAPPLY_PORT` to choose a port. To keep it running without a window, see
[Running in the background](background-running.md).

Closing the desktop window hides it in the tray; checks continue. Choose **Quit** from the tray
icon to stop.

Run one copy at a time: two would share one database and check the same companies.

## First start

A setup wizard asks for your name and contact details, the jobs you want and the resume to attach.
Then follow [Your first day](first-day.md). You can change your
details later on **Stored info**, and the job preferences on **Postings**.

If you used an earlier version, any job-site passwords it saved are deleted on first start.
Passwords may still be in your own backups of the data folder; change any you reused.

## Packaged builds (frozen)

Release downloads are zip files built with PyInstaller. Desktop packaging is frozen: it is not
being developed or checked in this version, and the builds are unsigned.
