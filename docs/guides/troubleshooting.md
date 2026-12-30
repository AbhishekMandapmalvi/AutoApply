# Troubleshooting

The log is `backend.log` in the `.autoapply` folder of your home directory. Before sharing it,
read it: it can contain company names.

## The app does not start

- Activate the virtual environment, then run `python setup_env.py`. "No module named ..." means
  one of these was missed.
- All ports 5000 to 5010 busy: set `AUTOAPPLY_PORT`.
- With `--gui`, a second copy refuses to start. Look for the tray icon.

## No browser opens

Install Google Chrome, or run `playwright install chromium`.

## A company is "Not yet supported" or "Not monitored"

The entry says why. Try the board's address instead of the name (see
[Monitoring](monitoring.md)). A company that hosts its job list only on its own site cannot be
watched. "Not monitored (site rules)" is final: the app will not work around it.

## No postings

- Is monitoring paused? See the **Job monitoring** card, and use **Check now**.
- Is the company **Supported** and monitoring on for it?
- Lower **Minimum Match Score**, broaden titles and locations, check excluded keywords.
- "The site could not be reached" behind a corporate proxy: the app connects directly and does
  not support proxies.

## A posting is not in the apply queue

- Check **Questions** for unanswered questions and legal texts.
- A guessed job board must be confirmed under **Jobs → Companies**.
- Upload your resume under **My info → Resume**.
- Already applied or dismissed jobs are not queued.
- Choose **Check for new**.

## The form was not filled, or filled wrongly

Fix it on the form before you submit. Few real forms have been tried (see
[Platforms](platforms.md)). Use **Apply in my browser** instead.

## "Result unknown" after submitting

The app did not recognise the page after Submit; few real ones have been checked. Check your email, then **Mark as applied**
or **Mark as failed**. Do not retry until you know.

## The site says the application looks like spam

Set **Filling in forms** on **Apply** to **My own browser**. Do not expect the app to get around the check.

## Where is my data?

In `.autoapply` in your home directory:

| Path | Contents |
|---|---|
| `config.json` | Settings |
| `autoapply.db` | Companies, postings, answers, queue, applications |
| `resumes/` | Your resume, and earlier ones that applications were sent with |
| `default_resume.pdf` / `.docx` | Your resume, if uploaded with an older version |
| `evidence/` | Confirmation screenshots |
| `browser_profile/` | The app's browser |
| `profile/`, `uploads/` | Left from the resume features of older versions; no longer used |
| `backend.log` | Log |

To back up, stop the app and copy the folder. It contains personal data.
