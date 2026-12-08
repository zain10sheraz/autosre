# ADR 0002: A hashing embedder (not an LLM embedding model) for incident memory

**Status:** accepted · 2026-12-09

## Context
Incident memory stores past incidents in Postgres + pgvector and shows similar ones to the Investigator. It needs an embedding function. Options: a hosted embedding API through the gateway, a local sentence-transformer model, or a deterministic hashing embedder.

Constraints: 8 GB laptop (no local models, no torch at agent runtime), free-tier LLM limits (an extra network call per incident competes with the investigation), tests must not use the network, and benchmark runs must be repeatable.

## Decision
`HashingEmbedder`: lowercase, drop commit hashes and stopwords, take unigrams and bigrams, hash each term (blake2b) into 256 buckets with a sign bit and a `1 + log(count)` weight, L2-normalise. No model, no network, same vector every run. pgvector stores it and orders by cosine distance.

Only incidents whose fix was **tested and approved** are stored, and a match is shown as "a hint, not proof".

## Measured behaviour (3 real incidents, few samples)
Cosine between a new incident's text and stored incidents: same kind 0.47–0.62, different kind 0.00–0.43. The alert text alone separates kinds poorly (two incidents both alert on `DownstreamFailing` / `HighErrorRate`), so the query also includes the triage hypothesis and the ML hint. `min_similarity` is 0.4: it keeps same-kind matches and drops most unrelated ones, but is chosen from very few samples.

## Consequences
- Deterministic, free, offline, testable; benchmark ablations (hybrid vs hybrid + memory) are repeatable.
- It matches shared words, not meaning: a paraphrase with different vocabulary can be missed, and a different incident that reuses the same words can match. That is why memory is a verify-it hint, never an answer, and why the Investigator still has to check the cause against live evidence.
- The `Embedder` protocol means a real embedding model can replace it later; only the table dimension changes. Day 11 should report memory's effect with honest noise caveats.
