# Case study: a bug the screenshots revealed

**English** | [Español](caso-de-estudio.md)

## Context

I wanted screenshots of the interface for the README. Real courses could not be shown, so a demo was built with a
simulated Canvas and invented data, and taking the screenshots was automated.

## What showed up

In the screenshot of a file that had failed, the diagnosis read *"Bloqueo anti-bots"* (anti-bot block). The real
problem was different: the server had returned a login page instead of the PDF.

## Cause

Reviewing the `diagnostico()` function in [`frontend/app.js`](../frontend/app.js) revealed two defects:

1. The `if / else if` chain **assigned** the text (`d = ...`) instead of accumulating it. That erased the notice
   *"this file used to download fine"* exactly on 404 errors, the case that notice exists for.
2. The function decided by **loose words in the message**. The text of the invalid-content error included the word
   "bloqueo" (block) and triggered the wrong diagnosis.

## Fix

The cause is now decided first by the **error type** (`invalido`, `bloqueo`, `404`, `timeout`...), which is
structured data, and the texts are accumulated instead of overwritten.

## How it is kept from coming back

[`tests/test_frontend.py`](../tests/test_frontend.py) runs that function with Node, without a browser, and checks the
cases that failed. It runs on every `push` together with the rest of the tests.

## What I learned

- A screenshot reviewed carefully also works as a test.
- UI logic that does not depend on the DOM can be tested with Node without setting up a browser.
- Classifying by an explicit type is more robust than searching for words in a text written for people.

Links: [fix commit](https://github.com/Isvara1999/lms-course-downloader/commit/aea2bb6).

*Note: the application's interface and messages are in Spanish.*
