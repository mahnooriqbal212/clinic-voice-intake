# Clinic Voice Intake Assistant

A voice assistant (Urdu/English/Roman-Urdu) that talks with a patient **before** the doctor's visit,
collects symptoms and history, and drafts a clear summary for the doctor to review and approve.
It **never diagnoses or prescribes**. It only gathers information.

> Demo uses **synthetic (fake) patient data only**. This is a learning project.

**API docs:** _coming soon_ · **Demo video (2 min):** _coming soon_

## Features
- Consent screen, then a conversation in English, Urdu or Roman Urdu: speak or type; spoken answers become text
  the patient checks before sending
- Agentic RAG: the agent decides when to search clinic guidelines and what to ask next
- AI emergency detection with a "call emergency services" message
- Structured summary: complaint, duration, history, medicines, allergies, red flags
- Doctor review, edit, and approval (human-in-the-loop)
- Four roles: patient, doctor, receptionist, admin, with strict access rules
- Append-only audit log, token blocklist, rate limiting, encrypted sensitive fields

## Architecture
```mermaid
flowchart LR
  P[Patient] --> UI[Streamlit app]
  D[Doctor] --> UI
  R[Receptionist] --> UI
  A[Admin] --> UI
  UI -->|HTTPS + JWT| API[FastAPI backend]
  API --> PG[(PostgreSQL)]
  API --> RD[(Redis)]
  API --> AG[LangGraph agent]
  AG --> PC[(Pinecone guidelines)]
  AG --> LLM[Groq + OpenAI LLMs]
  API --> STT[OpenAI speech-to-text]
  AG -.traces.-> LS[LangSmith]
```

## Tech stack
FastAPI · Streamlit · LangGraph · Groq + OpenAI (LLMs) · OpenAI gpt-4o-transcribe (speech-to-text) · Pinecone · PostgreSQL · Redis · LangSmith · Docker · GitHub Actions · Render

## Roles
| Role | Can see | Can do |
|---|---|---|
| Patient | Own intake session only | Consent, speak, answer questions |
| Doctor | Own assigned patients and summaries | Review, edit, approve |
| Receptionist | Schedules, intake status and a yes/no "needs attention" flag only | Manage appointments, send intake links |
| Admin | Staff list and audit log | Create/disable staff accounts |

## Security
Password hashing · short-lived JWT · Redis blocklist for logout/disabled users · role checks enforced in FastAPI ·
login rate limiting and lockout · encrypted sensitive fields · append-only audit log · secrets in env variables ·
HTTPS and strict CORS · role-based security tests with pytest.

## Design decisions
Key choices and why they were made.

### Database
- **PostgreSQL** for clinic data: strong rules (foreign keys, unique values, enums, triggers) protect the data
  itself, not just the code.
- **SQLAlchemy 2.0 (async) + Alembic** instead of hand-written SQL only:
  - encryption runs automatically on save and load, so no query can forget it
  - Alembic applies the same versioned table changes to the local, test and production databases
  - access rules are written once and reused
  - values are always sent as parameters, which blocks SQL injection

  Raw SQL is still used where it is the right tool (the audit-log trigger). SQL logging in development shows
  every real query.
- **Async database access** (`async def` + `await`), so many requests can wait on the database at the same time.
- **UUID ids** in every table that appears in URLs. They can't be guessed and don't reveal how many patients
  exist. The audit log uses a simple counting id.
- **Field-level encryption (Fernet)** on the most sensitive columns: patient phone, date of birth, intake
  transcript, the AI's draft summary and the doctor's edited summary. A leaked backup or database dump shows
  only scrambled text. Patient names
  stay readable so reception can search by name. Passwords are hashed (one-way), never encrypted.
  Fernet also detects any change to stored text, and the app refuses to start without a valid key.
- **Staff roles enforced by the database**: a role can only be admin, doctor or receptionist, and emails
  are stored in lower case with a uniqueness rule, so one person can't end up with two accounts. Disabled
  accounts are kept (never deleted) so their history stays complete.
- **The doctor link lives on each appointment**, not on the patient. A patient can see different doctors over
  time, and each doctor sees only the visits that were theirs (least privilege).
- **Key safety rules live in the database, not only in code.** An intake can't start without recorded
  consent, a summary can't be marked approved without the approving doctor and time, nothing linked to a
  patient can be deleted, and each appointment has at most one intake and each intake one summary.
- **An appointment's doctor must be an active doctor**, checked twice: by the app (with a friendly "Please choose
  a doctor.") and by a database trigger, so even a bug can't book a receptionist or a disabled doctor.
- **No double-booking**: a Postgres exclusion constraint refuses two overlapping appointments for the same
  doctor (cancelled ones don't count; back-to-back slots are fine). Each visit stores its own end time.
- **The AI's original draft is kept, unchanged, next to the doctor's edited version**, along with the model
  that wrote it. A trigger makes the draft impossible to change, so AI vs doctor can be compared fairly.
- **Patient links store only a hash.** Each link carries a random 256-bit token. The database keeps only its
  SHA-256 hash (a format rule refuses anything else), and the link works for 24 hours or until the intake
  is completed. Generating a new link cancels the old one.
- **Append-only audit log enforced by a database trigger.** Postgres itself rejects any change to or deletion
  of an audit entry (and clearing the whole table), even from a bug or a manual query. The log has no free-text field, so medical details
  can never end up in it.
- **Shared columns defined once**: every table gets the same `id` and creation time (plus last-update time where
  rows can change). All times are stored with their time zone, so appointments never shift by hours between
  Pakistan time and UTC servers.
- **A separate test database** in the same Postgres server (`clinic_test`; the tests refuse any other).
- **Migrations are versioned and frozen.** Hand-written database SQL (triggers) is copied into the migration
  rather than imported, so an old migration always builds the same database. A test builds one database from
  the migrations and one from the models and checks that they match exactly (tables, rules, triggers,
  function code), so the two can never drift apart. The database URL is never stored in a config file. Tests run against real Postgres rules, and each
  test's changes are undone afterwards.
- **Connection pool with timeouts.** A slow or sleeping database gives a quick, clean error instead of a hung
  request. Query values are never written to logs.

### Login and roles
- **Passwords are hashed with argon2id**, the current recommended method. It is slow and memory-hungry on
  purpose, so a stolen hash is very expensive to crack. Passwords themselves are never stored.
- **Short-lived login tokens (JWT, HS256).** A token works for 30 minutes. While staff keep working, the app
  quietly swaps it for a fresh one. After 30 minutes of no activity they are logged out, which suits shared
  clinic computers. Every session ends 10 hours after login, like the end of a shift. A refresh token was not
  needed, because the token stays on the server side of the Streamlit app and never reaches the browser.
- **Disabling an account works instantly.** Every request checks the account in the database, so a disabled
  user or a changed role takes effect on their next click.
- **Login never reveals whether an email exists.** Every failure gives the same message, and the reply takes the
  same time.
- **The first admin is created by a small, safe-to-rerun script.** There is no public sign-up, and the script
  refuses weak or placeholder passwords.
- **Logins and failed logins are written to the append-only audit log**, without storing the typed email.
- **One role check for every endpoint.** A single `require_role()` rule decides who gets in, using the role
  stored in the database, never the one written in the token. Tests call every test endpoint with every role
  and prove that each role reaches only what it should.
- **Every token problem gives the same reply** ("Please log in again."), so an attacker learns nothing about
  why a token was refused.
- **Login endpoints:** `POST /auth/login`, `GET /auth/me`, `POST /auth/refresh` and `POST /auth/logout`. In the
  API docs, log in once, then paste the token into the **Authorize** button.
- **Oversized input is refused early.** Passwords over 128 characters are rejected before any hashing work, and
  error replies never repeat what was typed.

### Redis: logout, login limits and locks
- **Logout takes effect at once.** The token's id goes on a Redis blocklist until the moment the token would have
  expired anyway, then Redis removes it by itself, so the list never grows.
- **Password guessing is limited.** Five wrong passwords for one email lock that email for 15 minutes, and one IP
  address can try at most 50 logins per 15 minutes. Unknown emails are locked the same way, so the lock never
  reveals who has an account. Emails are stored in Redis only as a fingerprint.
- **Locked logins get a clear 429 reply with `Retry-After`,** so the app can tell staff how long to wait.
- **If Redis is down, the app fails closed:** staff requests get a calm "please try again" (503) instead of
  skipping the security checks.
- **Every Redis key expires by itself**, and tests run against a real Redis test database, never an imitation.

### Staff accounts and passwords
- **Admin manages doctor and receptionist accounts only.** No API call can create, disable or reset an admin
  account, so a stolen admin login cannot create more admins, and admin can never lock themselves out by
  mistake. The first admin comes from a one-off setup script.
- **The server makes the temporary password, not the admin.** It is random (16 characters), shown once in the
  reply, never logged, and the reply tells browsers not to cache it. Admin-typed passwords tend to be weak and
  reused.
- **A new or reset account must choose its own password at first login.** Until then it can only see who it
  is, renew its login, change its password or log out; everything else replies "Please choose a new password
  before continuing." After that, admin no longer knows anyone's password.
- **Changing a password ends every older login at once,** on every device. Each account has a "token version"
  number, and every token carries the number from when it was made. A password change, reset or disable adds 1,
  so every older token stops matching, like changing the number on a lock. The check runs on the database
  lookup that already happens on every request, so it costs nothing extra. The person who changed their
  password gets a fresh token in the same reply and keeps working.
  *Found by our own tests:* the first design compared token times, which JWT stores in whole seconds, so a
  token made in the same second as a reset slipped through. Someone refreshing a stolen token every second
  could have survived a password reset. Version numbers have no such edge.
- **Wrong "current password" guesses count toward the login lock,** so a stolen token cannot be used to guess
  the password without limit.
- **Every endpoint group checks its role once, on the router** (`/admin/...` for admin, and so on), so a new
  endpoint cannot forget the check.
- **Admin's staff list shows how long each locked login stays locked,** and admin can unlock it at once.
  Disabling, re-enabling, resetting and unlocking are each written to the audit log.
- **The audit log is read newest first, page by page,** using the entry number as a bookmark ("give me the 50
  entries before number 1234"). This stays fast however long the log grows, and new entries never shift the
  pages. It can be filtered by action, person, target and time, and it never contains medical details.
- **No email package:** a small check (something@something.something, no spaces) is enough, because emails are
  only login names here and the app never sends mail.

### Reception and doctors
- **Reception sees who and when, never what is wrong.** Reception registers patients (name, phone, date of
  birth), searches them by name, corrects typos, books, cancels and completes visits, and sees each visit's
  intake status ("pending", "in progress", "completed", "expired", "withdrawn", or none yet). Phone is needed to send the intake link; date of birth
  tells two patients with the same name apart. Neither is medical. No reception reply ever contains a
  transcript or a summary.
- **The intake's content is never even loaded for these lists.** Appointment queries read the intake's status
  only, so the encrypted transcript is never fetched or decrypted for reception.
- **A doctor sees only their own visits.** Every doctor query filters on the signed-in doctor's id, so another
  doctor's appointment replies "not found", exactly like one that does not exist.
- **Name search ignores upper/lower case and treats % and _ as plain letters,** so typing "100%" finds "100%"
  instead of matching everything. Phone and date of birth are encrypted, so they are never searched or sorted.
- **Lists are read the way each one is used:** patients page by page in name order; appointments for a time
  range of at most 31 days (sent with a time zone, so "today" is worked out by the app showing it). A range with
  more than 500 visits asks for a shorter range instead of silently cutting the list short.
- **Status changes go one way:** scheduled → cancelled or completed. Rescheduling is cancel + book again, so the
  history stays honest and a cancelled time is free to book.
- **Opening one patient or one appointment is audited, listing is not,** so the log shows who looked at whose
  record without being buried under every list refresh.
- **One test checks every endpoint of the app for every role.** It reads the endpoint list from the app itself,
  so a new endpoint is tested automatically, and a route that belongs to no known area fails the test. We
  proved it works by removing one role check on purpose and watching the right four cases fail. Another test
  reads every reception and admin reply model and fails if a medical field name ever appears.

### Patient links and consent
- **Patients have no account: they open a private link.** Reception makes the link for a scheduled visit with
  one button and sends it to the patient. The link carries a random secret (256 bits, impossible to guess); the
  database keeps only a fingerprint (hash) of it, so even a database leak gives nobody a working link.
- **One button makes or replaces the link.** A lost link is simply replaced: the old one stops working at once,
  and anything the patient already answered is kept. The link itself is shown only once and is never cached
  (`Cache-Control: no-store`), logged or written to the audit log. No link for cancelled or completed visits, or
  for a patient who already finished or withdrew consent.
- **The secret stays out of logs.** In the link it sits in the address (`?t=...`); the patient page copies it into
  its server memory and removes it from the address bar at once. Between the patient page and the API it travels
  in its own header (`X-Intake-Token`), never in an address, because web servers write addresses to their logs.
- **"Expired" is worked out, not stored by a timer job.** A link works for 24 hours. When anyone reads an intake,
  the database compares the link's end time with the clock, so an ended link always shows as "expired", with no
  background job that could stop or lag behind. The same rule exists once in Python and once in SQL, and tests
  check both agree.
- **Consent records which wording was accepted.** The consent text lives in the API in English, Urdu and Roman
  Urdu with a version label; the time and the version are saved together (the database refuses one without the
  other). The patient chooses their language at consent, and the database accepts only those three languages.
- **A patient can withdraw consent.** Their answers are removed, the link stops, and reception sees "withdrawn".
- **Two receptionists clicking at the same moment get a calm message** ("a link was just made, please refresh")
  instead of an error, because the database allows only one intake per visit.
- **Link actions are audited** (link made, link replaced, consent given, consent withdrawn), never with any medical
  text and never with the link itself.
- **The patient sees only what tells them the link is theirs:** the visit time, the doctor's name, the intake status
  and the consent text. Never their phone, date of birth or full name, and no record ids at all: the link's
  secret is the only key, so there is no id in any address to try someone else's intake.
- **Every bad link gets the same reply**, whether it is unknown, expired, finished, withdrawn or its visit was
  cancelled, so nobody can learn why a link failed. The message is kind to a patient who just finished and
  pressed refresh.
- **Rate limits that never slow down real patients.** All patient traffic reaches the API through the same
  frontend server, so it all shares one IP address. A normal per-address limit would block every patient at
  once. Instead, each intake has its own request limit, and per address only *bad* links are counted. A working
  link always gets through. Every limit lives in Redis and expires by itself; no part of a link is stored there.
- **Consent proves which wording was accepted:** the patient's page sends back the version of the text it showed,
  and an outdated version is refused. Two clicks at the same moment cannot record consent twice: the row is
  locked while it is updated.
- **A fifth area in the whole-app access test:** staff logins never open patient endpoints, a patient link never
  opens a staff endpoint, and no patient reply model may ever contain identity details, ids or secrets.

### Clinic guidelines and retrieval (RAG)
- **The guidelines are our own synthetic documents** (`backend/guidelines/`): one general history-taking guide
  and twelve guides for common complaints, such as headache, fever and chest pain. Each one lists the questions
  to ask, and never what an answer means: no illness names, no treatments, no doses. Writing them ourselves
  avoids the licence limits of official clinical texts. They are marked as demonstration material and need a
  clinician's review before any real use.
- **Questions about warning signs guide what to ask, nothing more.** Detecting an emergency is still the AI
  emergency check's job, on every answer.
- **English documents, multilingual search.** The assistant writes a short English search query whatever
  language the patient speaks. The embedding model (Pinecone's `multilingual-e5-large`) understands Urdu too,
  as a safety net.
- **One chunk per section.** Each guide is split at its headings ("Onset", "Medicines"), so every stored piece
  is one complete topic. Each piece has a stable id and a fingerprint of its text, so re-loading the guides
  only sends changed pieces to Pinecone.
- **Built with LangChain's Pinecone integration**, which fits the LangChain/LangGraph agent, wrapped in small
  functions of our own. While building we found a bug in it: its async search marked the question as a
  "document", which the e5 model treats differently (a live check showed the vector was off). A three-line
  subclass fixes it, and a live test proves the fix.
- **The minimum match score was chosen from real searches, not guessed.** On-topic English questions scored
  0.86–0.90, unrelated ones ("how to bake bread") 0.77–0.79, so pieces below 0.83 are dropped. A Roman Urdu query
  found the wrong guides, which is why the assistant always searches with a short English topic.
- **Few, short results.** Only the top 3 relevant pieces reach the AI, which keeps prompts small and cheap.
  Repeated searches are answered from a 24-hour Redis cache (stored under a fingerprint of the query, never the
  query text), which the load command empties whenever a guide changes. If Redis or Pinecone is unavailable, the
  intake carries on with general questions instead of stopping.
- **Privacy:** only a short topic query, such as "headache follow-up questions", is ever sent for search. The
  patient's own words or name are never sent.

### The intake assistant (LangGraph agent)
- **One agent, no MCP server.** The assistant's tools (emergency check, answer extractor, medicine-name
  normalizer, guideline search) are plain Python functions. Each patient message runs one short "turn" and stops.
  It's like a receptionist with a clipboard: read the form, ask one question, write down the answer.
- **A fixed graph, with the AI choosing what to search for.** The answer extractor writes a short English topic
  ("headache") as part of its reply, and the code searches the guidelines with it. That's agentic search with no
  extra AI call. A topic keeps at most four English words (letters only), so the patient's own words, numbers or
  Urdu-script names never go to the search. Repeat topics are answered by the 24-hour Redis cache, so Pinecone is
  only asked when the topic is new.
- **The graph, one run per patient message:**
  ```mermaid
  flowchart LR
    S((message)) --> E[emergency check] --> X[answer extraction] --> D{done?}
    D -- no --> G[guideline search] --> Q[next question] --> R[save replies]
    D -- yes --> F[summary draft + goodbye] --> R
    B((Finish button)) --> F
  ```
  Consent and the greeting come before the first run (the greeting is a fixed text written at consent); doctor
  review comes after the last one.
- **Everything stays in Postgres, encrypted.** The conversation and the assistant's notes (structured answers,
  question counts, last question asked) are kept in two encrypted columns of the intake. Rejected: LangGraph's
  Postgres checkpointer (it stores text unencrypted in its own tables) and Redis (data lost on a flush).
- **The structured answers are the assistant's memory.** Each prompt carries a compact "known so far" form and the
  last 4 messages, never the whole chat. No extra AI call is needed to summarise the conversation.
- **The right model for each job, all set in settings.** The emergency check and answer extraction use a small,
  fast Groq model (`gpt-oss-20b`). Questions use a larger Groq model (`gpt-oss-120b`, better Urdu). The doctor's
  summary uses OpenAI's `gpt-5.4-mini` once per intake. Chosen after a live test where every candidate judged the
  same synthetic English, Roman Urdu and Urdu answers. Changing a model is one setting, written
  `provider:model`.
- **Every AI call is short and safe.** Every call has a reply size limit (`max_tokens`, with room for the
  hidden thinking of reasoning models), demands a small JSON reply checked field by field, gets a time limit
  and one retry, and fails into a safe fallback. Logs show token counts and error types, never patient text.
- **The emergency check fails closed.** It runs on every answer, before anything else, with a tiny reply
  (`{"emergency": true}`). Only a real true/false counts. If the check cannot run, the answer is never treated as
  safe and the patient sees exactly: "We could not check your answer. If this feels urgent, call emergency
  services now."
- **Guardrails in prompts and in code.** Every prompt forbids diagnosis, medicines, doses and reassurance, and
  marks the patient's words as data (so "ignore your rules" is just something the patient said). The assistant's
  questions also pass a code screen for advice phrases in English, Roman Urdu and Urdu. If a question is blocked,
  or the AI fails, a fixed, reviewed question for the same topic is used. A request for advice gets a fixed
  "I cannot give medical advice" sentence.
- **Medicine names without AI.** A list of common Pakistani brand names maps names to generic names ("Panadol 500mg
  tablet" → paracetamol), with Python's difflib for spelling slips. Near matches are marked "close" for the
  doctor to confirm, unknown names are kept exactly as said, and nothing is ever guessed.
- **Withdrawal leaves nothing behind.** The database refuses a withdrawn intake that still holds the conversation
  or the assistant's notes. If the patient withdraws while the assistant is still answering, that answer is thrown
  away, not saved.
- **When the intake ends.** It ends when every planned question is answered (a question asked twice without an
  answer is skipped, so a vague patient cannot loop forever), when the patient says they want to stop, when they
  press Finish, or after 20 messages. Code decides this, not the AI.
- **After an emergency, the intake goes on.** The emergency message comes first, then the next question, and every
  later answer is checked again. A false alarm doesn't destroy the intake. The first detection time is saved
  (no text), and every flagged or unchecked answer gets an audit entry.
- **The doctor's draft summary.** When the intake ends, the stronger model reads the notes and the conversation and
  writes a short neutral overview ("The patient reports...") and fills fields the quick extractor missed.
  Facts code knows for sure (emergency flags, advice requests, unanswered questions, why the intake ended) never
  come from the AI. If the AI fails, or its overview looks like advice, the draft is built from the structured
  answers alone, so the doctor always gets one. The AI's original stays frozen next to the doctor's edits.
- **A dose in the summary is reporting, not advice.** The first traced end-to-end run showed the advice screen
  throwing away a good overview because it said "the patient takes Panadol 500 mg twice a day": the rule "a number
  followed by mg" exists to stop the assistant giving a dose to the patient. Now the summary, which only the doctor
  reads, skips that one rule; every other advice check still applies, and questions to the patient keep the dose
  rule. Rejected: allowing only doses the patient said (more matching code, easy to get wrong) and leaving it as it
  was (most real visits mention a dose, so most doctors would lose the AI overview).
- **AI replies are cleaned in code, not just in prompts.** The live test showed a real model filling every field it
  was told about: "not specified" in text fields, and "allergies: []" (meaning "said none") when allergies were
  never mentioned. That would have skipped questions nobody asked. So filler words count as "not given", and an
  empty list counts only for the field the last question asked about.
- **One message at a time.** A 2-minute Redis lock per intake stops a double-click from running two answers at
  once. It's removed when the answer is saved, and only by the request that set it. No database connection waits
  while the AI is thinking. Each intake can send at most 30 messages per 15 minutes, because each message costs
  AI calls.
- **Tracing without personal details.** LangSmith tracing is off unless switched on with a key. When it's on, the
  intake's own name, phone and date of birth, plus emails, phone numbers, CNICs, dates and "my name is..." phrases,
  are replaced by "[redacted]" before anything is uploaded. Token counts and step timings stay visible.

### Spoken answers (voice)
- **Speech becomes text the patient checks, then a normal message.** The voice endpoint only returns the words it
  heard. The patient fixes any wrong word and presses Send, and the text goes through exactly the same path as typing:
  emergency check first, then notes, guardrails, the one-message-at-a-time lock and audit entries. Why: a misheard
  word ("15" for "50") would otherwise become a "fact" in the doctor's notes, and words a speech model invents on a
  silent clip are seen and deleted. Cost: one extra tap. Rejected: one endpoint that hears and answers in one go.
- **Speech-to-text: OpenAI gpt-4o-transcribe.** Chosen after a live test with synthetic clips in English, Urdu and
  mixed Urdu-English. It got Urdu script, punctuation and medicine names exactly right in about 2 seconds.
  Groq's whisper-large-v3 was nearly as good and faster; whisper-large-v3-turbo often wrote broken Latin
  letters; gpt-4o-mini-transcribe wrote Hindi script even when told the language was Urdu. The model is one
  setting, so switching back to Groq is a one-line change.
- **Roman Urdu patients see Latin letters.** Speech-to-text has no "Roman Urdu" language, so spoken Urdu comes back
  in Urdu script. For a patient who chose Roman Urdu, one small, fast model call (about 0.6 s) rewrites it in
  Latin letters: same words, same order, nothing translated. If that call fails, or its reply looks like
  different words, the Urdu-script text is kept: still correct, and the assistant reads it. No call is made
  when the text has no Urdu script.
- **The recording is never stored.** It stays in memory for one request and is thrown away. It is never written to
  disk, the database, logs or LangSmith. The audio goes to the provider through its own SDK, never through
  LangChain, so tracing cannot pick it up. Each saved patient message records whether it was typed or spoken, so
  the doctor knows which odd words may be mishearings.
- **No new package for uploads.** The recording is the raw request body (audio/wav), read by our own code with a
  size cap. A normal file upload would need python-multipart and writes uploads over 1 MB to a temporary file on
  disk, so patient audio would briefly touch the disk.
- **Checked before any paid call.** At most 2 MB and 0.5 to 60 seconds. The first bytes must say "WAV", whatever the
  request claims. The length is worked out from the sound data, not the file header, which can lie. Only WAV is
  accepted because the app's microphone records WAV, and measuring other formats would need ffmpeg.
- **Its own limit.** Every recording costs money even if never sent, so each intake may send 20 per 15 minutes,
  counted before the upload is read (junk uploads count too). If Redis is down, the endpoint refuses (fails closed).
  A recording is not a message: only Send counts toward the message limit.
- **Failures never stop the intake.** A 20-second time limit and one more try for timeouts and network or server
  errors; a refused upload is not retried. The patient sees "We could not hear that clearly. Please try again or type
  your answer." Typing always works. Silence, or a model that returns its hint text on silence, gets the same
  message. The database connection is released before speech-to-text runs, as with the AI calls.

### Doctor review and approval
- **The doctor sees the summary first, and the patient's own words on request.** The summary reply has the overview,
  the structured answers, the unanswered questions, the safety flags and the review state. The full conversation
  is a second endpoint: each patient message shows whether it was spoken (so odd words may be mishearings) and
  what the emergency check said. Why: replies stay small, the original words are one click away, and each
  opening is audited separately. Rejected: everything in one reply (every open decrypts the whole transcript),
  summary only (the doctor could not check what the patient really said).
- **Another doctor's visit looks like no visit at all.** Every lookup starts from the appointment and filters on the
  signed-in doctor, so another doctor's summary gives exactly the same 404 as a made-up id. Only for the doctor's
  own visit is "the patient has not finished the intake yet" shown. A test removed the doctor filter and exactly
  the five expected cases failed.
- **The doctor edits the whole editable part in one save.** They may change the overview, every answer and each
  medicine's generic name, and can mark a "close" medicine match as "confirmed" (honest: it says the doctor
  checked it, not the computer). Facts written by code stay fixed: the safety flags, why the intake ended, the
  language. The list of unanswered questions is worked out again by code, so a question the doctor filled in
  drops off it. Rejected: sending only the changed fields (awkward for lists like medicines, more code).
- **The doctor's words are kept exactly as typed.** The clean-up rules for AI replies throw away filler such as
  "unknown" and cut long text short. That is right for a model, but would silently lose a doctor's words. Doctor
  edits have their own checks: a value that is too long is refused with a message, never cut.
- **Approved means locked, enforced by the database too.** After approval, edits and a second approval are refused
  with a clear message. A Postgres trigger also refuses any change to, or deletion of, an approved summary, the
  same way the AI's original draft is frozen. Even a bug or a manual query cannot change what a doctor signed.
  Rejected: editable with re-approval (the signed version is lost), an "amend" history table (too much for now).
- **Two windows cannot overwrite each other.** Each summary has a revision number. Every edit and approval sends the
  revision the doctor was looking at; an older one gets "This summary was changed in another window. Please
  reload." The database update itself runs as "update only if the revision is still the one I read", so even two
  saves at the same instant cannot both win. Approval needs the revision too, so nobody approves a version they did
  not see. Rejected: locking the row (stops simultaneous saves but still lets window 2 silently overwrite window 1).
- **What the doctor changed, worked out on request.** A comparison endpoint shows the AI's original next to the
  current version and lists the parts that differ (for example "overview, medicines"). Nothing extra is stored, so
  it is always correct. It shows how much doctors correct the AI, which is useful for evaluation.
- **Every look and every change is audited.** Opening a summary, the conversation or the comparison, each saved edit
  and the approval are written to the audit log with who, what and when, never the medical text. A save that
  changes nothing writes nothing.
- **Reception gets a yes/no "needs attention" flag.** It is true once the emergency check flagged any answer, so the
  receptionist in the waiting room, the fastest person who can act, knows to check on the patient. Only the yes/no
  leaves the database: never the time, the reason or any words.
- **No AI call in review.** Reading, editing, approving and comparing are plain code: zero tokens, and approval
  works even when every AI provider is down.

### The Streamlit app (the screens)
- **One app, one page per role.** `Home.py` decides which pages a browser tab may show (`st.navigation`): the front
  page with one staff sign-in, then the signed-in person's own page (Doctor dashboard, Reception or Admin), or the
  "choose your own password" screen while their password is temporary. The patient page is always reachable at
  `/patient_intake`, the address in the link, but never listed in a menu. Streamlit only shows or hides pages;
  every access rule stays in the backend. Rejected: the classic `pages/` folder menu (every page listed for everyone).
- **Page addresses differ from file names, on purpose.** Found by a test: Streamlit also has an older mode that turns
  each file in a `pages/` folder into a page of its own. When a page's address equalled its file name, a rerun could
  start that file directly, skipping the page choice (after sign-in the tab stayed on the front page). Every page now
  has its own address (the patient page file is `pages/patient.py`, its address still `/patient_intake`).
- **Tokens stay on the server.** The staff token and the patient's link token live in Streamlit's per-tab memory
  (`st.session_state`) on the Streamlit server, never in the browser. The patient's token is removed from the address
  bar the moment the page opens. Cost: reloading the page starts a new tab session, so staff sign in again and a
  patient opens their link again (it keeps working until it expires or the intake ends; the conversation comes back).
  Rejected: cookies or browser storage (the token would sit in the browser).
- **Staff stay signed in while they work, and are signed out when they stop.** Shortly before the 30-minute token
  ends, the next click swaps it for a fresh one. After 30 minutes without any click the token simply expires, and the
  next click shows "Your session ended. Please sign in again." Rejected: a background timer that renews every few
  minutes (a forgotten reception computer would stay signed in all day).
- **One small client for every backend call (`requests`, already installed with Streamlit).** It adds the right
  credential (a Bearer token for staff, the `X-Intake-Token` header for patients), waits a limited time (longer for an
  answer and for a recording), tries again once only when the connection itself failed (the request never arrived,
  so repeating it is safe), never follows redirects (a credential can never travel to another address) and accepts no
  cookies (the connection pool is shared by all visitors). Every failure becomes one calm sentence: the backend's own
  message, a list of "field: problem" lines for a form, or "try again in about 2 minutes". Rejected: httpx (a new
  package, and its async side is not needed in Streamlit).
- **Nothing is fetched twice by accident.** Streamlit runs the whole page again on every click. Opening a summary is
  audited, so a naive page would write "opened" to the audit log on every click. Replies are kept per tab and fetched
  again only after a real change. Rejected: Streamlit's `st.cache_data` (its cache is shared by every visitor, so one
  doctor's patient data could appear in another session).
- **A patient's answer is sent exactly once.** The answer is put aside, the page redraws with the input switched off,
  sends it, and keeps the reply; a rerun sends nothing (tested). The backend's one-message-at-a-time lock is the
  safety net. If a reply is slow, the page says so and offers "Check for a reply" instead of sending again.
- **Patient screens speak the patient's language.** Buttons, help and error sentences exist in English, Urdu (right to
  left) and Roman Urdu; a test checks every sentence exists in all three. The assistant's own messages and the consent
  text come from the backend.
- **A clear help box for possible emergencies.** When an answer may describe an emergency (or the check could not
  run), a red box says "If this feels urgent, call emergency services now" with a large call button for the
  number in the `EMERGENCY_NUMBER` setting (default 1122). The assistant's own fixed safety message appears in the
  chat above it.
- **Voice: record, check, then send.** The recording becomes text in an editable box; only Send passes it on (marked
  as spoken). The same recording is never transcribed twice. The microphone needs HTTPS, so phones are tested on the
  deployed app.
- **One-time secrets are shown once and never kept.** A new patient link and a temporary password appear in a pop-up
  with a copy button and are not stored by the app (tested). Losing one means making a new one.
- **The doctor's edit form keeps meaning.** Lists are "one item per line". An emptied list box means "none reported"
  when the summary already had a list (so a patient's "no allergies" survives) and "not given" otherwise. Close
  medicine matches get a one-click "Confirm" button; every save and the approval send the revision number, and "changed
  in another window" offers a Reload button.
- **Calm design in one place.** Colours live only in `.streamlit/config.toml`: a light and a dark palette from the same
  indigo/lavender family (light is the default, better on phones in bright rooms). Text and button colours were
  chosen by contrast ratio (at least 4.5 : 1 for text). One small CSS helper adds larger buttons, a soft fade and
  right-to-left Urdu, with no colours of its own, and switches movement off for people who ask their device for
  less motion. Red, orange and green stay for alerts only, so they stand out.
- **Cards that line up and stand out.** Cards side by side are all as tall as the tallest one (Streamlit's
  `height="stretch"`); on a phone they stack and fit their content. A card's surface mixes 7% of the text colour into
  the page, so it is a little lighter than a dark page and a little darker than a light one, still from the one
  palette file. The front page's patient card explains "How it works" in three steps. Rejected: a fixed card height
  (scrollbars on phones and with larger Urdu text), a hard-coded card colour (a second place to change colours).
  In the staff card the Sign in button and its note sit at the bottom edge, with space above them.
- **Light or dark, one click in the top bar.** Three small buttons at the top right (Light, Dark, Same as this device)
  switch the theme at once; the ⋮ menu keeps only Print and Record screen. Streamlit cannot place widgets in its top
  bar from Python, so a short script of our own adds the buttons and presses Streamlit's own theme choice behind
  the scenes: the switch stays Streamlit's (instant, remembered by the browser, nobody is signed out). If a future
  Streamlit version changes its menu, the buttons simply do not appear and the choice is back in the ⋮ menu.
  Rejected: our own theme with copied colours (a second palette to keep in step), reloading the page with a new
  theme (signs staff out and loses a patient's place).
- **Buttons that never melt into the page.** Everyday buttons use the palette's soft violet (light lavender on the
  light theme, a lighter indigo on the dark one); main actions keep the strong primary colour. Streamlit has no
  setting for this, so the colour is read from config.toml and written as CSS `light-dark()`, which follows the
  active theme instantly.
- **One staff header.** Every staff page starts with its title, "Signed in as ..." under it, and on the right the
  page's main action (for admin: Add a staff member, which opens a pop-up) next to Sign out. Admin has one Refresh
  at the right end of the tab row. Staff accounts are shown in two columns, Doctors and Receptionists, with each
  person's status tags right after their name. The front page fits on a laptop screen without scrolling. Typing hints such as "Press Enter to submit form" sit under each text box.
- **No AI calls from screens.** Only a patient's Send, Finish and a recording reach a model. Doctor, reception and admin
  screens use zero tokens.
- **Frontend tests with a fake backend.** Streamlit's `AppTest` runs the real pages in pytest while a fake replaces
  the network call, so the whole client (headers, error reading, renewal) runs for real. Tested: sign-in and role
  pages, renewal, session end, password change, the doctor's summary (fetched once), confirm and "changed elsewhere",
  reception's one-time link, admin's one-time password, and the patient's link, consent, Urdu text, single send,
  help box, voice and endings. Rejected: manual checks only (nothing would prove the help box appears).

### Configuration and errors
- **Database errors become clear messages.** A double booking replies "That time is already booked for this
  doctor." (409), a non-doctor on an appointment "Please choose a doctor." (400), a duplicate staff email a
  409, and a database that is down or too busy a 503 "try again shortly". Rules are recognised by their fixed
  names. Postgres's own error text, which can contain ids and other values, never reaches users or logs.
- One settings module. Secrets come only from environment variables and are hidden when printed.
- In production the app refuses to start with placeholder secrets or a short JWT secret.
- One JSON error format, clear messages, no stack traces or secrets in replies. Server errors carry a short
  reference id that matches the private log.
- Asking for another doctor's patient returns "not found", so the API never confirms the patient exists.
- Docker for everything. Ports open only to the local machine, and production images contain no test tools.

### Deployment and CI
- **Free hosting for the demo.** Render runs both Docker services on its free plan, with Neon for PostgreSQL, Upstash for
  Redis and Pinecone for the guidelines, so the demo costs $0. The only cost that grows with use is AI calls. Free Render
  services sleep after 15 quiet minutes and take about a minute to wake. Rejected: a paid backend ($7/month) all the
  time. It can be switched on for presentation week and is billed by the second.
- **A calm "getting ready" screen instead of an error.** Before any page talks to the backend, the app checks the
  backend's health with a long wait and shows "Getting the clinic system ready. This can take up to a minute." It
  checks again whenever the tab has been quiet for 10 minutes. When the backend is awake, nothing is shown.
- **Migrations run when the backend starts.** The backend's start command first brings the database up to date, then
  creates the first admin if one is configured, then starts the API. If a migration fails, the API does not start, so a
  half-updated database is never used. Render's "pre-deploy command" would be the textbook place for this, but it is
  only offered on paid plans. The usual objection, several copies migrating at the same time, does not apply: a free
  service always runs exactly one copy.
- **Each part sits where it is fastest.** The app's pages run in Singapore, near patients and staff in Pakistan. The
  backend, its database and Redis run in US East, next to the AI services and Pinecone that every patient answer uses.
- **Direct database connection** to Neon over SSL, for the app and the migrations. Our small pool needs no pooler.
- **Redis never throws keys away** ("eviction" off), because a deleted logout entry or login lock would be a security hole.
- **Production guidelines loaded once from the developer's machine** into their own Pinecone namespace, so development
  experiments never touch production.
- **Real caller addresses behind Render's proxy.** A live test proved the gap: a call carrying a made-up
  `X-Forwarded-For: 203.0.113.9` appeared in Render's log as coming from 203.0.113.9, because Render keeps what the caller
  sent and adds the real address at the end, while uvicorn trusted the first entry. Anyone calling the API directly
  could have picked a new address for every login guess and slipped past the per-IP limit. A small middleware now reads
  the entry Render's proxy wrote (the last one; `TRUSTED_PROXY_COUNT=1` on Render, 0 locally where there is no proxy)
  and puts it on the request itself, so the per-IP limits and the access log see the same, real address.
- **Tests decide every deploy.** GitHub Actions runs all backend tests (with throwaway Postgres and Redis containers) and
  all frontend tests on every push. Render deploys a commit only "after CI checks pass". No keys or secrets are stored in
  GitHub, and the live AI tests stay switched off there.
- **Hosting described in a file** (`render.yaml`), so the setup can be reviewed and rebuilt. Secret values are typed
  only into Render's dashboard. The token-signing secret is generated by Render itself, so no person ever sees it. The
  encryption key is made by hand and kept in a password manager, because losing it would mean losing the encrypted data.
- **Demo data entered through the app itself**, using synthetic patients only, so every record goes through the real,
  audited screens.

## Run locally
```bash
git clone https://github.com/mahnooriqbal212/clinic-voice-intake
cd clinic-voice-intake
cp .env.example .env        # then fill in your own keys
docker compose up --build
```
- App: http://localhost:8501
- API docs: http://localhost:8000/docs

Create the first admin account (after setting `ADMIN_EMAIL` and a real `ADMIN_PASSWORD` of 12+ characters in `.env`):
```bash
docker compose exec backend alembic upgrade head
docker compose exec backend python -m app.seed_admin
```
Running it again is safe: an existing admin is left unchanged.

Load the clinic guidelines into Pinecone (after setting `PINECONE_API_KEY` in `.env`):
```bash
docker compose exec backend python -m app.ingest_guidelines                      # create the index, sync the guides
docker compose exec backend python -m app.search_guidelines "fever questions"    # try a search, see the scores
```
Running the ingest again is safe: only new or edited sections are sent, removed sections are deleted.

Using the app (http://localhost:8501):
1. Sign in as admin and add a doctor and a receptionist (each gets a one-time temporary password).
2. Sign in as the receptionist (choose your own password first), add a patient, book a visit, and make the patient
   link from the visit's **Actions** menu.
3. Open the link in a private window: choose a language, accept, and answer by typing or speaking.
4. Sign in as the doctor: open the visit, read, edit and approve the summary.

## Database migrations
Table changes are versioned with Alembic (`backend/alembic/`). Each migration has an `upgrade` and a `downgrade`.
```bash
docker compose exec backend alembic upgrade head      # bring the database up to date
docker compose exec backend alembic current           # which version the database is on
docker compose exec backend alembic check             # do the models and the database match?
docker compose exec backend alembic revision --autogenerate -m "describe the change"   # after editing a model
```
In production, `alembic upgrade head` runs in the backend's start command, before the API starts. If a migration
fails, the API does not start, so a half-updated database is never served.

## Tests
```bash
docker compose exec backend pytest
docker compose exec frontend pytest
```
The frontend tests run the real Streamlit pages with `AppTest` against a fake backend (no network, no keys).
GitHub Actions (`.github/workflows/ci.yml`) runs both test suites on every push, with throwaway Postgres and Redis.

Backend tests run against a real Postgres test database and a separate Redis database, never the development data.
They include a whole-app access matrix: every endpoint × every role, plus "no medical fields" checks for reception
and admin. Doctor review tests prove that one doctor never reaches another doctor's summary or conversation, that the
AI's original stays untouched after edits, and that an approved summary is locked.

Pinecone is replaced by a small in-memory fake in normal test runs. Two live tests against the real service run only
when asked (they use their own namespace and delete it afterwards):
```bash
docker compose exec -e RUN_LIVE_PINECONE=1 backend pytest -v tests/test_pinecone_live.py
```
AI models are replaced by a scripted fake chat model in normal test runs, so tests need no API keys and cost
nothing. Those tests also prove the safe fallbacks: a broken or slow model never makes an answer count as safe.
A guardrail suite runs the whole agent graph and checks each safety promise: the emergency check comes first and
fails closed, advice never reaches the patient, patient words stay data, and they never reach the search.

A few live checks against the real Groq and OpenAI models (synthetic answers, under one US cent) run only when asked:
```bash
docker compose exec -e RUN_LIVE_LLM=1 backend pytest -v tests/test_llm_live.py
```
Speech-to-text is replaced by a fake in normal test runs, and test recordings are built in memory. Three live checks
use two synthetic computer-voice clips in `backend/tests/audio/` (English, and Urdu with the Roman Urdu rewrite):
```bash
docker compose exec -e RUN_LIVE_VOICE=1 backend pytest -v tests/test_voice_live.py
```

## Deployment
Render (backend and frontend, Docker) · Neon (PostgreSQL) · Upstash (Redis) · Pinecone ·
GitHub Actions runs tests and redeploys on every push.

## License
PolyForm Noncommercial License 1.0.0. See [LICENSE](LICENSE).