# How postings are scored

Every posting read from a company's job feed gets a score from 0 to 100 against
your job preferences. A posting **matches** when the score is at least your
minimum match score (default 75).

## Formula

    score = round(100 * earned / possible)

Only criteria you have set, and that the posting gives enough information to
judge, are counted in `possible`. With no include-keywords, a full title and
location match therefore scores 100.

| Criterion | Weight | Counted when | Points earned |
|---|---|---|---|
| Title | 35 | you listed job titles | 35 if the title contains one of yours as a phrase; 20 if it shares at least half of its main words, and not only a general one such as "manager" or "engineer" |
| Location | 20 | you listed locations or chose remote only, and the posting says where it is | 20 on a match |
| Salary | 20 | you set a minimum salary and the posting's salary can be read | 20 if the low end of its range is at least your minimum |
| Keywords | 25 | you listed include-keywords and the posting has a description | 25 x hits / n, where n is the number of keywords, at most 5 |

If nothing can be counted, the score is 0.

A posting scores 0, whatever else it matches, when its title or description
contains an exclude-keyword, or the company is on your blocked list.

## Postings with only a title

A Workday company is read from its sitemap, which holds page addresses and
nothing else. The title and the place are read back from the address, so
punctuation is lost and only the primary place is known. There is no
description and no salary. For these postings:

- the score comes from the title and location only, so it says less than a
  score for a posting with a description;
- include-keywords are not counted, and exclude-keywords are only checked
  against the title;
- if include-keywords are your only criterion, the score is 0.

## How text is compared

- Whole words only: "Engineer" does not match "Engineering", and "Java" does not
  match "JavaScript". Case and accents are ignored. "Sr" and "Jr" mean "Senior"
  and "Junior". A keyword also matches its plural ("API", "APIs").
- A posting may list several offices; any one of them can match.
- US state abbreviations equal state names ("CA", "California"), and a US state
  implies the United States. "NYC" and "New York City" mean "New York"; "US" and
  "USA" mean "United States".
- "San Francisco, CA" matches "San Francisco" but not a city of the same name in
  another state or country.
- A location such as "Remote - US" matches remote postings for that region, and
  remote postings that name no region.
- With "remote only", any remote posting earns the location points and your
  listed locations are not used.

Salaries are compared as numbers: hourly and monthly figures are converted to
yearly ones, and currencies are not converted.

Scoring does not look at earlier applications. Duplicates are handled where
postings and applications are stored.
