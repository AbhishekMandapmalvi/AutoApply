# Running in the background without the desktop app

Job monitoring runs inside the AutoApply server. The desktop window is not needed: you can run
the server on its own and open the dashboard in a browser when you want to look.

This needs a source checkout with a virtual environment (see [Setup](setup.md)). The packaged
desktop app always opens its window.

## Before you start

1. Run the server once in a terminal and finish the setup wizard:

   ```bash
   python run.py --no-browser
   ```

   It prints the address, for example `http://localhost:5000`.
2. Add companies on the **Companies** screen.
3. Stop it with `Ctrl+C`.

Set `AUTOAPPLY_PORT` if you want the address to stay the same. Without it, the first free port
from 5000 to 5010 is used.

Run one copy at a time. Do not leave a background server running and open the desktop app as
well: both would check the same companies and share one database.

The server listens on `127.0.0.1` only, so it cannot be reached from other computers. Never set
`AUTOAPPLY_DEV`, which switches off the access token.

Companies are checked only while the computer is on and awake. A check that fell due while the
server was not running happens after it starts.

In the examples below, replace `/path/to/AutoApply` with the folder of your checkout.

## Windows: Task Scheduler

`pythonw.exe` runs the server without a console window.

1. Open **Task Scheduler** and choose **Create Task**.
2. **General**: give it a name. Keep **Run only when user is logged on**.
3. **Triggers**: **New**, then **At log on** for your own account.
4. **Actions**: **New**, then **Start a program**.
   - Program: `C:\path\to\AutoApply\venv\Scripts\pythonw.exe`
   - Arguments: `run.py --no-browser`
   - Start in: `C:\path\to\AutoApply`
5. **Settings**: clear **Stop the task if it runs longer than** and keep **Do not start a new
   instance**.
6. **Conditions**: clear **Start the task only if the computer is on AC power** if a laptop
   should keep checking on battery.

**Run** starts it straight away. **End** stops it at once, without a clean shutdown; the database
is built to survive this. For a clean stop, send the request below from PowerShell (use your
port):

```powershell
$token = Get-Content "$env:USERPROFILE\.autoapply\.api_token"
Invoke-RestMethod -Method Post http://127.0.0.1:5000/api/shutdown -Headers @{ Authorization = "Bearer $token" }
```

## macOS: launchd

Save this as `~/Library/LaunchAgents/local.autoapply.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.autoapply</string>
  <key>ProgramArguments</key>
  <array>
    <string>/path/to/AutoApply/venv/bin/python</string>
    <string>/path/to/AutoApply/run.py</string>
    <string>--no-browser</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict><key>AUTOAPPLY_PORT</key><string>5000</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key>
  <dict><key>SuccessfulExit</key><false/></dict>
</dict>
</plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.autoapply.plist   # start now and at login
launchctl bootout gui/$(id -u)/local.autoapply                                  # stop
```

## Linux: systemd user service

Save this as `~/.config/systemd/user/autoapply.service`:

```ini
[Unit]
Description=AutoApply job monitoring

[Service]
ExecStart=/path/to/AutoApply/venv/bin/python /path/to/AutoApply/run.py --no-browser
Environment=AUTOAPPLY_PORT=5000
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now autoapply   # start now and at login
systemctl --user stop autoapply           # clean stop (SIGTERM)
loginctl enable-linger "$USER"            # optional: keep running while signed out
```

Opening sign-in or application pages needs a graphical session. Checking companies does not.

## Checking that it works

- Open `http://127.0.0.1:5000` (your port). The **Job monitoring** card on the dashboard shows
  whether monitoring is running and, under **Check schedule**, the last and next check of each
  company.
- The log is `backend.log` in the `.autoapply` folder of your home directory.
- **Pause monitoring** stays in effect after a restart, until you resume it.
