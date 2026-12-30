# My info

**My info** holds what the app may put into application forms. It is stored in the database
on your computer. Eligibility, legal and demographic answers, and salary expectation, are hidden
until you choose **Reveal**.

## Start with "About you"

Answer the short list at the top first. Most answers that forms ask for are worked out from it:

| You state | Worked out |
|---|---|
| Citizenship | permission to work and sponsorship in those countries; citizenship or residence in a sanctioned country |
| Status in the United States | U.S. permission to work, sponsorship, U.S. person status, kind of visa |
| Every company you have worked for | whether you worked at the company you apply to; your current or most recent company |
| How soon you can start | start date and notice period |
| The two lists to tick | age, office work, relocation, salary range, relatives, other jobs, restrictions, government work, leading engineers |

- Worked-out answers are marked as such. Press **Change** on one to store your own; yours is always used
  first. Delete yours to go back to the worked-out one.
- Check them once. In the lists, what you leave unticked counts as "No", except for being at least 18.
- What does not follow for certain is asked. Examples: sponsorship with an "Other work permit", and a
  company whose name is only similar to one on your list.
- Questions that only some forms ask and that do not follow from your facts are under
  **More questions some forms ask**. You can leave them until **Questions** asks.

## Your profile fills itself in

The app copies what you entered in the setup wizard, or in Settings of an earlier version, into the
store. It skips empty fields and anything that looks like a password.

- An answer you edited here is never overwritten. Your changes to contact details also go into the profile
  that resume writing uses.
- An answer you deleted is not copied again. **Import existing answers** brings it back.

## Adding answers

- **Import existing answers** runs the same copy now, including answers you deleted.
- **Add** or **Add answer** creates one. An answer has a question, an answer type (text, single or
  multiple choice, yes or no, number, date), a category and optionally one **company** it applies
  to. A company answer wins over a general one.
- **Questions** saves what you type there. It has a section per company. An answer to a question
  that only one company asks is saved for that company, unless you untick **Use this answer only for**.
  Its other jobs then use the same answer. **Saved answers** in each section can be changed or deleted
  at any time. Questions that suit every company are in the first section.
- **Applying** saves what you fill in yourself on a company's form, once it was submitted. A one-time
  security code that the site asks for is never saved.
- **Export** downloads all answers and approvals as a file. It contains your sensitive values.
- **Delete all** removes every answer and legal approval.

## When an answer is filled

The app fills a question by itself only in these cases:

1. **A standard field** of the form: first name, last name, preferred name, email, phone or
   location.
2. **The same question.** Capital letters, punctuation and "(optional)" or "(required)" are
   ignored.
3. **A wording you accepted** earlier as the same question.
4. **A question many employers ask in their own words**, see below.

Any other similar question is never filled. **Questions** asks "Is it the same question?" once.

Examples, with "How did you hear about this job?" stored as "A friend":

| The form asks | What happens |
|---|---|
| how did you hear about this job (Optional) | Filled: same question. |
| How did you hear about this job opening? | You are asked whether to use "A friend". |

With "Years of C experience" stored, "Years of C++ experience" is only ever a suggestion: symbols
change the meaning.

## Asked once, used everywhere

Employers word some questions differently. Choose a standard answer for these under **My info**, or
when **Questions** asks; it is the same answer in both places. The app turns it into the wording of
each form, if exactly one choice there means the same:

- permission to work, and need for visa sponsorship: once per country, for the country you live in and
  those in your postings filter
- whether you worked at the company before: checked against your list of companies. Without the list, only
  a "No" is reused, and never for your current company
- how you heard about the job, highest education, current company
- current job title, most recent school, earliest start date, expected salary, total experience
- working from the job's office, and accepting the listed salary range: only a "Yes" is reused
- a non-compete or non-solicit restriction, relatives at the company, another job or business, and
  citizenship or residence in a sanctioned country: only a "No" is reused
- U.S. person status, being at least 18, work for the U.S. government, notice period, relocation help,
  contacting your current employer, where you plan to work from
- years of software engineering, of leading engineers and in total, put into each form's ranges; if two
  ranges fit, or none, you are asked
- gender, race or ethnicity, veteran status, disability, sexual orientation,
  transgender, LGBTQ+, pronouns

Fill in the rows under **My info** and press **Save** on one, or **Save all** at the bottom of the page.

Facts are also combined where the result is certain:

- **Where you live**: your state or city in a list, or city, state and ZIP code in one field. If a list has
  both a state and an area of it, only a city named there is chosen.
- **Permission to work and sponsorship in one choice**: from your U.S. status or citizenship.
- **Moving and working from the office**: "Yes" only if you agreed to both.
- **Experience in one kind of professional work**: never longer than your total. "3+ years of Go in
  production" gets "No" if you have worked for 2 years in total; otherwise you are asked.
- **A degree "or higher"**: from your highest education.

If a form has no choice that clearly fits, you are asked in that form's words. Whole years can fall between
choices such as "More than 3 but less than 5"; store 3.5 instead of 3 if that is closer.

A question such as "If yes, please explain" waits until the question before it is answered. If it
then does not apply, a required field gets "N/A".

## Choices

A choice answer must equal exactly one of the offered options. A stored "Yes" fills options
"Yes / No", but not "Yes, I am / No"; you are asked. A required checkbox is never filled with
"No".

## Eligibility and legal questions

Work authorization, sponsorship, visa, clearance, age, citizenship, consent and similar questions
are never guessed: no near matches and no defaults.

- "Are you authorized to work in the country of this role?" is answered for the job's country. If the
  job lists several countries, or an unknown one, its location is added to the question instead.
- Combined questions, such as "authorized to work without sponsorship", and other questions about
  citizenship are asked in the form's own words.
- The imported answers "Work Authorization" and "Visa Sponsorship Needed?" count for the country in your
  stored profile, and for no other. **My info** shows them with that country's name.

A question about the job itself, such as its job code, is never stored. Fill it in on the form.

A legal answer given on **Questions** applies to one company only.

## Legal texts

Forms may require you to accept a text. Nothing is accepted unless you approved that exact text
for that employer, under **Questions → Legal texts**. A changed text needs a new approval.
**Withdraw approval** stops it being used.

## Which questions are known in advance

Only Greenhouse publishes each job's questions. For Ashby, Lever and Workday the app does not know
them; answer them on the form, and save them on the answer sheet for the company's other jobs.
