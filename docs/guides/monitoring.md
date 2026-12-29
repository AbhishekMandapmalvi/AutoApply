# Monitoring

AutoApply reads the job feeds of the companies on your list. It does not search the web or job
boards for new companies.

## Add a company

**Companies → Add a company**. Enter a name, a careers page address, or both. Addresses that name
a board work best:

| Platform | Example address |
|---|---|
| Greenhouse | `https://job-boards.greenhouse.io/figma` |
| Ashby | `https://jobs.ashbyhq.com/linear` |
| Lever | `https://jobs.lever.co/palantir` |
| Workday | `https://<employer>.wd5.myworkdayjobs.com/<careers site>` |

A Workday address must include the careers site name. A bare company name is tried on
Greenhouse, Ashby and Lever. Company careers pages on the company's own domain are not read.

Each entry shows one of these:

| Status | Meaning |
|---|---|
| Looking up… | The job board is being found. |
| Supported | It will be checked. |
| Not yet supported | No board was found, the platform is not supported, or the lookup failed. The entry says why; temporary failures are tried again. |
| Not monitored (site rules) | The site's rules do not allow it, or it showed a human check. The app stops there. |

A board found from the name alone says **Job board guessed from the name, please check**. Open
the board, then confirm it or edit the address. Its jobs are not queued until you confirm.

**Edit** changes the name or address, or switches monitoring off for that company. **Remove**
deletes the company and its saved postings. The **Submit unattended** switch is disabled: there
is no unattended submit.

The **Platform split** at the bottom counts your companies by platform.

## When checks happen

Each company is checked 4 times a day by default (**Settings → Checks per Day**, 1 to 24), only
while the app is running and the computer is awake. A check missed meanwhile runs afterwards.
The **Job monitoring** card on the Dashboard has **Pause monitoring** (stays paused after a
restart), **Check now** and a **Check schedule** showing the last and next check per company.

A posting is closed after it is missing from two successful checks in a row. A failed check
changes nothing.

## Postings

**Postings** lists open jobs that match your preferences, the most recently published first (a
job with no publication date counts from when the app first saw it). A job is marked **New** only
if it appeared after the company's first check; **New only** shows just those.

- **Open apply page** opens the employer's page.
- **Mark applied** records, on your word, that you applied.
- **Dismiss** hides the job. **Undo** brings it back.

### Filters

Narrow the list by role name, country, state or region, city, level, company, remote and who
can apply. The number beside a choice is how many jobs you would see. **Show** switches between jobs that
match your preferences and all jobs at the companies you watch. Filters are kept until you press
**Clear filters**.

Role names, countries, states, cities, levels and companies each take several choices. Type a role
name and press Enter to add it.

- Within one filter, a job needs to fit **any** choice: New York and Oregon shows jobs in either.
- Across filters it must fit **all** of them: those states, and one of the levels.
- A state narrows only its own country, and a city only its own state. United States and Canada with
  New York shows New York and all of Canada.

**The filters count everywhere.** The app only asks questions, shows legal texts and prepares
applications for matching jobs that fit them, and the Dashboard counts only those. This includes the
role name and the company, so clear a quick search when you are done. Prepared applications that no
longer fit leave the apply queue and return when you change the filter back; one you have open in
the app's browser stays.

The app reads these from what each posting says and does not guess:

- **Place:** some employers write only "Hybrid" or "Distributed"; those are under **Not stated**. A
  job listed as "Remote - US" has a country but no state, so choosing a state hides it.
- **Level:** taken from the title. "Program Manager" names no level and is under **Not stated**, so
  tick that too when you look for entry or mid-level jobs.
- **Hide jobs that:** tick what rules you out. The number is how many jobs each box hides; jobs
  that state no rule stay.
  - **Say they do not sponsor visas.** Most postings do not mention sponsorship; ask the employer.
  - **Take only US citizens**, or **only US citizens and permanent residents**: rules such as "must be
    a U.S. citizen" and "US persons" (citizens, permanent residents, refugees and asylees).
  - **Need a security clearance**, also where being able to get one is enough. US clearances normally
    need US citizenship. A clearance that is only a plus, or listed under a heading such as "What we
    value", does not count.

  Read the posting before you apply: unusual wording can be missed, and an application form may ask
  about this although the posting does not.

A job matches when its score reaches your **Minimum Match Score** (default 75). Companies on
**Companies to Skip** and jobs with an excluded keyword never match. See [Scoring](scoring.md).
When you change these settings, open postings are scored again.

## Limits

- Workday is read from the employer's sitemap: title and place come from the page address, with
  no description or salary. If a sitemap may be cut off, jobs are not closed just because they
  are missing from it.
- Feed reading has been tested on saved real responses. A run over several days on live feeds has
  not yet been recorded. See [Platforms](platforms.md).
