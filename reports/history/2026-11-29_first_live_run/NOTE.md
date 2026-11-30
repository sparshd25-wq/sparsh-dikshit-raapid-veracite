# First live run (superseded)

* Model `gemini-3.5-flash`, prompt v2 as it was on 29 Nov 2026, free tier, 8-document corpus (before SYN-005 and the
  strict schema, support check and rendered answers were added). Recorded responses replay only on that code version.
* Result: 8 of 10 core cases passed; 20 of 20 model quotes verified in the source; 3 of 3 correct abstentions.
* **E06 was a label bug.** The model reported EF 30% in February and 45% in May with both citations, which is correct:
  a dated improvement is change over time, not a contradiction. The case expected `conflicting_evidence`. Prompt rule 8,
  the conflict schema and the case expectation were corrected (`prompts/CHANGELOG.md`).
* **E08 was an infrastructure failure.** Its recorded response was missing at replay time (`CassetteMiss`), so it never
  reached the model. CI now fails if any recording is missing.
* Measured live latency on the free tier was about 108 s per question, mostly queueing; the thinking level is now set to
  LOW and the model id is pinned.

Kept for transparency. The current results are in `reports/eval_v2.md`, recorded on the current code.
