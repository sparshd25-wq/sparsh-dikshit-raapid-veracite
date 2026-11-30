# Cost, latency and scale

**Measured** figures come from recorded runs (`reports/eval_v2.md`, `reports/history/`) and from every response's `meta`
(tokens per call, latency per stage). **Estimates** are labelled.

## Per question (structure, from the code)
* Refusals before the model (unknown patient, no patient named, two patients, weak retrieval): 0 model calls, a few ms.
* Answered with a tool call: 2 model invocations (one that requests the lookup, one that reads the result and writes
  JSON). Add 1 for a repair or a tool-enforcement round.
* Retrieval and the three checks take milliseconds; model calls dominate latency.

## Measured on the first live run (earlier code version, `gemini-3.5-flash`, free tier)
* 10 core cases: 17 model calls, 44,243 input and 15,294 output tokens (about 4,400 in and 1,500 out per case, including
  thinking tokens).
* Latency: about 108 s per question, mostly free-tier queueing. The current version pins the model and sets the thinking
  level to LOW; `make eval` reports the new median in `reports/eval_v2.md`.

## Cost (estimate)
Free tier: $0, with rate limits that rule out volume. At the placeholder paid rates in `.env.example` ($0.30 input, $2.50
output per 1M tokens; replace with the provider's current page and date): 4,400 x 0.30/1M + 1,500 x 2.50/1M is about
**$0.005 per answered question**, so 10,000 questions a day is about $50 a day. Output (including thinking) is about 70% of
that cost, which is why the thinking level matters.

## Thousands of documents a day
* **Ingestion** is CPU-only and parallel; embeddings are computed once per chunk at ingestion.
* **Index:** a managed store with full-text and vector search (for example Postgres with pgvector, or OpenSearch),
  partitioned by tenant and patient so scoping becomes a filter.
* **Throughput:** a queue with workers, per-tenant rate limits and the existing backoff. With measured latency L seconds
  per question and Q questions a day, concurrency needed is about Q x L / 86,400 (10,000 x 20 s gives about 3 workers).
* **Retrospective review** should use batch inference, which providers price at a discount to interactive calls.

## Highest-leverage optimisations
1. Answer more questions deterministically before the model (the gate and scope refusals already cost nothing).
2. Run the code lookup before the model call when the question names a code, removing the second invocation.
3. Cache the fixed system prompt prefix (about 1,000 tokens on every call).
4. Route high-coverage, single-document questions to a smaller model; keep the larger one for multi-document reasoning.
