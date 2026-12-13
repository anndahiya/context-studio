# Context Studio

Built by Aanchal Dahiya.

A small local demo of a **business layer** for AI agents: the place where the people who own a company's data say what it means, who is responsible for it, and which version is official. Drafts from tools (including [NVIDIA Auto Ontology](https://github.com/NVIDIA/auto-ontology), through the [Apache Ossie](https://github.com/apache/ossie) format) arrive as suggestions; stewards review only their own area; an owner publishes a release; agents read only approved releases.

It ships with a made-up health insurer (members, plans, providers, medical and pharmacy claims, prior authorisation, premiums), generated on your computer. No real people or companies.

This is a demo to learn from and copy ideas from. It is not a product, it runs on one computer, and it is not meant for real data.

## Requirements

Python 3.11 or newer. Standard library only, nothing to install. Docker is needed only for the Auto Ontology part.

## Run it

```bash
python3 run.py setup            # makes the sample company and the knowledge store (inventory only)
python3 run.py serve            # http://127.0.0.1:8805  (--port N to change)
python3 run.py reset            # back to inventory only
python3 run.py test             # all tests
python3 run.py connect-model    # save a model key, hidden, and test it
python3 run.py mcp              # MCP server on stdio (reads the latest release)
```

The flow: scan the sources, draft, review (one at a time, in the workbook, or through Excel), publish a release, then ask the agent. Every step is an API route; see `docs/API.md`.

## Use it with NVIDIA Auto Ontology

1. Install Auto Ontology with NVIDIA's [Quickstart](https://github.com/NVIDIA/auto-ontology#quickstart) and start it with `docker compose up -d`.
2. Here, run `python3 run.py setup`, then load the sample company's claims warehouse into Auto Ontology's PostgreSQL:

   ```bash
   python3 auto-ontology/load_claims.py
   ```

   It creates a database `claims` and a read-only login `claims_reader` (you choose its password).
3. In Auto Ontology, add a PostgreSQL connection: host `postgres`, port `5432`, database `claims`, user `claims_reader`. If the Connections page is missing, empty the `CONNECTION_STRINGS` line in Auto Ontology's `.env` and restart it. The Create button is enabled after Test Connection succeeds.
4. Turn on Semantic Compilation, wait for it to finish, then export the model as Apache Ossie (Settings → Import / Export).
5. In Context Studio, Add data → From another tool (Ossie file). You see what would change before anything is saved, and everything arrives as suggestions.

An exported Ossie file can contain sample values from the database. Treat it like data.

## Connecting a model

Asking the agent and the before/after run need a model. `python3 run.py connect-model` asks for the provider, reads the key without showing it, makes one tiny test call and writes `.env.local` (owner-only). The key is never printed, logged or returned by the API. Without a model those routes return `model_required` and everything else works.

Settings: `CS_LLM_PROVIDER` (`anthropic` or `openai`), `CS_LLM_API_KEY`, `CS_LLM_MODEL`, and `CS_LLM_ENDPOINT` for any OpenAI-compatible service (including one your company hosts). Others: `CS_DB`, `CS_SOURCES`, `CS_PORT`, `CS_DATA_DIR`.

## How the before/after answers are scored

Each benchmark question has checked SQL that follows the governed definition. An answer is correct when its result matches: same number of rows, and for every column of the checked result some column of the agent's result agrees on every row (numbers within 0.5%, or within half a unit of the reported precision; text case-insensitive). When the checked SQL has an ORDER BY, the order must match. No unit conversion is applied. Questions that should be clarified or declined are correct only when the agent does that.

## What is where

- `studio/generate.py` makes the sample company; `studio/scanners/` read each kind of source; `studio/drafting/` and `studio/draft.py` write the first draft, with a source and a confidence for every field.
- `studio/review.py`, `sheet.py`, `workbook.py` are the steward's tools; `overlaps.py` the "Same or different?" cases; `publish.py`, `monitor.py`, `coverage.py` the release, change impact and scorecards; `ossie.py` Apache Ossie export and import.
- `studio/agent.py`, `evaluate.py` run the agent with and without the knowledge; `mcp_server.py` serves a release to other agents.
- Source content is treated as untrusted: queries run only through the read-only runner (single SELECT, 5 s limit, 200 rows).

## Licence

Copyright 2026 Aanchal Dahiya. Apache License 2.0, see `LICENSE`. Apache Ossie example files in `tests/fixtures/ossie/` keep their own Apache 2.0 notice. NVIDIA Auto Ontology is a separate project with its own licence.
