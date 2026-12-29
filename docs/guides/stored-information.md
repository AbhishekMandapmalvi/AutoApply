# Stored information

**Stored info** holds what the app may put into application forms. It is stored in the database
on your computer. Eligibility, legal and demographic answers, and salary expectation, are hidden
until you choose **Reveal**.

## Your profile fills itself in

The app copies your profile and the application answers from Settings into the store when it
starts and whenever you save them. It skips empty fields and anything that looks like a password.

- An answer you edited here is never overwritten. One you have not edited follows the profile.
- An answer you deleted is not copied again. **Import existing answers** brings it back.

## Adding answers

- **Import existing answers** runs the same copy now, including answers you deleted.
- **Add** or **Add answer** creates one. An answer has a question, an answer type (text, single or
  multiple choice, yes or no, number, date), a category and optionally one **company** it applies
  to. A company answer wins over a general one.
- **Needs answers** saves what you type there.
- **Export** downloads all answers and approvals as a file. It contains your sensitive values.
- **Delete all** removes every answer and legal approval.

## When an answer is filled

The app fills a question by itself only in these cases:

1. **A standard field** of the form: first name, last name, preferred name, email, phone or
   location.
2. **The same question.** Capital letters, punctuation and "(optional)" or "(required)" are
   ignored.
3. **A wording you accepted** earlier as the same question.

A very similar question is never filled. **Needs answers** asks "Is it the same question?" once.

Examples, with "How did you hear about this job?" stored as "A friend":

| The form asks | What happens |
|---|---|
| how did you hear about this job (Optional) | Filled: same question. |
| How did you hear about this job opening? | You are asked whether to use "A friend". |

With "Years of C experience" stored, "Years of C++ experience" is only ever a suggestion: symbols
change the meaning.

## Choices

A choice answer must equal exactly one of the offered options. A stored "Yes" fills options
"Yes / No", but not "Yes, I am / No"; you are asked. A required checkbox is never filled with
"No".

## Eligibility and legal questions

Work authorization, sponsorship, visa, clearance, age, citizenship, consent and similar questions
are never guessed: no near matches and no defaults.

- With "Are you authorized to work in the United States?" answered, the same wording is filled.
  "Are you authorized to work in the US?" is asked again.
- "Are you authorized to work in the country of this role?" means something different for each
  job, so the app adds the job's location to the question and stores the answer per location.
- The imported answers "Work Authorization" and "Visa Sponsorship Needed?" fill a form only if
  it asks in those words. Expect to answer each new wording once.

A legal answer given on **Needs answers** applies to one company only.

## Legal texts

Forms may require you to accept a text. Nothing is accepted unless you approved that exact text
for that employer, under **Needs answers → Legal texts**. A changed text needs a new approval.
**Withdraw approval** stops it being used.

## Which questions are known in advance

Only Greenhouse publishes each job's questions. For Ashby and Lever they are read when the app's
browser first opens the form. When you apply in your own browser, and for Workday, the app may
not know them; answer those on the form.
