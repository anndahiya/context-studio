# Context Studio API

Everything is JSON over HTTP on `http://127.0.0.1:8805` (the server only listens on this computer; set `CS_PORT` or `serve --port` to change the port, never 8765).
Every example below is a real response from the sample company (Meridian Health Plan), with long lists cut to two items and long text shortened with an ellipsis. Field names are exact.

## Conventions

- **Errors** are always `{"error": "<plain sentence you can show>", "code": "<machine code>"}` with a matching HTTP status. Codes you should handle: `not_found` (404), `bad_json` (400), `too_large` (413), `forbidden_host` (403), `model_required` (409: no model connected), `no_release` (409: publish first), `model_auth_failed` / `model_unreachable` / `model_error` (502: the model service said no, could not be reached, or failed), `conflict_open` (409: approve blocked by an open disagreement), `definition_required` (409), `reason_required` (400), `preview_expired` (404), `server_error` (500).
- **Who did it**: write calls accept `"actor": "<name>"` in the body (default: the saved steward name, else `"steward"`). It goes in the decision history.
- **Business wording**: every string meant to be shown (titles, sentences, reasons, state text) is plain language with no file paths or internal ids. Raw locators are in separate `technical` fields, which only the Technical workspace should show.
- **Confidence** is the word `"Strong"`, `"Fair"` or `"Weak"` (the `confidence` field), with the plain-language reasons in `confidence_reasons` on a full record. Never show a number.
- **Field markers** (`state`): `auto` = filled in automatically, `suggested` = suggested, please check, `needs_you`, `human` = confirmed by a person. `state_text` is the sentence to show.
- **Statuses** of a term/measure/rule/code meaning: `draft`, `approved`, `rejected`, `stale` (source changed; needs a look).
- **Types**: `term`, `metric` (shown as "Measure"), `rule` (shown as "Business rule"), `code_value` (shown as "Code meaning"). The `type_label` field has the display word.
- **Stages** (`/api/state`): `inventory` -> `scanned` -> `drafted` -> `reviewed` -> `published`.
- Static files for the web app are served from `web/` at `/` (path traversal is refused).
- Request bodies are capped at 2 MB (12 MB for file uploads).

## Reading and navigating

### GET `/api/state`

Stage, counts, the five headline numbers, model status and the latest release.

Response:

```json
{
  "stage": "published",
  "stages": [
    "inventory",
    "scanned"
  ],
  "counts": {
    "systems": 208,
    "connectable": 8,
    "sources": 9,
    "assets": 287,
    "drafts": 104,
    "approved": 44,
    "rejected": 0,
    "stale": 0,
    "concepts": 148,
    "relations": 524,
    "open_issues": 103,
    "releases": 1
  },
  "headline": {
    "systems_scanned": 8,
    "systems_total": 208,
    "estate_pct": 3.8,
    "technical_pct": 28.2,
    "knowledge_pct": 74.6,
    "approved_concepts": 44,
    "concepts": 148,
    "questions_ready": 14,
    "questions_total": 14,
    "questions_pct": 100.0,
    "ai_pct": 88.8,
    "agents_ready": 5,
    "agents": 12
  },
  "model": {
    "configured": true,
    "model": "claude-haiku-5-5"
  },
  "latest_release": {
    "id": "R001",
    "at": "2026-11-13T18:49:48Z",
    "counts": {
      "agents": 12,
      "by_type": {
        "metric": 7,
        "rule": 12,
        "term": 24
      },
      "concepts": 43,
      "joins": 7,
      "relations": 57
    }
  }
}
```

### GET `/api/systems`

The inventory with scan state. Filters `domain`, `kind` (`database|api|application|bi|document_repository|ai_system`), `q` (name or owner).

Query: `domain`, `kind`, `q`

Response:

```json
{
  "systems": [
    {
      "id": "SYS-0028",
      "name": "Appeals and Grievance Tracker",
      "domain": "Claims",
      "kind": "application",
      "kind_label": "application",
      "business_owner": "Selden Quilley",
      "technical_owner": "Sirin Garmere",
      "criticality": "Tier 2",
      "has_personal_health_data": true,
      "hosting": "Private cloud",
      "status": "Active",
      "can_connect": false,
      "scanned": false,
      "scanned_at": null,
      "items_found": 0,
      "sources": []
    },
    {
      "id": "SYS-0029",
      "name": "Claim Adjustment Workbench",
      "domain": "Claims",
      "kind": "application",
      "kind_label": "application",
      "business_owner": "Niren Quilley",
      "technical_owner": "Sirin Garmere",
      "criticality": "Tier 2",
      "has_personal_health_data": true,
      "hosting": "On-premises",
      "status": "Retiring",
      "can_connect": false,
      "scanned": false,
      "scanned_at": null,
      "items_found": 0,
      "sources": []
    }
  ],
  "count": 26,
  "scanned": 1,
  "connectable": 1
}
```

### GET `/api/sources`

The sources that can be connected, with the last scan in one sentence.

Response:

```json
{
  "sources": [
    {
      "id": "ai-registry",
      "name": "AI Governance Registry",
      "kind": "ai_registry",
      "system": "AI Governance Registry",
      "system_id": "SYS-0182",
      "domain": "Corporate",
      "status": "scanned",
      "scanned_at": "2026-11-13T18:55:08Z",
      "summary": "Found 12 AI systems and agents.",
      "items": 36,
      "new": 0,
      "changed": 0,
      "gone": 0,
      "location": "ai_registry"
    },
    {
      "id": "warehouse-claims-warehouse",
      "name": "Claims Analytics Warehouse",
      "kind": "sql_database",
      "system": "Claims Analytics Warehouse",
      "system_id": "SYS-0033",
      "domain": "Claims",
      "status": "scanned",
      "scanned_at": "2026-11-13T18:55:09Z",
      "summary": "Found 9 tables with 61 fields and about 664,897 records of data.",
      "items": 70,
      "new": 0,
      "changed": 0,
      "gone": 0,
      "location": "warehouse/claims_warehouse.sqlite"
    }
  ]
}
```

### GET `/api/concepts`

List terms, measures, rules and code meanings (categories are not listed). `limit` defaults to 500.

Query: `type`, `status`, `domain`, `q` (name, also-called or meaning), `limit`

Response:

```json
{
  "concepts": [
    {
      "id": "metric:active-members",
      "type": "metric",
      "type_label": "Measure",
      "label": "Active members",
      "definition": "Finance reporting: active members at each month end. Active means covered on the date, decided from effective and termination dates. The status flag on the span record is…",
      "domain": "Membership & Enrollment",
      "owner": "Corin Veltmann",
      "steward": "Priya Shah",
      "status": "approved",
      "origin": "auto",
      "confidence": "Strong",
      "version": 2,
      "review_by": "2027-05-12",
      "needs": null,
      "model_drafted": false,
      "also_called": [
        "Finance active members",
        "covered member"
      ],
      "category": "Membership and Enrollment"
    },
    {
      "id": "metric:average-days-to-pay",
      "type": "metric",
      "type_label": "Measure",
      "label": "Average days to pay",
      "definition": "How long we take to pay claims.",
      "domain": "Claims",
      "owner": "Dashiell Okonta-Brandt",
      "steward": null,
      "status": "draft",
      "origin": "auto",
      "confidence": "Fair",
      "version": 1,
      "review_by": null,
      "needs": null,
      "model_drafted": false,
      "also_called": [],
      "category": null
    }
  ],
  "count": 18
}
```

### GET `/api/concepts/{id}`

Full record: fields with their markers, also-called, relationships as sentences, where it lives, evidence, issues, history and what is still missing. Ids contain a colon, e.g. `term:member`; URL-encode if your client needs.

Response:

```json
{
  "id": "term:member",
  "type": "term",
  "type_label": "Term",
  "label": "Member",
  "definition": "A person who holds or has held coverage under one of the plan's products and about whom the plan keeps records. A member may be the subscriber or a dependent of the subsc…",
  "domain": "Membership & Enrollment",
  "owner": "Iravi Falward",
  "steward": "Priya Shah",
  "status": "approved",
  "origin": "auto",
  "confidence": "Strong",
  "version": 1,
  "review_by": "2027-05-12",
  "needs": [],
  "model_drafted": false,
  "fields": [
    {
      "field": "definition",
      "label": "Meaning",
      "value": "A person who holds or has held coverage under one of the plan's products and about whom the plan keeps records. A member may be the subscriber or a dependent of the subsc…",
      "state": "auto",
      "state_text": "Filled in automatically",
      "source": "from: the Meridian Health Plan: Business Glossary Handbook, section \"Membership and Enrollment\""
    },
    {
      "field": "owner",
      "label": "Owner",
      "value": "Iravi Falward",
      "state": "suggested",
      "state_text": "Suggested, please check",
      "source": "from: the owner recorded for the system that holds it"
    }
  ],
  "also_called": [
    {
      "label": "covered life",
      "kind": "synonym"
    },
    {
      "label": "enrollee",
      "kind": "synonym"
    }
  ],
  "category": {
    "id": "category:membership-and-enrollment",
    "label": "Membership and Enrollment"
  },
  "measure": null,
  "confidence_reasons": [
    "The business glossary defines it directly.",
    "Its name matches a table or field we found."
  ],
  "relationships": [
    {
      "id": "r_c9b849ae6513",
      "sentence": "Coverage span belongs to Member",
      "predicate": "part_of",
      "status": "approved",
      "direction": "in",
      "other": {
        "kind": "concept",
        "id": "term:coverage-span",
        "label": "Coverage span"
      },
      "confidence": "Strong"
    },
    {
      "id": "r_824f5cbdedaa",
      "sentence": "Claim belongs to Member",
      "predicate": "part_of",
      "status": "approved",
      "direction": "in",
      "other": {
        "kind": "concept",
        "id": "term:claim",
        "label": "Claim"
      },
      "confidence": "Strong"
    }
  ],
  "where_it_lives": [
    {
      "relation_id": "r_bc5b56fcf9f0",
      "asset_id": "docs:business-glossary-handbook.md#1",
      "text": "the Meridian Health Plan: Business Glossary Handbook, section \"Membership and Enrollment\"",
      "kind_label": "document section",
      "role": "defined in",
      "status": "approved",
      "confidence": "Strong"
    },
    {
      "relation_id": "r_d944bb83729d",
      "asset_id": "enrollment-app-enrollment:member",
      "text": "Enrollment Management System: Member",
      "kind_label": "table",
      "role": "stored as",
      "status": "approved",
      "confidence": "Strong"
    }
  ],
  "evidence": [
    {
      "sentence": "Found in the Meridian Health Plan: Business Glossary Handbook, section \"Membership and Enrollment\": \"A person who holds or has held coverage under one of the plan's produ…",
      "quote": "A person who holds or has held coverage under one of the plan's products and about whom the plan keeps records. A member may be the subscriber or a dependent of the subsc…",
      "technical": {
        "evidence_id": "e_e6116f689f2d",
        "source_id": "docs",
        "asset_id": "docs:business-glossary-handbook.md#1",
        "locator": "Meridian Health Plan: Business Glossary Handbook > Membership and Enrollment",
        "extractor": "definition:glossary",
        "snippet": "A person who holds or has held coverage under one of the plan's products and about whom the plan keeps records. A member may be the subscriber or a dependent of the subsc…"
      }
    }
  ],
  "issues": [],
  "history": [
    {
      "at": "2026-11-13T18:49:20Z",
      "actor": "Priya Shah",
      "action": "approve",
      "reason": "Approved in a batch (strong matches with an owner and no disagreement)"
    }
  ],
  "completeness": {
    "satisfied": 6,
    "total": 6,
    "pct": 100,
    "items": [
      {
        "field": "definition",
        "label": "a meaning",
        "ok": true
      },
      {
        "field": "owner",
        "label": "an owner",
        "ok": true
      }
    ],
    "missing": []
  },
  "sensitivity": "restricted",
  "technical": {
    "confidence_score": 0.83,
    "formula_sql": null,
    "spec": {
      "category_label": "Membership and Enrollment",
      "confidence_reasons": [
        "The business glossary defines it directly.",
        "Its name matches a table or field we found."
      ],
      "definition_doc": "Meridian Health Plan: Business Glossary Handbook",
      "definition_source": "glossary",
      "field_sources": {
        "definition": "the Meridian Health Plan: Business Glossary Handbook, section \"Membership and Enrollment\"",
        "domain": "the handbook section \"Membership and Enrollment\"",
        "owner": "the owner recorded for the system that holds it"
      },
      "provenance": {
        "broader_id": "auto",
        "definition": "auto",
        "domain": "auto",
        "owner": "suggested",
        "sensitivity": "auto",
        "steward": "human"
      }
    },
    "broader_id": "category:membership-and-enrollment"
  }
}
```

### GET `/api/issues`

Things that need a person: `conflict` (versions disagree), `missing_definition`, `missing_owner`, `join_candidate`, `stale`, `question_gap`, `unmapped_asset`. `status` defaults to `open`; use `all` for everything.

Query: `kind`, `status`

Response:

```json
{
  "issues": [
    {
      "id": "i_7e0e11c61c25",
      "kind": "join_candidate",
      "title": "Are \"Member\" and \"Member\" the same people or things? 98.6% of the values match.",
      "status": "open",
      "target_kind": "relation",
      "target_id": "r_d8d46331e6bf",
      "target_label": "r_d8d46331e6bf",
      "detail": {
        "from_asset": "enrollment-app-enrollment:member.member_number",
        "left": "Member",
        "match_rate": 0.9858,
        "measured": {
          "checked": 20101,
          "from": "member.member_number",
          "match_rate": 0.9858,
          "matched": 19816,
          "measured": true,
          "names_equal": false,
          "removed_prefix": "M",
          "reverse_rate": 0.9908,
          "to": "mbr.mbr_id",
          "transform": "numbers only (letters and leading zeros ignored)"
        },
        "predicate": "same_as_candidate",
        "relation_id": "r_d8d46331e6bf",
        "right": "Member",
        "sentence": "We compared the real values from both systems: 98.6% match once numbers only (letters and leading zeros ignored).",
        "to_asset": "warehouse-claims-warehouse:mbr.mbr_id"
      },
      "resolution": null,
      "resolved_by": null,
      "resolved_at": null
    },
    {
      "id": "i_2597f620d1fb",
      "kind": "join_candidate",
      "title": "Are \"Plan\" and \"Plan\" the same people or things? 90.9% of the values match.",
      "status": "open",
      "target_kind": "relation",
      "target_id": "r_e1514d1769fb",
      "target_label": "r_e1514d1769fb",
      "detail": {
        "from_asset": "enrollment-app-enrollment:plan.plan_code",
        "left": "Plan",
        "match_rate": 0.9091,
        "measured": {
          "checked": 11,
          "from": "plan.plan_code",
          "match_rate": 0.9091,
          "matched": 10,
          "measured": true,
          "names_equal": false,
          "removed_prefix": "PLN",
          "reverse_rate": 1.0,
          "to": "pln.pln_id",
          "transform": "numbers only (letters and leading zeros ignored)"
        },
        "predicate": "same_as_candidate",
        "relation_id": "r_e1514d1769fb",
        "right": "Plan",
        "sentence": "We compared the real values from both systems: 90.9% match once numbers only (letters and leading zeros ignored).",
        "to_asset": "warehouse-claims-warehouse:pln.pln_id"
      },
      "resolution": null,
      "resolved_by": null,
      "resolved_at": null
    }
  ],
  "count": 103,
  "open_by_kind": {
    "join_candidate": 6,
    "missing_definition": 70,
    "missing_owner": 27
  }
}
```

### GET `/api/taxonomy`

Areas and the categories inside them, with counts of items and how many are approved.

Response:

```json
{
  "domains": [
    {
      "domain": "Care Management",
      "count": 5,
      "uncategorised": 0,
      "categories": [
        {
          "id": "category:care-management",
          "label": "Care Management",
          "count": 4,
          "approved": 3
        },
        {
          "id": "category:prior-authorization-policy",
          "label": "Prior Authorization Policy",
          "count": 3,
          "approved": 3
        }
      ]
    },
    {
      "domain": "Claims",
      "count": 72,
      "uncategorised": 56,
      "categories": [
        {
          "id": "category:claims",
          "label": "Claims",
          "count": 12,
          "approved": 9
        },
        {
          "id": "category:claims-payment-policy",
          "label": "Claims Payment Policy",
          "count": 3,
          "approved": 3
        }
      ]
    }
  ]
}
```

### GET `/api/assets`

Technical workspace: physical items found by scans (tables, fields, operations, views, tiles, documents, agents). `limit` defaults to 500.

Query: `source_id`, `kind`, `parent_id`, `q`

Response:

```json
{
  "assets": [
    {
      "id": "warehouse-claims-warehouse:clm_hdr",
      "source_id": "warehouse-claims-warehouse",
      "source_name": "Claims Analytics Warehouse",
      "parent_id": null,
      "kind": "table",
      "name": "clm_hdr",
      "qualified_name": "claims_warehouse.clm_hdr",
      "datatype": "table",
      "description": null,
      "profile": {
        "columns": [
          "clm_id",
          "mbr_id"
        ],
        "foreign_keys": [
          {
            "column": "prv_id",
            "ref_column": "prv_id",
            "ref_table": "prv"
          },
          {
            "column": "mbr_id",
            "ref_column": "mbr_id",
            "ref_table": "mbr"
          }
        ],
        "primary_key": [
          "clm_id"
        ],
        "row_count": 59578
      }
    },
    {
      "id": "warehouse-claims-warehouse:clm_ln",
      "source_id": "warehouse-claims-warehouse",
      "source_name": "Claims Analytics Warehouse",
      "parent_id": null,
      "kind": "table",
      "name": "clm_ln",
      "qualified_name": "claims_warehouse.clm_ln",
      "datatype": "table",
      "description": null,
      "profile": {
        "columns": [
          "clm_id",
          "ln_nbr"
        ],
        "foreign_keys": [],
        "primary_key": [
          "clm_id",
          "ln_nbr"
        ],
        "row_count": 190187
      }
    }
  ],
  "count": 12
}
```

### GET `/api/assets/{id}`

One physical item with its profile, what it is connected to, children and joins.

Response:

```json
{
  "id": "warehouse-claims-warehouse:clm_hdr",
  "source_id": "warehouse-claims-warehouse",
  "source_name": "Claims Analytics Warehouse",
  "kind": "table",
  "name": "clm_hdr",
  "qualified_name": "claims_warehouse.clm_hdr",
  "datatype": "table",
  "description": null,
  "plain": "Claims Analytics Warehouse: Clm hdr",
  "profile": {
    "columns": [
      "clm_id",
      "mbr_id"
    ],
    "foreign_keys": [
      {
        "column": "prv_id",
        "ref_column": "prv_id",
        "ref_table": "prv"
      },
      {
        "column": "mbr_id",
        "ref_column": "mbr_id",
        "ref_table": "mbr"
      }
    ],
    "primary_key": [
      "clm_id"
    ],
    "row_count": 59578
  },
  "connected_to": [
    {
      "concept_id": "metric:pmpm-medical",
      "label": "PMPM medical",
      "type_label": "Measure",
      "status": "approved"
    },
    {
      "concept_id": "metric:medical-loss-ratio",
      "label": "Medical loss ratio",
      "type_label": "Measure",
      "status": "approved"
    }
  ],
  "children": [
    {
      "id": "warehouse-claims-warehouse:clm_hdr.adj_seq",
      "name": "adj_seq",
      "kind": "column",
      "datatype": "INTEGER"
    },
    {
      "id": "warehouse-claims-warehouse:clm_hdr.clm_id",
      "name": "clm_id",
      "kind": "column",
      "datatype": "INTEGER"
    }
  ],
  "links": []
}
```

### GET `/api/graph`

Nodes and typed edges across terms, measures, systems, tables and agents (at most 150 nodes; `truncated` says if more exist). With `focus=<node id>` returns that node and everything within `depth` (1-4) steps. Fields are collapsed to their table.

Query: `focus`, `depth`

Response:

```json
{
  "nodes": [
    {
      "id": "docs:business-glossary-handbook.md#1",
      "kind": "asset",
      "label": "Membership and Enrollment",
      "asset_kind": "section",
      "degree": 9
    },
    {
      "id": "term:pharmacy-claim",
      "kind": "concept",
      "label": "Pharmacy claim",
      "type": "term",
      "status": "approved",
      "degree": 4
    }
  ],
  "edges": [
    {
      "from": "enrollment-app-enrollment:member",
      "to": "warehouse-claims-warehouse:mbr",
      "predicate": "same_as_candidate",
      "label": "same as candidate",
      "status": "draft"
    },
    {
      "from": "term:member",
      "to": "docs:business-glossary-handbook.md#1",
      "predicate": "maps_to",
      "label": "maps to",
      "status": "approved"
    }
  ],
  "truncated": false,
  "focus": "term:member"
}
```

### GET `/api/coverage`

All five scorecards and the shape definitions they use. `knowledge.missing` lists what each item still lacks; `questions.questions[].requires[].state` is `missing|draft|approved|published`.

Response:

```json
{
  "estate": {
    "systems": 208,
    "connectable": 8,
    "scanned": 8,
    "pct_connectable": 3.8,
    "pct_scanned": 3.8,
    "by_domain": [
      {
        "domain": "Care Management",
        "systems": 26,
        "connectable": 1,
        "scanned": 1
      },
      {
        "domain": "Claims",
        "systems": 26,
        "connectable": 1,
        "scanned": 1
      }
    ]
  },
  "technical": {
    "fields": 124,
    "mapped": 35,
    "suggested": 53,
    "unmapped": 36,
    "pct": 28.2,
    "by_domain": [
      {
        "domain": "Care Management",
        "fields": 21,
        "mapped": 2,
        "pct": 9.5
      },
      {
        "domain": "Claims",
        "fields": 61,
        "mapped": 18,
        "pct": 29.5
      }
    ]
  },
  "knowledge": {
    "concepts": 148,
    "approved": 44,
    "required": 798,
    "satisfied": 595,
    "pct": 74.6,
    "by_type": [
      {
        "name": "code_value",
        "concepts": 38,
        "approved": 0,
        "required": 114,
        "satisfied": 83,
        "pct": 72.8,
        "label": "Code meaning"
      },
      {
        "name": "metric",
        "concepts": 18,
        "approved": 7,
        "required": 144,
        "satisfied": 136,
        "pct": 94.4,
        "label": "Measure"
      }
    ],
    "by_domain": [
      {
        "name": "Care Management",
        "concepts": 5,
        "approved": 4,
        "required": 29,
        "satisfied": 24,
        "pct": 82.8
      },
      {
        "name": "Claims",
        "concepts": 72,
        "approved": 13,
        "required": 358,
        "satisfied": 245,
        "pct": 68.4
      }
    ],
    "markers": {
      "filled_automatically": 116,
      "to_check": 184,
      "need_you": 154,
      "confirmed": 44
    },
    "missing": [
      {
        "concept_id": "term:claim-id",
        "label": "Claim ID",
        "type": "term",
        "type_label": "Term",
        "domain": "Claims",
        "status": "draft",
        "missing": [
          "a meaning",
          "a steward"
        ]
      },
      {
        "concept_id": "term:claim-line-id",
        "label": "Claim line ID",
        "type": "term",
        "type_label": "Term",
        "domain": "Claims",
        "status": "draft",
        "missing": [
          "a meaning",
          "a steward"
        ]
      }
    ],
    "missing_total": 108
  },
  "questions": {
    "total": 14,
    "ready": 14,
    "pct": 100.0,
    "questions": [
      {
        "id": "q01",
        "text": "How many active members did we have on June 30, 2026?",
        "domain": "Membership & Enrollment",
        "expected": "answer",
        "requires": [
          {
            "label": "Active member",
            "concept_id": "metric:active-members",
            "concept_label": "Active members",
            "state": "published"
          },
          {
            "label": "Coverage span",
            "concept_id": "term:coverage-span",
            "concept_label": "Coverage span",
            "state": "published"
          }
        ],
        "ready": true,
        "missing": [],
        "ready_when_approved": true
      },
      {
        "id": "q02",
        "text": "How many member months did we have in the second quarter of 2026?",
        "domain": "Membership & Enrollment",
        "expected": "answer",
        "requires": [
          {
            "label": "Member month",
            "concept_id": "metric:member-months",
            "concept_label": "Member months",
            "state": "published"
          },
          {
            "label": "Coverage span",
            "concept_id": "term:coverage-span",
            "concept_label": "Coverage span",
            "state": "published"
          }
        ],
        "ready": true,
        "missing": [],
        "ready_when_approved": true
      }
    ]
  },
  "ai": {
    "agents": 12,
    "meeting_shape": 5,
    "pct": 41.7,
    "avg_field_pct": 88.8,
    "items": [
      {
        "asset_id": "ai-registry:Appeals Drafting Assistant",
        "name": "Appeals Drafting Assistant",
        "kind": "ai_system",
        "purpose": "Prepares a first draft of the plan's response letter to a member appeal.",
        "items": [
          {
            "field": "owner",
            "label": "an owner",
            "ok": false
          },
          {
            "field": "purpose",
            "label": "a purpose",
            "ok": true
          }
        ],
        "pct": 83,
        "meets_shape": false,
        "missing": [
          "an owner"
        ]
      },
      {
        "asset_id": "ai-registry:Benefits Assistant",
        "name": "Benefits Assistant",
        "kind": "agent",
        "purpose": "Answers members' questions about what their plan covers and what they will pay, in chat and on the member portal.",
        "items": [
          {
            "field": "owner",
            "label": "an owner",
            "ok": true
          },
          {
            "field": "purpose",
            "label": "a purpose",
            "ok": true
          }
        ],
        "pct": 100,
        "meets_shape": true,
        "missing": []
      }
    ]
  },
  "shapes": {
    "term": {
      "label": "Term",
      "required": [
        "definition",
        "owner"
      ]
    },
    "metric": {
      "label": "Measure",
      "required": [
        "definition",
        "owner"
      ]
    },
    "rule": {
      "label": "Business rule",
      "required": [
        "definition",
        "owner"
      ]
    },
    "code_value": {
      "label": "Code meaning",
      "required": [
        "definition",
        "owner"
      ]
    },
    "agent": {
      "label": "AI system or agent",
      "required": [
        "owner",
        "purpose"
      ]
    }
  }
}
```

### GET `/api/coverage/history`

One row each time a stage is first reached and after every publish.

Response:

```json
{
  "history": [
    {
      "id": 1,
      "at": "2026-11-13T18:49:06Z",
      "stage": "inventory",
      "scores": {
        "agents": 0,
        "agents_ready": 0,
        "ai_pct": 0.0,
        "approved_concepts": 0,
        "concepts": 0,
        "estate_pct": 0.0,
        "knowledge_pct": 0.0,
        "questions_pct": 0.0,
        "questions_ready": 0,
        "questions_total": 14,
        "systems_scanned": 0,
        "systems_total": 208,
        "technical_pct": 0.0
      }
    },
    {
      "id": 2,
      "at": "2026-11-13T18:49:18Z",
      "stage": "scanned",
      "scores": {
        "agents": 12,
        "agents_ready": 0,
        "ai_pct": 62.6,
        "approved_concepts": 0,
        "concepts": 0,
        "estate_pct": 3.8,
        "knowledge_pct": 0.0,
        "questions_pct": 0.0,
        "questions_ready": 0,
        "questions_total": 14,
        "systems_scanned": 8,
        "systems_total": 208,
        "technical_pct": 0.0
      }
    }
  ]
}
```

### GET `/api/ai`

AI systems and agents: readiness checklist, tools and what each reads, data used, allowed purposes, governing policies and the measures they depend on.

Response:

```json
{
  "agents": [
    {
      "asset_id": "ai-registry:Appeals Drafting Assistant",
      "name": "Appeals Drafting Assistant",
      "kind": "ai_system",
      "purpose": "Prepares a first draft of the plan's response letter to a member appeal.",
      "items": [
        {
          "field": "owner",
          "label": "an owner",
          "ok": false
        },
        {
          "field": "purpose",
          "label": "a purpose",
          "ok": true
        }
      ],
      "pct": 83,
      "meets_shape": false,
      "missing": [
        "an owner"
      ],
      "owner": "",
      "model": "general-assistant-large",
      "tools": [
        {
          "name": "read_case",
          "description": "Reads the appeal case file.",
          "reads": "Appeals and Grievance Tracker"
        },
        {
          "name": "find_policy",
          "description": "Finds the relevant policy text.",
          "reads": "Corporate Policy Library"
        }
      ],
      "data_used": [
        "Appeal case files",
        "Claims Payment Policy"
      ],
      "allowed_purposes": [
        "Letter drafting"
      ],
      "human_oversight": "An appeals specialist edits and signs every letter.",
      "policies": [
        {
          "label": "the PHI Handling Policy",
          "id": "docs:phi-handling-policy.md",
          "kind": "asset"
        },
        {
          "label": "What counts as protected health information",
          "id": "rule:what-counts-as-protected-health-information",
          "kind": "concept"
        }
      ],
      "depends_on": [
        {
          "id": "term:claim",
          "label": "Claim",
          "status": "approved"
        },
        {
          "id": "rule:what-counts-as-protected-health-information",
          "label": "What counts as protected health information",
          "status": "approved"
        }
      ]
    },
    {
      "asset_id": "ai-registry:Benefits Assistant",
      "name": "Benefits Assistant",
      "kind": "agent",
      "purpose": "Answers members' questions about what their plan covers and what they will pay, in chat and on the member portal.",
      "items": [
        {
          "field": "owner",
          "label": "an owner",
          "ok": true
        },
        {
          "field": "purpose",
          "label": "a purpose",
          "ok": true
        }
      ],
      "pct": 100,
      "meets_shape": true,
      "missing": [],
      "owner": "Juniper Velmark",
      "model": "general-assistant-large",
      "tools": [
        {
          "name": "lookup_benefits",
          "description": "Reads the benefit summary for the member's plan.",
          "reads": "Benefits Lookup API"
        },
        {
          "name": "check_eligibility",
          "description": "Checks whether the member has coverage on a date.",
          "reads": "Eligibility Verification API"
        }
      ],
      "data_used": [
        "Plan benefit summaries",
        "Coverage spans"
      ],
      "allowed_purposes": [
        "Member self-service",
        "Benefit explanation"
      ],
      "human_oversight": "Conversations are sampled weekly by Member Services quality reviewers. Members can ask for a person at any time.",
      "policies": [
        {
          "label": "the PHI Handling Policy",
          "id": "docs:phi-handling-policy.md",
          "kind": "asset"
        },
        {
          "label": "What counts as protected health information",
          "id": "rule:what-counts-as-protected-health-information",
          "kind": "concept"
        }
      ],
      "depends_on": [
        {
          "id": "term:plan",
          "label": "Plan",
          "status": "approved"
        },
        {
          "id": "term:coverage-span",
          "label": "Coverage span",
          "status": "approved"
        }
      ]
    }
  ],
  "summary": {
    "agents": 12,
    "meeting_shape": 5,
    "pct": 41.7,
    "avg_field_pct": 88.8
  }
}
```

### GET `/api/questions`

The benchmark questions with readiness and the latest verdict per mode (`correct|incorrect|error|null`).

Response:

```json
{
  "total": 14,
  "ready": 14,
  "pct": 100.0,
  "questions": [
    {
      "id": "q01",
      "text": "How many active members did we have on June 30, 2026?",
      "domain": "Membership & Enrollment",
      "expected": "answer",
      "requires": [
        {
          "label": "Active member",
          "concept_id": "metric:active-members",
          "concept_label": "Active members",
          "state": "published"
        },
        {
          "label": "Coverage span",
          "concept_id": "term:coverage-span",
          "concept_label": "Coverage span",
          "state": "published"
        }
      ],
      "ready": true,
      "missing": [],
      "ready_when_approved": true,
      "latest": {
        "without_context": "correct",
        "with_context": "correct"
      }
    },
    {
      "id": "q02",
      "text": "How many member months did we have in the second quarter of 2026?",
      "domain": "Membership & Enrollment",
      "expected": "answer",
      "requires": [
        {
          "label": "Member month",
          "concept_id": "metric:member-months",
          "concept_label": "Member months",
          "state": "published"
        },
        {
          "label": "Coverage span",
          "concept_id": "term:coverage-span",
          "concept_label": "Coverage span",
          "state": "published"
        }
      ],
      "ready": true,
      "missing": [],
      "ready_when_approved": true,
      "latest": {
        "without_context": "incorrect",
        "with_context": "correct"
      }
    }
  ]
}
```

### GET `/api/decisions`

Newest-first decision history.

Query: `limit`

Response:

```json
{
  "decisions": [
    {
      "id": 59,
      "at": "2026-11-13T18:55:11Z",
      "actor": "Priya Shah",
      "action": "add_relationship",
      "target_kind": "relation",
      "target_id": "r_7565ff91013c",
      "target_label": "r_7565ff91013c",
      "reason": null
    },
    {
      "id": 58,
      "at": "2026-11-13T18:55:11Z",
      "actor": "Priya Shah",
      "action": "batch_approve",
      "target_kind": "system",
      "target_id": "concepts",
      "target_label": "concepts",
      "reason": null
    }
  ]
}
```

### GET `/api/model`

Whether a model is connected. Never returns a key.

Response:

```json
{
  "configured": true,
  "model": "claude-haiku-5-5"
}
```

### GET `/api/monitor`

What changed and what needs attention, in six sections (each item has one action pointing at a screen and target). The `agent_measures` section has one item per agent, not per term: it adds `agent`, `count` and `concept_ids`, and its single action opens the first of those.

Response:

```json
{
  "total": 21,
  "sections": [
    {
      "key": "source_changed",
      "title": "Terms whose source changed",
      "items": []
    },
    {
      "key": "past_review",
      "title": "Past their review date",
      "items": []
    }
  ]
}
```

### GET `/api/mywork`

The steward's own items: drafts and open issues in the areas they own (matching on owner/steward name). Empty `steward` returns everything. `all_count` is the number across all areas.

Query: `steward`

Response:

```json
{
  "steward": "Anselm",
  "domains": [
    "Finance",
    "Member Services"
  ],
  "count": 76,
  "concepts": [
    {
      "kind": "concept",
      "id": "term:member-id",
      "label": "Member ID",
      "type_label": "Term",
      "domain": "Member Services",
      "reason": "Needs a check",
      "confidence": "Strong"
    },
    {
      "kind": "concept",
      "id": "metric:pharmacy-paid",
      "label": "Pharmacy paid",
      "type_label": "Measure",
      "domain": "Pharmacy",
      "reason": "Needs a check",
      "confidence": "Fair"
    }
  ],
  "issues": [
    {
      "kind": "issue",
      "id": "i_07b3634b81f8",
      "issue_kind": "missing_definition",
      "label": "\"Coverage\" has no written meaning yet.",
      "domain": "Membership & Enrollment"
    },
    {
      "kind": "issue",
      "id": "i_1f4876b9b0ef",
      "issue_kind": "missing_definition",
      "label": "\"Coverage ID\" has no written meaning yet.",
      "domain": "Membership & Enrollment"
    }
  ],
  "all_count": 201
}
```


## Building the knowledge

### POST `/api/scan`

Scan sources (all connectable ones, or `source_ids`). Re-scanning detects new/changed/gone items and marks approved items whose source changed as `stale` (see `/api/impact`).

Request body:

```json
{}
```

Response:

```json
{
  "results": [
    {
      "source_id": "ai-registry",
      "name": "AI Governance Registry",
      "kind": "ai_registry",
      "assets": 36,
      "new": 0,
      "changed": 0,
      "vanished": 0,
      "summary": "Found 12 AI systems and agents."
    },
    {
      "source_id": "apis-eligibility-api-openapi",
      "name": "Eligibility Verification API",
      "kind": "openapi",
      "assets": 33,
      "new": 0,
      "changed": 0,
      "vanished": 0,
      "summary": "Found 4 service operations and 24 described data fields."
    }
  ],
  "total_items": 287,
  "changes": {
    "marked_stale": [],
    "restored": []
  }
}
```

### POST `/api/draft`

Write the first draft from what was scanned. Never overwrites a person's edits; rejected items stay rejected. `enrich: true` also runs the model-assisted suggestions (see `POST /api/suggest`; at most 12 model calls) and returns `model_required` if no model is connected. The response gains an additive `suggestions` object (same shape as the `/api/suggest` response, `null` without enrich); `enriched` is the number of suggested fields.

Request body:

```json
{
  "enrich": false
}
```

Response:

```json
{
  "concepts_created": 0,
  "concepts_refreshed": 158,
  "skipped_rejected": 0,
  "drafts_by_type": {
    "code_value": 38,
    "metric": 18,
    "rule": 12,
    "term": 80
  },
  "relations": 524,
  "relations_created": 0,
  "issues_created": {
    "conflict": 0,
    "missing_owner": 0,
    "missing_definition": 0,
    "join_candidate": 0
  },
  "joins": {
    "declared": 7,
    "candidates": 4,
    "identity": 2
  },
  "code_meanings_found": 7,
  "code_meanings_missing": 31,
  "rules": 12,
  "ai": {
    "agents": 12,
    "missing_owner": 3,
    "relations": 139
  },
  "enriched": 0,
  "counts": {
    "systems": 208,
    "connectable": 8,
    "sources": 9,
    "assets": 287,
    "drafts": 104,
    "approved": 44,
    "rejected": 0,
    "stale": 0,
    "concepts": 148,
    "relations": 524,
    "open_issues": 103,
    "releases": 1
  }
}
```

### POST `/api/suggest`

Additive. Model-assisted suggestions for gaps the rules could not fill: (a) meanings for code values that have none, (b) definitions for terms without one, (c) clearer business labels for awkward generated ones (the original is kept under `also_called`), (d) likely synonyms, (e) cleaner titles for long rule titles (scope `titles`; the original title is kept under `also_called`). Requires a connected model (`model_required` otherwise). Items go to the model in batches with strict JSON output, malformed answers are skipped, and one run makes at most 12 calls. Every suggestion is stored as *Suggested, please check* (`state: "suggested"`), with the evidence that was sent kept on the item; nothing is approved. The model may answer "cannot tell"; that item stays *Needs you*.

Request body (`scope` is one of `all` (default), `codes`, `definitions`, `labels`, `titles`, `synonyms`):

```json
{
  "scope": "all"
}
```

Response:

```json
{
  "scope": "all",
  "calls": 7,
  "skipped_batches": 0,
  "filled": {"code_meanings": 29, "definitions": 35, "labels": 12, "titles": 9, "synonyms": 65},
  "cannot_tell": 6,
  "suggested_total": 141,
  "examples": [{"concept": "Claim type: FAC", "type": "code_value", "field": "definition", "suggestion": "Facility claim for hospital or institutional care services."}]
}
```

Additive fields elsewhere: in `GET /api/concepts/{id}` each entry of `fields` has `suggested_by_model` (boolean) and `suggestion_evidence` (the text that was sent to the model, or null). In `GET /api/coverage`, `knowledge.markers.suggested_by_model` counts suggested fields nobody has confirmed, `knowledge.suggested_unconfirmed` counts required fields that are filled only by such a suggestion, and `knowledge.pct_without_suggestions` is the completeness percentage with those left out (`knowledge.pct` still counts them). Approving an item, or editing the field, confirms the suggestion.

### POST `/api/concepts`

Create a term, measure, rule or code meaning (`type`). Fields: `label`, `definition`, `also_called` [], `category`, `domain`, `owner`, `steward`, `sensitivity`, and for measures `formula_sql`, `unit`, `grain`, `time_basis`. Returns the full record (201).

Request body:

```json
{
  "type": "term",
  "label": "Doc example term",
  "definition": "An example created while writing this document.",
  "also_called": [
    "example"
  ],
  "category": "Examples",
  "owner": "Jordan Lee",
  "actor": "Priya Shah"
}
```

Response:

```json
{
  "id": "term:doc-example-term-2",
  "type": "term",
  "type_label": "Term",
  "label": "Doc example term",
  "definition": "An example created while writing this document.",
  "domain": null,
  "owner": "Jordan Lee",
  "steward": null,
  "status": "draft",
  "origin": "human",
  "confidence": "Strong",
  "version": 1,
  "review_by": null,
  "needs": [
    "a steward",
    "an area"
  ],
  "model_drafted": false,
  "fields": [
    {
      "field": "definition",
      "label": "Meaning",
      "value": "An example created while writing this document.",
      "state": "confirmed",
      "state_text": "Confirmed by a person",
      "source": null
    },
    {
      "field": "owner",
      "label": "Owner",
      "value": "Jordan Lee",
      "state": "confirmed",
      "state_text": "Confirmed by a person",
      "source": null
    }
  ],
  "also_called": [
    {
      "label": "example",
      "kind": "synonym"
    }
  ],
  "category": {
    "id": "category:examples",
    "label": "Examples"
  },
  "measure": null,
  "confidence_reasons": [
    "Entered by a person."
  ],
  "relationships": [],
  "where_it_lives": [],
  "evidence": [],
  "issues": [],
  "history": [
    {
      "at": "2026-11-13T18:55:30Z",
      "actor": "Priya Shah",
      "action": "create",
      "reason": null
    }
  ],
  "completeness": {
    "satisfied": 2,
    "total": 6,
    "pct": 33,
    "items": [
      {
        "field": "definition",
        "label": "a meaning",
        "ok": true
      },
      {
        "field": "owner",
        "label": "an owner",
        "ok": true
      }
    ],
    "missing": [
      "a steward",
      "an area"
    ]
  },
  "sensitivity": "internal",
  "technical": {
    "confidence_score": 1.0,
    "formula_sql": null,
    "spec": {
      "confidence_reasons": [
        "Entered by a person."
      ],
      "provenance": {
        "category": "human",
        "definition": "human",
        "owner": "human"
      }
    },
    "broader_id": "category:examples"
  }
}
```

### PATCH `/api/concepts/{id}`

Edit any of the fields above; `also_called` replaces the list, `add_also_called` / `remove_also_called` change it. Returns the full record plus `changed`. Each edit adds a version and a history entry.

Request body:

```json
{
  "definition": "Reworded example.",
  "add_also_called": [
    "sample"
  ],
  "actor": "Priya Shah",
  "reason": "Clearer."
}
```

Response:

```json
{
  "id": "term:doc-example-term-2",
  "type": "term",
  "type_label": "Term",
  "label": "Doc example term",
  "definition": "Reworded example.",
  "domain": null,
  "owner": "Jordan Lee",
  "steward": null,
  "status": "draft",
  "origin": "human",
  "confidence": "Strong",
  "version": 2,
  "review_by": null,
  "needs": [
    "a steward",
    "an area"
  ],
  "model_drafted": false,
  "fields": [
    {
      "field": "definition",
      "label": "Meaning",
      "value": "Reworded example.",
      "state": "confirmed",
      "state_text": "Confirmed by a person",
      "source": null
    },
    {
      "field": "owner",
      "label": "Owner",
      "value": "Jordan Lee",
      "state": "confirmed",
      "state_text": "Confirmed by a person",
      "source": null
    }
  ],
  "also_called": [
    {
      "label": "example",
      "kind": "synonym"
    },
    {
      "label": "sample",
      "kind": "synonym"
    }
  ],
  "category": {
    "id": "category:examples",
    "label": "Examples"
  },
  "measure": null,
  "confidence_reasons": [
    "Entered by a person."
  ],
  "relationships": [],
  "where_it_lives": [],
  "evidence": [],
  "issues": [],
  "history": [
    {
      "at": "2026-11-13T18:55:30Z",
      "actor": "Priya Shah",
      "action": "edit",
      "reason": "Clearer."
    },
    {
      "at": "2026-11-13T18:55:30Z",
      "actor": "Priya Shah",
      "action": "create",
      "reason": null
    }
  ],
  "completeness": {
    "satisfied": 2,
    "total": 6,
    "pct": 33,
    "items": [
      {
        "field": "definition",
        "label": "a meaning",
        "ok": true
      },
      {
        "field": "owner",
        "label": "an owner",
        "ok": true
      }
    ],
    "missing": [
      "a steward",
      "an area"
    ]
  },
  "sensitivity": "internal",
  "technical": {
    "confidence_score": 1.0,
    "formula_sql": null,
    "spec": {
      "confidence_reasons": [
        "Entered by a person."
      ],
      "provenance": {
        "category": "human",
        "definition": "human",
        "owner": "human"
      }
    },
    "broader_id": "category:examples"
  },
  "changed": true
}
```

### POST `/api/concepts/{id}/decision`

`action`: `approve` (blocked with `conflict_open` while versions disagree, and with `definition_required` when there is no meaning), `reject`, `reopen`. Approving also sets a review-by date 180 days out and approves its draft links.

Request body:

```json
{
  "action": "approve",
  "actor": "Priya Shah",
  "reason": "Checked with the team."
}
```

Response:

```json
{
  "id": "term:doc-example-term-2",
  "status": "approved"
}
```

### POST `/api/concepts/batch-approve`

Approve every draft at or above a confidence (0-1; Strong starts at 0.75), optionally within one `domain`. Takes only items that have a meaning, an owner, no open disagreement and a Strong match (the effective floor is 0.75 even if a lower `min_confidence` is sent). Never takes business rules, and never anything with a model-suggested field that nobody has confirmed.

Request body:

```json
{
  "min_confidence": 0.9,
  "domain": "Claims",
  "actor": "Priya Shah"
}
```

Response:

```json
{
  "approved": 0,
  "left_for_review": 104,
  "ids": []
}
```

### POST `/api/relations`

Add a link between two items. `predicate` is one of `broader`, `part_of`, `related`, `uses`, `governed_by`, `computed_from`, `same_as_candidate`. `from_kind`/`to_kind` default to `concept`. Returns 201.

Request body:

```json
{
  "from_id": "term:doc-example-term-2",
  "predicate": "related",
  "to_id": "term:member",
  "actor": "Priya Shah"
}
```

Response:

```json
{
  "id": "r_fe44831af106",
  "status": "approved"
}
```

### POST `/api/relations/{id}/decision`

`action`: `approve`, `reject`, `reopen`.

Request body:

```json
{
  "action": "reject",
  "actor": "Priya Shah"
}
```

Response:

```json
{
  "id": "r_fe44831af106",
  "status": "rejected"
}
```

### POST `/api/issues/{id}/resolve`

Settle an issue. For a `conflict`: `choice` is the version id (`v1`, `v2`...) and a plain-sentence `reason` is required (otherwise `reason_required`); the chosen calculation and meaning are written to the measure and it is approved. Other kinds accept `resolution` (free text), and `join_candidate` accepts `choice`: `accept` or `reject`; `missing_definition` accepts `definition`, `missing_owner` accepts `owner`.

Request body:

```json
{
  "choice": "v1",
  "reason": "Finance reporting is the governed definition.",
  "actor": "Priya Shah"
}
```

Response: `{"id", "status": "resolved", ...}` (see the resolved issue returned by `GET /api/issues?status=all`).

A conflict issue's `detail` (needed to draw the choice screen) looks like this:

```json
{
  "concept_label": "Active members",
  "concept_type": "metric",
  "policy_context": [],
  "versions": [
    {
      "asset_id": "finance-sql:fin_active_members",
      "columns": [
        "as_of_date",
        "active_members"
      ],
      "description": "Finance reporting: active members at each month end. Active means covered on the date, decided from effective and termination dates. The status flag on the span record is…",
      "differs_from_first": [],
      "headline": "returns 21 rows; the latest shows active members 15,349",
      "id": "v1",
      "result_sample": [
        [
          "2025-01-31",
          11319
        ],
        [
          "2025-02-28",
          11559
        ]
      ],
      "same_as_first": false,
      "source_name": "Finance Reporting Views",
      "sql": "WITH RECURSIVE months(month_start) AS (\n    SELECT '2025-01-01'\n    UNION ALL\n    SELECT date(month_start, '+1 month') FROM months WHERE month_start < '2026-09-01'\n)\nSELE…",
      "variant": null,
      "where": "the finance calculation \"Active members\""
    },
    {
      "asset_id": "bi-dashboards:Executive Summary/1-Active Members",
      "columns": [
        "active_members"
      ],
      "description": "Members currently active on the plan.",
      "differs_from_first": [
        "Only the \"Executive Summary\" dashboard limits it to status code is a."
      ],
      "headline": "gives active members 16,484",
      "id": "v2",
      "result_sample": [
        [
          16484
        ]
      ],
      "same_as_first": false,
      "source_name": "Executive Reporting Dashboards",
      "sql": "SELECT COUNT(DISTINCT mbr_id) AS active_members FROM enrl_spn WHERE sts_cd = 'A'",
      "variant": null,
      "where": "the \"Executive Summary\" dashboard"
    }
  ]
}
```


## Spreadsheet, Excel and CSV

Types are `term`, `metric`, `rule`, `owner`. Columns: Name, Meaning, Also called, Category, Owner, Steward, Status; measures add Calculation, Unit, Grain, Time basis; owners are Name, Area, Role. In uploads a blank cell means "leave as it is", Status is ignored, and imported rows are saved as drafts by a person (`origin: human`).

### GET `/api/sheet`

Rows for the grid. `id` is empty for none; `status` is the machine status, `Status` the display word.

Query: `type`

Response:

```json
{
  "type": "term",
  "columns": [
    "Name",
    "Meaning"
  ],
  "rows": [
    {
      "id": "term:adjusted-claim",
      "Name": "Adjusted claim",
      "Meaning": "A replacement version of an earlier claim, created when price, coding or eligibility is corrected after payment. It points back to the claim it replaces.",
      "Also called": "corrected claim; replacement claim",
      "Category": "Claims",
      "Owner": "",
      "Steward": "Priya Shah",
      "Status": "Approved",
      "status": "approved"
    },
    {
      "id": "term:allowed-amount",
      "Name": "Allowed amount",
      "Meaning": "The most the plan recognises for a service under the provider's contract, before the member's share is taken out. It is usually well below what the provider billed.",
      "Also called": "contracted amount; eligible charge",
      "Category": "Claims",
      "Owner": "",
      "Steward": "",
      "Status": "Needs a check",
      "status": "draft"
    }
  ]
}
```

### POST `/api/sheet`

Bulk upsert from the grid or a pasted block. A row with `id` (or a name that already exists) updates; otherwise it is created. Keys can be sheet headings (`Name`, `Meaning`...) or field names (`label`, `definition`...). Returns a per-row result.

Request body:

```json
{
  "type": "term",
  "rows": [
    {
      "id": "term:doc-example-term-2",
      "Name": "Doc example term",
      "Meaning": "Edited in the grid."
    },
    {
      "Name": "Another new term",
      "Meaning": "Created from the grid.",
      "Also called": "x; y"
    }
  ],
  "actor": "Priya Shah"
}
```

Response:

```json
{
  "type": "term",
  "results": [
    {
      "row": 1,
      "name": "Doc example term",
      "result": "changed",
      "id": "term:doc-example-term-2"
    },
    {
      "row": 2,
      "name": "Another new term",
      "result": "new",
      "id": "term:another-new-term"
    }
  ],
  "summary": {
    "new": 1,
    "changed": 1,
    "unchanged": 0,
    "problems": 0
  }
}
```

### GET `/api/template`

Download an empty workbook (`format=xlsx`, the default) or `csv` with headings and example rows. Query: `type`, `format`. Returns the file with `Content-Disposition: attachment`.

### GET `/api/export`

Download what exists now. Query: `type` (or `type=all` for one workbook with Terms, Measures, Rules and Owners sheets), `format`.

### POST `/api/import/preview`

Upload a file and see what would happen. Nothing is saved. Send `multipart/form-data` with a `file` part and optional `type` / `format` fields, or the raw file as the body with `?type=&format=`. An `.xlsx` is read from the sheet named for the type (Terms, Measures, Rules, Owners) or else the first sheet.

Response:

```json
{
  "preview_id": "c0b07401976b",
  "type": "term",
  "summary": {
    "new": 1,
    "changed": 1,
    "unchanged": 0,
    "problems": 1
  },
  "new": [
    {
      "row": 3,
      "name": "Brand new thing"
    }
  ],
  "changed": [
    {
      "row": 2,
      "name": "Doc example term",
      "changes": [
        "meaning"
      ]
    }
  ],
  "unchanged": [],
  "problems": [
    {
      "row": 5,
      "name": "No meaning",
      "message": "Row 5: \"No meaning\" has no meaning written yet. Add one so it can be approved."
    }
  ]
}
```

### POST `/api/import/commit`

Save a previewed upload (once; previews expire if unused or after a restart).

Request body:

```json
{
  "preview_id": "c0b07401976b",
  "actor": "Priya Shah"
}
```

Response:

```json
{
  "type": "term",
  "results": [
    {
      "row": 2,
      "name": "Doc example term",
      "result": "changed",
      "id": "term:doc-example-term"
    },
    {
      "row": 3,
      "name": "Brand new thing",
      "result": "new",
      "id": "term:brand-new-thing"
    }
  ],
  "summary": {
    "new": 1,
    "changed": 1,
    "unchanged": 0,
    "problems": 1
  }
}
```


## Publishing and change impact

### POST `/api/publish`

Snapshot everything approved as a numbered release. Returns 201, or `nothing_to_publish` (409) if nothing is approved.

Request body:

```json
{
  "actor": "Priya Shah",
  "note": "First reviewed release"
}
```

Response:

```json
{
  "id": "R002",
  "counts": {
    "concepts": 45,
    "by_type": {
      "metric": 7,
      "rule": 12,
      "term": 26
    },
    "relations": 58,
    "joins": 7,
    "agents": 12
  },
  "questions_ready_before": 14,
  "questions_ready_after": 14,
  "questions_total": 14
}
```

### GET `/api/releases`

Newest first.

Response:

```json
{
  "releases": [
    {
      "id": "R002",
      "at": "2026-11-13T18:55:30Z",
      "actor": "Priya Shah",
      "note": "Doc example",
      "counts": {
        "agents": 12,
        "by_type": {
          "metric": 7,
          "rule": 12,
          "term": 26
        },
        "concepts": 45,
        "joins": 7,
        "relations": 58
      }
    },
    {
      "id": "R001",
      "at": "2026-11-13T18:49:48Z",
      "actor": "Priya Shah",
      "note": "First reviewed release",
      "counts": {
        "agents": 12,
        "by_type": {
          "metric": 7,
          "rule": 12,
          "term": 24
        },
        "concepts": 43,
        "joins": 7,
        "relations": 57
      }
    }
  ]
}
```

### GET `/api/releases/{id}/export`

`format=json` (the release content) or `format=skos` (JSON-LD, SKOS vocabulary, one scheme per area). Returns 404 for an unknown release or format.

Query: `format`

Response:

```json
{
  "@context": {
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "dct": "http://purl.org/dc/terms/",
    "cs": "https://contextstudio.example/meridian/vocab#"
  },
  "@id": "https://contextstudio.example/meridian/release/R001",
  "dct:created": "2026-11-13T18:49:48Z",
  "@graph": [
    {
      "@id": "https://contextstudio.example/meridian/scheme/care-management",
      "@type": "skos:ConceptScheme",
      "dct:title": "Care Management"
    },
    {
      "@id": "https://contextstudio.example/meridian/scheme/claims",
      "@type": "skos:ConceptScheme",
      "dct:title": "Claims"
    }
  ]
}
```

### GET `/api/impact`

After a rescan: approved items now marked `stale`, with why, and the measures, benchmark questions and agents affected.

Response:

```json
{
  "stale": [],
  "count": 0,
  "affected_questions": 0,
  "affected_agents": 0
}
```

Example when nothing is stale. After the presenter change `rename_column` and a rescan `stale` lists the affected items, e.g. `{"label": "Claims paid", "why": ["Claims Analytics Warehouse: Clm hdr, pd dt is no longer there."], "affected_questions": [q03, q04, q06, q07, q08, q09], "affected_agents": ["Finance Analytics Agent"]}`; restoring the column and rescanning clears it and restores the previous status.


## Asking the agent and evaluating

These need a connected model (`python3 run.py connect-model`); without one they return `model_required` (409). The two modes use the same instructions, model and settings; `with_context` only adds a block of the published knowledge relevant to the question. Some current models refuse a temperature setting, in which case it is left at the service default.

### POST `/api/ask`

One live answer. `mode`: `without_context` | `with_context` (needs a release). Give `question_id` (gets a verdict against the verified answer) or free `text`. `action` is `sql`, `clarify`, `abstain` or `error`; `result` holds the rows when SQL ran; `knowledge` is the exact block given to the agent (with_context), `context_ids` the items it came from.

Request body:

```json
{
  "question_id": "q12",
  "mode": "without_context"
}
```

Response:

```json
{
  "mode": "without_context",
  "action": "clarify",
  "sql": null,
  "message": "Which revenue measure do you want? The database has premium billing data (prem_bil: billed amount and collected amount, by coverage month). Do you want premiums billed or…",
  "result": null,
  "error": null,
  "context_ids": [],
  "knowledge": null,
  "verdict": "correct",
  "reason": "The agent asked which one was meant, as it should.",
  "latency_ms": 3114,
  "expected": "clarify",
  "question": "What was revenue last quarter?"
}
```

### POST `/api/ask` with free text

Same route; send `text` instead of `question_id` (no verdict is given, since there is no verified answer).


Request body:

```json
{
  "text": "How many active members did we have on June 30, 2026?",
  "mode": "with_context"
}
```

Response:

```json
{
  "mode": "with_context",
  "action": "sql",
  "sql": "SELECT '2026-06-30' AS as_of_date, COUNT(DISTINCT s.mbr_id) AS active_members FROM enrl_spn s WHERE s.eff_dt <= '2026-06-30' AND (s.term_dt IS NULL OR s.term_dt >= '2026-…",
  "message": null,
  "result": {
    "columns": [
      "as_of_date",
      "active_members"
    ],
    "rows": [
      [
        "2026-06-30",
        15066
      ]
    ],
    "truncated": false,
    "elapsed_ms": 5
  },
  "error": null,
  "context_ids": [
    "metric:active-members",
    "metric:member-months"
  ],
  "knowledge": "KNOWLEDGE (approved business definitions for this company):\n- Active members (measure): Finance reporting: active members at each month end. Active means covered on the d…",
  "verdict": null,
  "reason": null,
  "latency_ms": 1810,
  "question": "How many active members did we have on June 30, 2026?"
}
```

### POST `/api/evaluate`

Start a full run (every benchmark question, both modes) in the background. Returns 202 `{"started": true, "status": {...}}` (`started: false` if a run is already going). Needs a model and a release.


### GET `/api/evaluate/latest`

Progress and the latest full run (each mode also carries `sampling`: the model name and the sampling settings actually sent, e.g. `temperature_requested`, `temperature_used` and `temperature_omitted: true` when the model rejected `temperature` and the call was retried without it; `run.sampling` repeats the first): score per mode and each question's answer and verdict in both modes. `improved` is true when it went from not-correct to correct. Verdict is `correct` (result within 0.5% of the verified answer, or the right clarify/abstain), `incorrect` or `error`.

Response:

```json
{
  "status": {
    "running": false,
    "done": 0,
    "total": 0,
    "error": null,
    "code": null,
    "started": null
  },
  "run": {
    "modes": {
      "without_context": {
        "run_id": 7,
        "at": "2026-11-13T18:55:33Z",
        "model": "claude-haiku-5-5",
        "release_id": "R002",
        "score": {
          "correct": 1,
          "total": 1,
          "pct": 100.0
        },
        "sampling": {"model": "claude-haiku-5-5", "provider": "anthropic", "temperature_requested": 0.0, "temperature_used": 0.0, "temperature_omitted": false, "max_tokens": 2048}
      },
      "with_context": {
        "run_id": 6,
        "at": "2026-11-13T18:50:30Z",
        "model": "claude-haiku-5-5",
        "release_id": "R001",
        "score": {
          "correct": 10,
          "total": 14,
          "pct": 71.4
        }
      }
    },
    "questions": [
      {
        "id": "q01",
        "text": "How many active members did we have on June 30, 2026?",
        "expected": "answer",
        "domain": "Membership & Enrollment",
        "without_context": null,
        "with_context": {
          "action": "sql",
          "sql": "SELECT '2026-06-30' AS as_of_date, COUNT(DISTINCT s.mbr_id) AS active_members FROM enrl_spn s WHERE s.eff_dt <= '2026-06-30' AND (s.term_dt IS NULL OR s.term_dt >= '2026-…",
          "message": null,
          "verdict": "correct",
          "reason": "Matches the verified answer.",
          "result": {
            "columns": [
              "as_of_date",
              "active_members"
            ],
            "rows": [
              [
                "2026-06-30",
                15066
              ]
            ],
            "truncated": false
          },
          "context_ids": [
            "metric:active-members",
            "metric:member-months"
          ],
          "latency_ms": 2114
        },
        "improved": false
      },
      {
        "id": "q02",
        "text": "How many member months did we have in the second quarter of 2026?",
        "expected": "answer",
        "domain": "Membership & Enrollment",
        "without_context": null,
        "with_context": {
          "action": "sql",
          "sql": "WITH RECURSIVE months(month_start) AS (SELECT '2025-01-01' UNION ALL SELECT date(month_start, '+1 month') FROM months WHERE month_start < '2026-09-01') SELECT COUNT(*) AS…",
          "message": null,
          "verdict": "correct",
          "reason": "Matches the verified answer.",
          "result": {
            "columns": [
              "member_months"
            ],
            "rows": [
              [
                43146
              ]
            ],
            "truncated": false
          },
          "context_ids": [
            "metric:active-members",
            "metric:member-months"
          ],
          "latency_ms": 3525
        },
        "improved": false
      }
    ]
  }
}
```


## Presenter

### POST `/api/presenter/upstream-change`

Simulate another team's change. `kind`: `rename_column` (renames a payment-date column in the claims warehouse) or `restore`. Then call `POST /api/scan` and `GET /api/impact`.

Request body:

```json
{
  "kind": "rename_column"
}
```

Response:

```json
{
  "kind": "restore",
  "changed": false,
  "table": "clm_hdr",
  "column_from": "pay_dt",
  "column_to": "pd_dt",
  "next": "Scan again to see what it affects."
}
```

### POST `/api/presenter/reset`

Restore the sample sources and return the knowledge store to inventory only (stage `inventory`). Returns the same body as `GET /api/state`.

## MCP

`python3 run.py mcp` (or `python3 -m studio.mcp_server`) speaks MCP protocol `2024-11-05` over stdio, line-delimited JSON-RPC. Tools: `search_knowledge(query)`, `get_concept(id_or_label)`, `get_metric(label)`, `list_policies(agent)`. It reads only the latest published release. Client config:

```json
{"mcpServers": {"context-studio": {"command": "python3", "args": ["/absolute/path/to/context-studio/run.py", "mcp"]}}}
```

## Additive fields from the polish pass

All of these are additive; nothing existing changed shape.

- `GET /api/state` has `mcp`: `{"command": "python3", "args": ["/absolute/path/to/run.py", "mcp"]}` (the real absolute path of this copy), plus an `env` object when `CS_DATA_DIR` or `CS_DB` is set. The UI shows it as the agent connection snippet.
- `GET /api/sources` (each source) has `kind_label`: a plain name for the kind (Database, Service description, Saved calculations, Dashboards, Documents, AI register, System list). `kind` is unchanged.
- `GET /api/questions` (each question) has `could_help`: up to 5 items, each `{id, label, kind, kind_label, state, state_label, reason}`. They are unconfirmed measures, code meanings and rules (at most 2 rules) whose linked tables and fields overlap what the verified answer or the confirmed required items read. `reason` is one plain sentence. Items the question names but nobody has confirmed come first.
- `GET /api/concepts` and `GET /api/concepts/{id}` have `suggested_by_assistant` (true when a model suggestion on the item has not been confirmed) and `suggested_fields` (which fields). In the detail, a suggested field has `state_text` "Suggested by the assistant, please check" and no source line.
- `GET /api/sheet` rows have `suggested_by_assistant`; their `Status` reads "Suggested by the assistant, please check" while a suggestion is unconfirmed.
- `GET /api/evaluate/latest`: while a run is going on, `run` is the last completed run (not the half-finished one). `status.question_number` is the question being asked (1-based), and `status.total` and `status.done` now count questions rather than answers. `run.comparison_rule` is the plain rule used to mark answers, and `run.same_instructions` is true (both modes get the same instructions; only the knowledge differs).
- `POST /api/suggest` accepts scope `titles` and reports `filled.titles`. Suggested titles are stored as suggestions; the original title stays under `also_called`.
- Knowledge selection for the agent (`studio/agent.py`) adds one hop through physical structure: approved measures, code meanings and rules linked to the same tables or fields as the selected items, ranked last and within the same size cap. The knowledge block names that section "ALSO LINKED TO THE SAME DATA". `context_ids` on an answer may therefore include such items.
- Rule titles from the first draft are now short complete phrases (about 8 words, at most 10, no trailing "must be"). Existing rules keep their titles until the draft is written again.

# Business layer v2

Everything here is additive. Routes and field names follow DESIGN section 8. Nothing from the first version changed shape except where a response now also carries a `thing` or `link` reference (listed at the end). Errors keep the usual shape `{"error": "<plain sentence>", "code": "<machine code>"}` with the HTTP status noted per route. Every example below was taken from a running server and trimmed (`...` marks cut lists).

## Added or different from DESIGN section 8 (read this first)

Fields and rules the screens can rely on that DESIGN did not spell out. No names were changed.

- **Person.** Every route that depends on who is asking takes `?person=<person id>` (or `"person"` in a JSON body). Without it the default person is used: `p-priya-raman` (Priya Raman, Data Steward, Claims). She is steward of Claims › Claims Payment and Claims › Appeals. The Claims domain owner is `p-marcus-bell`; the governance lead is `p-nadia-kowalski`.
- **IDs must be percent-encoded** in paths (`encodeURIComponent`): data set ids contain `:` and field ids contain `.`, `/` or spaces. Query values are decoded once.
- **`GET /api/people`** returns a bare JSON array, not an object. Each person has `roles` with `role` keys `governance_lead`, `data_owner`, `data_steward`, `data_custodian`, `ai_system_owner` and a `role_label`. `inherited: true` means the role is held for an area and reaches everything under it; `false` means it was set directly on one data set or system (an override).
- **Status** is always two keys: `status` (a machine key: `not_started`, `in_progress`, `ready`, `approved`, `rework`; for glossary items `draft`, `approved` and so on) and `status_label` (the words to show: Not started, In progress, Ready for approval, Approved, Needs rework).
- **Cell state** is one of `source` (read from the system or a document), `suggested` (the assistant proposes it, a person confirms), `needs_you` (required and empty), `confirmed` (a person typed or accepted it), `empty` (not required, not filled). Cells may carry `why` (one plain sentence) and `link` (`{kind, id}` pointing to a thing).
- **`GET /api/datasets`** returns `{datasets, count, person}`.
- **Workbook** responses carry `lookups` (`terms`, `people`) for pick lists, and every column has `required_level` (`always`, `critical`, `optional`) next to the boolean `required`. Workbook columns never return `standard`; only `/api/templates` does.
- **Things.** `kind` is one of `dataset`, `field`, `term`, `measure`, `rule`, `codelist`, `system`, `ai`, `area` (a domain or a subdomain). A node or connection item is always `{kind, id, title, kind_label}`; its `{kind, id}` always resolves through `GET /api/thing/{kind}/{id}`.
- **Map** nodes and edges refer to each other by `key` = `"<kind>:<id>"`; edges use `from` and `to` with those keys. `left_out` is keyed by column label, for example `{"Fields": 21}`, and `columns` lists every column with `count` and `left_out`.
- **Glossary patch** uses `PATCH /api/glossary/sheet` with the subdomain in the body.
- `PATCH /api/thing/{kind}/{id}` was added so a term, measure, rule or AI system can be edited from its own page.
- `GET /api/questions` items gain `knowledge_used` (see the end of this section).
- **Where a data set lives.** By what it holds, not the system it sits in: prior authorization sits in Care Management › Prior Authorization, premium billing in Finance › Premium and Billing, prescription claims in Pharmacy › Pharmacy Claims, member and coverage tables in Membership & Enrollment, claim header and line in Claims › Claims Payment. The rules are deterministic, applied at scan time and, once per store, to existing stores on start (data added by upload or Add data is never moved).
- **Field titles.** A field takes its linked term's label only when that term is specific to it (no other field in the data set links the same term and it is not the data set's own subject); otherwise the technical name is expanded. No two fields in a data set share a title.
- **Business-readable titles.** Every `title` (and a data set card's `name`) is a business name, never the raw table or column name. The order is: a name a person typed or the assistant suggested in the workbook, else (for fields) the best glossary term linked to the field, else the technical name in plain words with common abbreviations expanded ("clm_hdr" becomes "Claim header", "clm_sts_cd" becomes "Claim status code"). A code list is "<field title> codes" ("Claim status codes"). The raw name is returned next to it as `technical_name` on thing records, map nodes, connection items, `thing` references from `/api/thing`-style refs, data set cards (`/api/datasets`, `/api/me`, `/api/approvals`) and in the workbook `dataset` object. Show `title`; show `technical_name` only in the "technical" detail.
- **`missing`** on a term, measure or rule never lists "a steward" or "an owner" when the area (or an override) has one; it lists them only when nobody holds the role.
- **Every glossary item has a home subdomain** (so `unplaced` in `/api/glossary/tree` is 0): decided from the data it is linked to, else from its words, else the domain's first subdomain.
- `GET /api/state` has `default_person` (`{id, name, title}`), the person used when a request names nobody.

Words never shown to business users (labels, help, `why`, `in_words`): ontology, knowledge graph, taxonomy, semantic, SKOS, RDF, entity, predicate, asset, schema, concept. Standard names appear only in `standard` fields of `/api/templates`.

## Organisation

### GET `/api/people`

```json
[{"id": "p-ahmed-siddiqui", "name": "Ahmed Siddiqui", "title": "Chief Compliance Officer",
  "roles": [{"assignment_id": 11, "role": "data_owner", "role_label": "Data owner", "scope_kind": "subdomain",
             "scope_id": "sub:corporate:policy-and-compliance", "scope_label": "Corporate › Policy and Compliance", "inherited": true}, ...]}, ...]
```

About 30 people. Subdomain ids look like `sub:<domain>:<name>`, domain ids `dom:<domain>`, person ids `p-<name>`.

### GET `/api/org`

Domains, their subdomains (3 to 5 each), who is responsible, and what is missing. Some owners and stewards are missing on purpose.

```json
{"domains": [{"id": "dom:membership-enrollment", "name": "Membership & Enrollment", "owner": {"id": "p-grace-lindqvist", "name": "Grace Lindqvist"},
   "thing": {"kind": "area", "id": "dom:membership-enrollment", "title": "Membership & Enrollment"},
   "subdomains": [{"id": "sub:membership-enrollment:eligibility", "name": "Eligibility",
      "owner": {"id": "p-grace-lindqvist", "name": "Grace Lindqvist"}, "steward": {"id": "p-elena-vasquez", "name": "Elena Vasquez"}, "owner_inherited": true,
      "counts": {"datasets": 5, "terms": 12, "measures": 2, "rules": 1, "ai_systems": 0},
      "progress": {"filled": 100, "total": 255, "pct": 39}, "unassigned_roles": [],
      "thing": {"kind": "area", "id": "sub:membership-enrollment:eligibility", "title": "Eligibility"}}, ...],
   "unassigned_roles": []}, ...],
 "unassigned": [{"scope_kind": "subdomain", "scope_id": "sub:provider-network:credentialing", "label": "Provider Network › Credentialing",
   "domain": "Provider Network", "subdomain": "Credentialing", "missing_role": "data_owner", "role_label": "Data owner",
   "sentence": "Provider Network › Credentialing has no data owner."}, ...],
 "summary": ["5 areas have no steward", ...], "agent_result": null,
 "governance_lead": {"id": "p-nadia-kowalski", "name": "Nadia Kowalski"}, "can_assign": false,
 "person": {"id": "p-priya-raman", "name": "Priya Raman"}}
```

`can_assign` is true only for the governance lead.

### POST `/api/assignments`

Body `{"person_id", "role", "scope_kind", "scope_id"}` with `scope_kind` of `domain`, `subdomain`, `system`, `dataset` (and `ai` for `ai_system_owner`). Only the governance lead may change assignments (call with `?person=p-nadia-kowalski`); anyone else gets 403. A new assignment replaces the person in the same role and scope (`replaced_person_ids`). `data_custodian` can only be set on a system or data set. 201:

```json
{"id": 55, "assignment": {"assignment_id": 55, "role": "data_steward", "role_label": "Data steward", "scope_kind": "subdomain",
  "scope_id": "sub:care-management:care-programs", "scope_label": "Care Management › Care Programs", "inherited": true}, "replaced_person_ids": []}
```

403: `{"error": "Only the governance lead can change who is responsible. Ask Nadia Kowalski.", "code": "not_yours"}`. 404 for an unknown person or scope or role.

### DELETE `/api/assignments/{id}`

Removes the assignment; whatever sits above it (the area's steward or owner) applies again. 200 with `{"deleted": true, "id", "role", "scope_kind", "scope_id"}`; 404 when it does not exist; 403 for anyone but the governance lead.

### GET `/api/me`

```json
{"person": {"id": "p-priya-raman", "name": "Priya Raman", "title": "Data Steward, Claims"},
 "roles": [{"assignment_id": 18, "role": "data_steward", "role_label": "Data steward", "scope_kind": "subdomain", "scope_id": "sub:claims:claims-payment", "scope_label": "Claims › Claims Payment", "inherited": true}, ...],
 "areas": [{"kind": "area", "id": "sub:claims:claims-payment", "name": "Claims › Claims Payment", "level": "subdomain", "role": "data_steward", "role_label": "Data steward"}, ...],
 "flags": {"is_owner": false, "is_steward": true, "is_custodian": false, "is_ai_owner": false, "is_lead": false},
 "summary": "You are the data steward for Claims › Claims Payment and Claims › Appeals.",
 "datasets": [<dataset card, see /api/datasets>, ...],
 "todo": {"to_fill": 5, "suggestions": 5, "disagreements": 0, "rework": 0, "awaiting_my_approval": 0},
 "items": [{"tab": "fields", "row_id": "...", "column": "...", "state": "needs_you", "thing": {"kind": "dataset", "id": "...", "title": "Claim header", "technical_name": "clm_hdr"}, ...}, ...],
 "groups": [{"dataset": {"kind": "dataset", "id": "...", "title": "Claim header", "technical_name": "clm_hdr"}, "area": {...}, "status": "draft", "status_label": "Draft",
             "to_fill": 3, "suggestions": 2, "rework": 0, "awaiting_my_approval": 0, "first": {"tab": "about", "row_id": "about", "column": "retention"}}, ...],
 "ai_systems": [...], "show_organisation": false}
```

`items` stays the flat list; each item's `thing` now carries `title`. `groups` is the same work grouped per data set (`first` is where to jump to, null when nothing is waiting).

`show_organisation` is true for the governance lead (show the Organisation screen). `todo.awaiting_my_approval` is the count for an owner.

## Templates

### GET `/api/templates`

The single source for every record kind. Workbook tabs, the Excel file and progress are all generated from it.

```json
{"version": 1, "title": "What we capture, and the standards it comes from",
 "levels": {"always": "Always asked", "critical": "Asked for critical data", "optional": "Optional"},
 "suppliers": {"scan": "Read from the source", "assistant": "The assistant may suggest, a person confirms", "person": "Only a person can supply it"},
 "standards": [{"id": "ISO/IEC 11179-3", "name": "ISO/IEC 11179-3", "covers": "How a data element is described: ..."}, ...],
 "tabs": [{"key": "about", "label": "About this data", "kind": "dataset", "shape": "form", "can_add": false, "key_columns": ["business_name"]}, ...],
 "kinds": {"dataset": {"label": "Data set", "plural": "Data sets", "standards": ["DCAT 3", ...],
    "inputs": [{"key": "business_name", "label": "Business name", "help": "The name people use when ...", "required": "always", "supplier": "assistant",
                "standard": "DCAT 3: dcterms:title", "input": "text", "editable": true}, ...]}, "field": {...}, "code_value": {...}, "connection": {...},
           "term": {...}, "measure": {...}, "rule": {...}, "ai_system": {...}}}
```

`input` is one of `text`, `longtext`, `pick` (with `options`), `term_pick`, `person_pick`, `codelist_pick`, `readonly`. A column that is `editable: false` and is not a people role (owner, steward, custodian) is read from the source: when blank its cell is `empty`, never `needs_you`, and it does not count against progress. Tabs, in order: About this data (`about`, a form of one row), Fields (`fields`), Code lists (`codes`), Connections (`connections`), Measures (`measures`), Rules (`rules`), Used by (`used_by`). "Critical" means the data set's system is Tier 1.

## Data sets and the workbook

### GET `/api/datasets`

Filters: `person`, `mine=1` (only data sets this person looks after), `domain` (id or name), `subdomain` (id or name), `status`, `q` (text).

```json
{"datasets": [{"id": "warehouse-claims-warehouse:pa_req", "name": "Pa req", "kind": "table", "kind_label": "Table",
   "area": {"domain": "Claims", "subdomain": "Appeals", "ids": {"domain": "dom:claims", "subdomain": "sub:claims:appeals"}, "text": "Claims › Appeals"},
   "system": {"id": "SYS-0033", "name": "Claims Analytics Warehouse"}, "status": "not_started", "status_label": "Not started",
   "progress": {"filled": 54, "total": 113, "needs_you": 31, "suggested": 28, "pct": 48, "label": "54 of 113 required cells filled"},
   "needs_me": true, "can_edit": true, "can_approve": false,
   "steward": {"id": "p-priya-raman", "name": "Priya Raman"}, "owner": {"id": "p-marcus-bell", "name": "Marcus Bell"},
   "thing": {"kind": "dataset", "id": "warehouse-claims-warehouse:pa_req", "title": "Pa req"}}, ...],
 "count": 5, "person": {"id": "p-priya-raman", "name": "Priya Raman"}}
```

### GET `/api/datasets/{id}/workbook`

```json
{"dataset": {"id": "...:clm_hdr", "name": "Clm hdr", "kind": "table", "kind_label": "Table", "area": {...}, "critical": true, "system": {"id": "SYS-0033", "name": "..."}},
 "status": "not_started", "status_label": "Not started", "status_note": null, "submitted_by": null,
 "people": [{"role": "data_owner", "role_label": "Data owner", "id": "p-marcus-bell", "name": "Marcus Bell", "title": "..."}, ...],
 "can_edit": true, "can_approve": false, "needs_me": true,
 "progress": {"filled": 119, "total": 224, "needs_you": 34, "suggested": 71, "pct": 53, "label": "119 of 224 required cells filled"},
 "person": {"id": "p-priya-raman", "name": "Priya Raman"}, "denied_reason": null,
 "lookups": {"terms": [{"id": "term:adjusted-claim", "label": "Adjusted claim"}, ...], "people": [{"id": "p-ahmed-siddiqui", "name": "Ahmed Siddiqui"}, ...]},
 "tabs": [{"key": "fields", "label": "Fields", "shape": "rows", "can_add": false, "key_columns": ["technical_name"],
   "progress": {"filled": 39, "total": 80, "pct": 49, "needs_you": 24, "suggested": 17, "label": "39 of 80 required cells filled"},
   "columns": [{"key": "technical_name", "label": "Technical name", "help": "How the field is named in the system. ...", "required": true, "required_level": "always", "supplier": "scan", "editable": false, "input": "readonly"},
               {"key": "business_name", "label": "Business name", "help": "...", "required": true, "required_level": "always", "supplier": "assistant", "editable": true, "input": "text"}, ...],
   "rows": [{"row_id": "warehouse-claims-warehouse:clm_hdr.svc_from_dt", "thing": {"kind": "field", "id": "warehouse-claims-warehouse:clm_hdr.svc_from_dt"},
      "cells": {"technical_name": {"value": "svc_from_dt", "state": "source", "why": "Read by the scan."},
                "business_name": {"value": "Claim service from date", "state": "suggested", "why": "Taken from the glossary term Claim service from date.", "link": {"kind": "term", "id": "term:claim-service-from-date"}},
                "meaning": {"value": "", "state": "needs_you", "link": {"kind": "term", "id": "term:claim-service-from-date"}}, ...},
      "review": {"status": "approved", "by": "Marcus Bell", "note": null}}, ...]}, ...]}
```

`review` appears on a row only once the owner approved or sent back that row. When the person cannot edit, `can_edit` is false, every column has `editable: false` and `denied_reason` holds the plain sentence, for example "This data set is looked after by Priya Raman (data steward). Ask them, or your governance lead, to add you." Owner, steward and custodian cells come from assignments; typing a person's name there sets a data-set-level override.

### PATCH `/api/datasets/{id}/workbook`

Body: `{"person", "changes": [{"tab", "row_id", "column", "value"}], "add_rows": [{"tab", "cells": {...}}], "delete_rows": [{"tab", "row_id"}]}`. Returns the whole workbook (same shape as GET). Editing a data set that was Approved or Ready sets it back to In progress. Pick lists reject other values (400, `bad_value`), read-only columns reject typing (400, `read_only`). A person who cannot edit gets 403:

```json
{"error": "This data set is looked after by Priya Raman (data steward). Ask them, or your governance lead, to add you.", "code": "not_yours"}
```

Typed meanings, units and links write through to the glossary and the connections, so approval later flows through the same path as before.

### POST `/api/datasets/{id}/accept-suggestions`

Body `{"person", "tab"?, "column"?, "row_ids"?}`. Confirms every suggested cell in scope. Returns the workbook plus `accepted` (count).

### POST `/api/datasets/{id}/suggest`

Body `{"person"}`. Asks the connected model for what the assistant may propose and that is still empty, in at most 3 calls (one for the data set itself, one for fields, one for code values): the data set's business name and "What it is", each field's business name and meaning, and each code's meaning. Answers are stored as `suggested` cells with a `why`; a suggested business name is used as the title at once. Accepting a suggested code meaning writes it to the code value. "Also called" lives on terms, so it is suggested on the glossary sheet, not here. Returns the workbook plus `suggested_now`, `gaps_asked` (items sent), `suggested_by_tab` (`{about, fields, codes}`) and `model_calls`. 409 `model_required` ("Connect a model first to get suggestions for the gaps.") when no model is connected.

### POST `/api/datasets/{id}/submit`

Body `{"person"}`. Moves the data set to Ready for approval. 409 `needs_you` when required cells that this person can edit are still `needs_you`; the message names the first few:

```json
{"error": "18 required cells still need you (About this data: What it is; About this data: How often it changes; About...", "code": "needs_you"}
```

### POST `/api/datasets/{id}/review`

Owner only. Body `{"person", "action": "approve" | "rework", "note"?, "tab"?, "row_ids"?}`. `rework` needs a `note` and sets status Needs rework with `status_note`. `approve` with no `tab` approves the whole data set (status Approved; the terms, meanings and links behind it are approved through the existing review path, so publish and coverage see them); with `tab` or `row_ids` it approves only those and the data set stays Ready. Returns the workbook plus `review_result` (`approved_items`). Anyone else gets 403 `not_yours`: "Only the data owner can approve this data set (Marcus Bell)."

### GET `/api/approvals`

```json
{"awaiting": [<dataset card>, ...], "sent_back": [...], "approved_recently": [...], "waiting_on_owner": [...],
 "person": {"id": "p-marcus-bell", "name": "Marcus Bell"}, "can_approve": true}
```

Each `awaiting[]` card also has `tabs: [{"key": "fields", "label": "Fields", "rows": 12, "progress": {...}, "suggested": 0}]`, one entry per tab. `awaiting` is what this person, as owner, still has to approve. A steward sees `waiting_on_owner` and `sent_back`.

## Excel

### GET `/api/datasets/{id}/workbook.xlsx`

A real multi-sheet .xlsx (one sheet per tab, first row holds the column labels) with `Content-Disposition: attachment; filename="Pa req workbook.xlsx"`. Query `person`.

### POST `/api/datasets/{id}/workbook/preview?person=...`

Body is the raw .xlsx bytes (`Content-Type: application/octet-stream`). Rows are matched by their natural key (technical name, code, and so on), never by position. Nothing is saved.

```json
{"token": "415be6ebaf494fac",
 "changes": [{"tab": "about", "row": "about", "row_label": "Prior authorization request", "column": "retention", "column_label": "How long it is kept", "old": "", "new": "Seven years", "kind": "change", "line": 2}],
 "problems": ["Fields, row 9: no row matches new_col, so it was ignored."],
 "counts": {"changed_cells": 1, "new_rows": 0, "unchanged_cells": 140, "ignored_read_only": 0, "problems": 1},
 "can_edit": true, "denied_reason": null}
```

`kind` is `change` or `new_row`. 400 `bad_file` when the file is not a workbook. Edits to read-only columns are counted in `ignored_read_only`.

### POST `/api/datasets/{id}/workbook/apply`

Body `{"person", "token"}`. Applies the previewed changes once; the person must be allowed to edit. Returns the workbook plus `applied: {changed_cells, new_rows}`. A token is single use: a second call gives 404 `preview_expired` ("That preview has expired. Upload the file again.").

## Add data

### POST `/api/datasets/add`

Body `{"person", "subdomain_id", "system_id"}` to scan a listed system that has not been scanned, or `{"person", "subdomain_id", "filename", "content_base64"}` for a CSV with a header row (up to 6 MB). The person must be steward or owner of the subdomain, or the governance lead (403 otherwise). The new data set belongs to that subdomain and appears in its steward's work. Fields are pre-linked to glossary terms whose names match, as suggestions.

```json
{"dataset_id": "uploads-appeal-outcomes:appeal-outcomes", "dataset_ids": ["uploads-appeal-outcomes:appeal-outcomes"],
 "subdomain": {"id": "sub:claims:appeals", "name": "Appeals", "domain": "Claims"},
 "summary": "Read a file with 3 fields and 1 rows.", "lands_with": ["Priya Raman"]}
```

Errors: 409 `already_scanned` (add `"rescan": true` to scan again), 409 `not_connectable` ("... cannot be read directly yet. Upload a file of its data instead."), 400 `bad_file_type`, `bad_header`, `empty_file`; 404 for an unknown system or subdomain; 413 over 6 MB. Status 201 on success.

## Glossary

### GET `/api/glossary/tree`

```json
{"domains": [{"id": "dom:claims", "name": "Claims", "mine": true,
   "subdomains": [{"id": "sub:claims:claims-payment", "name": "Claims Payment", "counts": {"terms": 16, "measures": 4, "rules": 3, "code_lists": 5}, "mine": true,
                   "thing": {"kind": "area", "id": "sub:claims:claims-payment", "title": "Claims Payment"}}, ...],
   "thing": {"kind": "area", "id": "dom:claims", "title": "Claims"}}, ...],
 "unplaced": 6, "person": {"id": "p-priya-raman", "name": "Priya Raman"}}
```

The person's own domains come first.

### GET `/api/glossary/sheet?subdomain=<id>&type=term|measure|rule|codelist`

One sheet per subdomain and type, same cell shape as the workbook. Codelist rows have `field`, `code`, `meaning` and `still_in_use`. 404 for an unknown subdomain, 400 `bad_type`.

```json
{"subdomain": {"id": "sub:claims:claims-payment", "name": "Claims Payment", "domain": "Claims"}, "type": "term", "can_edit": true,
 "columns": [{"key": "name", "label": "Name", "help": "The name people use in meetings and reports.", "required": true, "required_level": "always", "supplier": "assistant", "editable": true, "input": "text"}, ...],
 "rows": [{"row_id": "term:claim", "thing": {"kind": "term", "id": "term:claim", "title": "Claim"},
   "cells": {"name": {"value": "Claim", "state": "suggested"}, "meaning": {"value": "A request for payment ...", "state": "source", "why": "Taken from ..."}, "owner": {"value": "...", "state": "confirmed"}, ...},
   "shared_with": null}, ...]}
```

### PATCH `/api/glossary/sheet`

Body `{"person", "subdomain", "type", "changes": [{"row_id", "column", "value"}], "add_rows": [{"cells": {...}}]}`. Returns the sheet. 403 when the person is not the steward or owner of that subdomain.

## One page per thing

### GET `/api/thing/{kind}/{id}`

One unified record for a data set, field, term, measure, rule, code list, system, AI system, or area. Optional `?person=`.

```json
{"kind": "term", "id": "term:claim", "title": "Claim", "kind_label": "Term",
 "area": {"domain": "Claims", "subdomain": "Claims Payment", "ids": {"domain": "dom:claims", "subdomain": "sub:claims:claims-payment"}},
 "people": [{"role": "data_owner", "role_label": "Data owner", "id": "p-marcus-bell", "name": "Marcus Bell", "title": "...", "inherited": true, "from": {"kind": "domain", "id": "dom:claims"}}, ...],
 "status": "draft", "status_label": "Draft",
 "fields": [{"key": "name", "label": "Name", "value": "Claim", "state": "suggested", "editable": true, "help": "The name people use in meetings and reports."},
            {"key": "meaning", "label": "Meaning", "value": "A request for payment ...", "state": "source", "editable": true, "help": "...", "why": "Taken from ..."}, ...],
 "connections": [{"group": "Stored in", "items": [{"kind": "dataset", "id": "warehouse-claims-warehouse:clm_hdr", "title": "Clm hdr", "kind_label": "Table", "in_words": "Claim is found in Clm hdr."}, ...]},
                 {"group": "Means", "items": [...]}, ...],
 "connection_count": 15, "missing": ["a steward"], "history": [], "can_edit": true}
```

`connections[].group` is one of "Stored in", "Means", "Worked out from", "Used by", "Governed by", and also "Connects to" and "Contains" where those apply. Data sets also carry `dataset_id` and `progress` (and open the workbook). `fields` is generated from the templates, so it matches the workbook columns. 404 when the thing does not exist, 400 for an unknown `kind`.

### PATCH `/api/thing/{kind}/{id}`

For `term`, `measure`, `rule` and `ai`. Body `{"person", "changes": {"<key>": "<value>"}}`. Returns the thing. 403 `not_yours` if the person cannot edit it. Other kinds are edited in the workbook.

### GET `/api/things?q=&kind=&person=`

Search for the map's "find a thing" picker. Matches every word of `q` against the title, technical name and area, across all kinds (or only `kind`). At most 20 results, exact and starts-with matches first. `total` is how many matched in all. 400 `bad_kind` for an unknown kind. Glossary headings (categories) are not returned.

```json
{"things": [{"kind": "codelist", "id": "cl:claims_warehouse.clm_hdr.clm_sts_cd", "title": "Claim status codes", "technical_name": "clm_sts_cd", "kind_label": "Code list",
             "area": {"domain": "Claims", "subdomain": "Claims Payment", "ids": {"domain": "dom:claims", "subdomain": "sub:claims:claims-payment"}, "text": "Claims › Claims Payment"}}, ...],
 "count": 20, "total": 180, "q": "claim"}
```

## Map

### GET `/api/map`

Query: `view` = `around` | `area` | `flow` | `agent` | `impact`, `kind` + `id` (the focus; omit for the person's own area), `depth` (default 2), `person`, `whole=1` (not just this person's area).

- `around`: what is near the focus, in six columns Systems, Data sets, Fields, Terms, Measures and rules, Reports and AI.
- `area`: Domains, Subdomains, Data sets, Terms, Measures and rules, AI systems. Nodes carry `progress` (percent).
- `flow`: from sources to what uses them, left to right.
- `agent`: an AI system and the data and rules it relies on.
- `impact`: what would be affected if the focus changed (right of the focus only).

```json
{"view": "flow", "focus": {"kind": "dataset", "id": "warehouse-claims-warehouse:clm_hdr"},
 "nodes": [{"key": "system:SYS-0033", "kind": "system", "id": "SYS-0033", "title": "Claims Analytics Warehouse", "kind_label": "System",
            "column": 0, "column_label": "Systems", "area": {"domain": "Claims", "subdomain": "Claims Data and Analytics"},
            "status": null, "status_label": null, "missing": 0, "unconfirmed": false}, ...],
 "edges": [{"from": "system:SYS-0033", "to": "dataset:warehouse-claims-warehouse:clm_hdr", "label": "Contains", "in_words": "Claims Analytics Warehouse holds Clm hdr."}, ...],
 "left_out": {"Fields": 21, "Terms": 33}, "columns": [{"column": 0, "label": "Systems", "count": 1, "left_out": 0}, ...],
 "scope": {"person": "p-priya-raman", "whole": false}, "truncated": true}
```

Each column shows at most 12 nodes; `left_out` says how many more there are (omitted when none). `truncated` is true when anything was left out. Every node resolves through `GET /api/thing/{kind}/{id}`, and every edge `from` and `to` is a node `key` in the same response. 404 when the focus does not exist, 400 for an unknown view.

## References added to existing responses

- `GET /api/ai?person=`: scoped to that person. The response adds `scope: {person: {id, name}, all, shown, total}`; each agent has `relation_to_me` (`owner` for AI systems they own, `uses_my_data` for agents that use data sets they look after) and `my_data` (data set `thing` refs, empty for owners). The governance lead sees every agent (`scope.all: true`, `relation_to_me: null`). Without `person` the response is unscoped and has no `scope`.

- `GET /api/ai`: each agent has `thing` (`{kind: "ai", id, title}`); each `tools[]` has `reads_thing` when what it reads is known; each `policies[]` has `thing`.
- `GET /api/impact`: each affected item has `thing`.
- `GET /api/questions`, `GET /api/evaluate/latest` and `POST /api/ask`: items that name a measure, rule, code list or data set carry `thing`. `GET /api/questions` items also have `knowledge_used: [{"label", "kind_label", "thing": {kind, id, title}}]` (what the verified answer relied on) and `could_help[].thing`.


## Business layer v2, round 3 (contract)

- **`qualifier` on data set references.** Wherever a data set title is returned (data set cards in `/api/datasets`, `/api/me` `datasets`, `groups[].dataset` and `items[].thing`, `/api/approvals`, `/api/thing/dataset/...`, map nodes, connection items, `/api/things` search results), the object also has `qualifier`: the plain name of the system the data set sits in, set only when another data set has the same title, otherwise `null`. Show it beside the title ("Plan, Enrollment Service"). Generic service shapes get a telling title where that is honest ("Error" from a service description is titled "Error response").
- **`GET /api/me` `empty_areas: [{"id", "label"}]`**: areas the person holds that contain no data sets.
- **Term links on fields.** A field's Glossary term cell is never `confirmed` or `source` for a link to a broad term that is really the data set's subject. Such a cell is `suggested` with a more specific term when one exists, otherwise `needs_you` with the broad term in `suggestion` and a `why` saying it is only the nearest match.
- **Glossary Excel.** `GET /api/glossary/sheet.xlsx?subdomain=&person=` (one sheet per type: Terms, Measures, Business rules, Code lists, the same columns as `GET /api/glossary/sheet`), `POST /api/glossary/sheet/preview?subdomain=&person=` (body: raw .xlsx bytes) returns `{token, changes, problems, counts, can_edit, denied_reason}`, `POST /api/glossary/sheet/apply` with body `{person, token}` saves. Same behaviour and permission rules as the data set workbook Excel.
- **One-at-a-time review, scoped by person.** `GET /api/concepts`, `GET /api/concepts/{id}`, `PATCH /api/concepts/{id}`, `POST /api/concepts/{id}/decision`, `POST /api/concepts/batch-approve`, `GET /api/issues`, `POST /api/issues/{id}/resolve` and `GET /api/decisions` accept `person=` (query or body). Lists are limited to that person's areas, the person is recorded as the actor, and a change outside their areas is refused with 403 `not_yours` and a plain sentence. Without `person` nothing changes.
- **`POST /api/presenter/unscan {source_id}`**: removes one scanned source's data sets that have no human-confirmed content, so adding them can be shown again. Refused with a plain message when confirmed content exists.
- **`GET /api/map`** adds `whole_available: true|false` (false when `whole=1` would return the same picture).

Details of the round 3 additions:

- A workbook cell may carry `suggestion: {"value", "link": {kind, id}}` when its state is `needs_you` and the nearest match is offered (Fields › Glossary term). Typing that value in the cell confirms it. A `suggested` Glossary term cell with a specific term can be accepted with `POST /api/datasets/{id}/accept-suggestions` (`tab=fields`, `column=glossary_term`), which links the specific term as the person's choice and lets go of the broad link.
- `POST /api/glossary/sheet/preview` change items: `{"type": "term|measure|rule", "sheet": "Terms", "row": "<concept id>|null", "row_label", "column", "column_label", "old", "new", "kind": "change|add", "line"}`. Rows match by their name (the first column; field and code for code lists), never by position. Code lists are read-only. 400 `bad_file` when the file is not a workbook, 400 `subdomain_required`. `POST /api/glossary/sheet/apply` returns the glossary sheet for the first type changed plus `applied: {changed_cells, new_rows, subdomain}`; 403 `not_yours` when the person does not look after the area; 404 `preview_expired` for a used or unknown token.
- Scoped review routes (all take `person=` as a query argument or in the body; an unknown person is 404 `not_found`): `GET /api/concepts` (only items in areas the person looks after), `GET /api/concepts/{id}` (read is not limited), `PATCH /api/concepts/{id}`, `POST /api/concepts/{id}/decision` (403 `not_yours`: "Only the steward of this area (Name) can change this. You can raise a disagreement instead."), `POST /api/concepts/batch-approve` (only items in the person's areas are considered), `GET /api/issues` (issues about items in their areas), `POST /api/issues/{id}/resolve` (403 `not_yours` outside their areas), `GET /api/decisions` (their own decisions and those about items in their areas). The acting person's name is recorded as the actor, whatever `actor` says. The governance lead sees and may change everything. Without `person` all of these behave as before.
- `POST /api/presenter/unscan` body `{"source_id"}` returns `{"source_id", "name", "removed": {"data_sets", "assets", "glossary_items"}}`. Errors: 404 `not_found`, 400 `source_required`, 409 `not_scanned`, 409 `has_confirmed_content` ("<Source> cannot be taken out, because people have typed or reviewed values in its workbooks."). Only draft glossary items made solely from that source are removed.
- `GET /api/map` `whole_available` is true only when no focus was given for the `around` or `area` view and the person has an area of their own (so `whole=1` would show something different).


## Same or different? (overlaps)

A case is one place where two or more items may be the same thing, or one name may stand for different things. Cases are found by evidence, never by names alone for kind 3. All routes take `person` (query or body; absent means the default person, who is Priya Raman unless changed).

### Shared words

- `kind`: `same_name` ("Same name, more than one meaning"), `same_measure` ("Same measure, more than one calculation"), `different_names` ("Different names, probably the same thing"). `kind_label` is that sentence.
- `reach`: `subdomain` (all candidates in one subdomain), `domain` (several subdomains of one domain), `company` (several domains). `reach_label` is plain words, for example "Within Claims › Claims Payment", "Across subdomains of Claims", "Across the company".
- `status`: `open` or `decided`. `sureness`: `strong`, `fair`, `weak` (always shown with `why`).
- Who decides: reach `subdomain` is the steward of that subdomain (the owner when it has no steward), `domain` the domain owner, `company` the governance lead. The governance lead may also decide any case. `decider` is `{id, name, role_label}`.
- `my_role`: `decider`, `involved` (the person looks after something a candidate lives in) or `none`.
- A candidate is `{thing: {kind, id, title, qualifier}, area_label}`. For a measure that is worked out in several places, candidates are the data sets, views or dashboards holding each calculation and the case has `subject` (the measure's thing ref).

### GET `/api/overlaps?person=&reach=&kind=&status=`

```json
{"cases": [{"id": "ov-3f9a1c0b27", "kind": "same_name", "kind_label": "Same name, more than one meaning", "reach": "company", "reach_label": "Across the company",
            "status": "open", "title": "\"Error response\" in two places", "why": "Both are called Error response but they sit in different services.", "sureness": "strong",
            "subject": null,
            "candidates": [{"thing": {"kind": "dataset", "id": "apis-eligibility-api-openapi:schema.Error", "title": "Error response", "qualifier": "Eligibility Verification API"}, "area_label": "Membership & Enrollment › Eligibility"}, ...],
            "decider": {"id": "p-nadia-kowalski", "name": "Nadia Kowalski", "role_label": "Governance lead"}, "my_role": "none", "views_count": 0,
            "outcome": null, "outcome_label": null}],
 "counts": {"open": 12, "mine_to_decide": 2, "mine_involved": 3, "by_kind": {"same_name": 3, "same_measure": 2, "different_names": 7}, "by_reach": {"subdomain": 4, "domain": 3, "company": 5}}}
```

Filters are optional and combine. Without `status` both open and decided cases are returned (open first). `counts` are for open cases and ignore the filters. `outcome` and `outcome_label` are set on decided cases ("They are the same, one kept", "Different, both kept", "One company definition with local versions", "Not related").

### GET `/api/overlaps/{id}?person=`

The case above plus:

```json
{"candidates": [{"thing": {...}, "area_label": "...", "meaning": "...", "calculation_words": "Members covered on the last day of each month ...",
                 "calculation_result": {"value": 15066, "unit": "members", "display": "15,066", "note": null},
                 "fields": [{"kind": "field", "id": "...", "title": "...", "qualifier": null}], "used_by": [{"kind": "ai", "id": "...", "title": "..."}],
                 "people": {"owner": {"id": "...", "name": "..."}, "steward": {"id": "...", "name": "..."}}, "also_called": ["..."]}],
 "difference": {"display": "15,066 vs 15,412 (346 apart)", "period_label": "April to June 2026", "explanation": "They use a different date: one goes by the paid date and the other by the service date."},
 "evidence": ["Both are worked out from enrl_spn.mbr_id and enrl_spn.term_dt.", "..."],
 "views": [{"person": {"id": "...", "name": "..."}, "note": "Finance means covered on the last day.", "at": "2026-11-13T10:00:00Z"}],
 "can_decide": false, "can_view": true,
 "decision": null,
 "effects": {"same": ["..."], "different": ["..."], "variants": ["..."], "unrelated": ["..."]},
 "assistant_view": null}
```

- `calculation_words` and `calculation_result` are present for measures. The calculation really runs through the read-only query runner on the warehouse. If it cannot be run, `calculation_result` is `{"value": null, "unit": null, "display": null, "note": "plain reason"}`. `value` is the latest figure (the last row's last number when the calculation returns a series).
- `difference` is present only for same-measure or different-names cases with at least two figures limited to the common period (see Like-for-like numbers below).
- `decision` once decided: `{outcome, outcome_label, by, at, note}`.
- `effects` lists, per outcome, plain sentences of what that outcome would change. `outcomes_allowed` lists which outcomes this case supports (data set cases do not support `variants`).
- `assistant_view`, when asked for: `{text, suggested_outcome, model, at, is_suggestion: true}`.
- 404 `not_found` for an unknown case.

### Fields added to cases (list and detail)

- `candidates[].same_as`: other candidates this one is recorded as the same thing as (from an earlier decision), as thing refs.
- `measure_title` on a candidate and `held_in` (thing ref of the data set, view or dashboard holding the calculation). `held_in_noun` is the plain word for what that is ("data set", "view", "dashboard"; absent when the holder title repeats the measure title), shown as "Average paid per claim, in the Finance dashboard".
- `where` and `state_word` on a candidate: used when two candidates would have the same title. Titles are then made apart with ", in <where>", and if still equal with " (confirmed)" or " (suggested, from Auto Ontology)". Titles never read "Medical loss ratio, in Finance medical loss ratio".
- `suggested_name` and `suggested_differs` (per candidate, on `different`/`variants` decisions): a proposed new name and a one-line "how it differs", so the decider only edits them.
- `difference.equal`: `true` when the limited figures are the same (then `display` says so and `explanation` is `null`).
- `calculation_result.period` and `difference.period_label`: see Like-for-like numbers.
- `history` and `can_reopen`: see the reopen route.

### Rules added in this round

- A measure group whose members have the same name but different calculations is a `same_measure` case (never `same_name`), also when one candidate was imported from an Ossie file.
- Wording: `why` reads "Both measures are called "X" but they are worked out differently." for two and "All N measures ..." for more.
- Folding narrower cases: when an open `same_measure` case with company or domain reach holds every candidate of an open narrower case for the same measure (and the narrower case has no views), the narrower case is removed and the wider one gets the evidence line "This also covers a narrower question about the same measure (N places), which was folded into this one." The fold is remembered (settings `overlaps_folded`, `overlaps_folded_issue:<id>`) so the old disagreement is not turned into a case again.

### POST `/api/overlaps/{id}/view`

Body `{person, note}`. Anyone involved or the decider (or the lead) adds their view. 403 `not_yours` with a plain sentence for anyone else, 400 `note_required` when the note is empty. Returns the case (same shape as the detail).

### POST `/api/overlaps/{id}/decide`

Body `{person, outcome: "same"|"different"|"variants"|"unrelated", keeper?: "<thing id>", names?: {"<thing id>": "new name"}, differs?: {"<thing id>": "how it differs"}, note}`.

- `same`: needs `keeper`. The keeper keeps its id. The others become also-called names of the keeper and everything that pointed at them (relations, field links, measures, AI records) points at the keeper. Merged items resolve through `GET /api/thing/{kind}/{id}` to the keeper and carry `merged_into: {kind, id, title}`. For data sets nothing is deleted: they are recorded as the same thing. For a measure worked out in several places, `keeper` is the data set holding the calculation to keep, and that calculation becomes the measure's calculation.
- `different`: needs `names` and `differs` for every candidate (400 `names_required` / `differs_required` with a plain sentence). Each item is renamed and keeps its own "how it differs" line.
- `variants`: one company-wide item (`keeper`, or the first candidate) with the other candidates as named local versions (`names` for each). Not available for data sets.
- `unrelated`: remembered, never raised again.
- Other `decide` errors: `keeper_required` (400, `same` on terms/measures/rules), `bad_keeper` (400, the keeper is not one of the candidates), `bad_outcome` (400), `outcome_not_allowed` (400, for example `variants` on data sets).
- `unrelated` changes nothing in the items (so nothing is set back to draft); it records the decision and remembers the pair. Every other outcome sets the affected items back to draft.
- Every outcome needs `note`, writes a decision record, sets the affected items back to draft (needing approval, so they leave the next release until approved) and closes any open disagreement issue it came from. 403 `not_yours` (plain sentence naming who decides) for anyone who is not the decider or the lead; 409 `already_decided`.
- Returns the case in detail shape, now `status: "decided"`.

### POST `/api/overlaps/{id}/reopen`

Body `{person, note}`. Only for a decided case, and only the decider or the governance lead (403 `not_yours` with a plain sentence naming who decides; 409 `not_decided`; 400 `note_required`). The case goes back to `status: "open"`. The earlier decision is kept: the detail shape has `history: [{outcome, outcome_label, by, at, note, reopened_by, reopened_at, reopened_note}]` (oldest first; `[]` when never reopened; kept across later decisions). Every item in the case (and its measure or term) that was approved goes back to draft, so it leaves the next release until approved again; a disagreement issue the case came from is opened again; a decision record is written. Merges and renames made by the earlier decision are not undone: decide again to change them. Returns the case in detail shape. The detail also carries `can_reopen` (boolean).

### POST `/api/overlaps/detect`

Body `{person}`. Re-runs detection (deterministic; cases already known, decided or dismissed are never duplicated or re-raised). Returns `{"found": 3, "new": 1, "counts": {...same as the list...}}`. Detection looks at: the same name (or a name another item is also called) on items in different places or twice in one place (`same_name`); measures with the same name or subject but a different calculation, grain, time basis or unit, plus the old disagreements (`same_measure`); and items with different names that share evidence: the same also-called name, the same calculation, the same underlying fields, very close meaning text or an earlier scan flag (`different_names`, never from names alone). Detection also runs after drafting, on the first start of an existing store, and on demand, and the old `conflict` issues become cases the first time (idempotent, existing stores included; resolved conflicts become decided cases).

### Like-for-like numbers (in `GET /api/overlaps/{id}`)

For `same_measure` and `different_names` cases every calculation is limited to ONE common period: the latest complete quarter present in the data for all the main tables (for example "April to June 2026"), as one total. Each candidate's `calculation_result` is `{value, unit, display, note, period}`: `period` is the period label when the figure was limited to it, otherwise `null` with a plain `note` saying why (for example it gives one figure per month, or is built in steps over many dates) and that it is not compared with the others. `difference` appears only when at least two candidates could be limited: `{display, period_label, explanation}`. `explanation` is one plain sentence on why the numbers differ (a different date, a different thing counted, or a different filter), or `null` when that cannot be told from the calculations. For other kinds `difference` is absent and `calculation_result.period` is `null`.

### POST `/api/overlaps/{id}/assistant-view`

Body `{person}`. Needs a connected model (409 `model_required` otherwise). Stores the assistant's view as a suggestion on the case (`assistant_view.is_suggestion: true`); it is never a decision. Returns the case.

### Added to other responses

- `GET /api/me`: `todo.overlaps_to_decide`, `todo.overlaps_involved`.
- `GET /api/thing/{kind}/{id}`: `overlaps: [{id, title, status, kind_label}]` (cases this item is a candidate in); an item merged away has `merged_into`.
- `GET /api/map` (views `around` and `agent`): extra edges `{from, to, label: "may be the same as", in_words, kind: "overlap", case_id}` between candidates of open cases that are both in the picture.
- `GET /api/questions` (on each question), `GET /api/evaluate/latest` (inside `with_context` and `without_context`, next to `knowledge_used`) and `POST /api/ask`: `open_cases: [{id, title}]`, always present, empty when the knowledge used includes no item that is a candidate in an open case.
- `GET /api/state`: `overlaps_open`.

## Ossie (Apache Ossie export and import)

Code: `studio/ossie.py` (standard library only) and the routes in `studio/server.py`. Tests: `tests/test_ossie.py`, fixtures in `tests/fixtures/ossie/` (each with its source URL in a comment).

**Spec version.** Apache Ossie (formerly Open Semantic Interchange), `0.3.0.dev0` on `main` of apache/ossie when this was built. The latest tagged release is `0.1.1`. We write `0.3.0.dev0`. We read `0.1.x`, `0.2.x` and `0.3.x` (the older layout, with a `semantic_model` list and `custom_extensions`, is read on a best-effort basis). A newer major version is refused with a plain sentence.

**Sources.**
- https://github.com/apache/ossie (spec in `spec.md` / `spec.yaml`, examples in `examples/`)
- https://github.com/apache/ossie/blob/main/examples/renamed_fields.yaml (verbatim fixture) and `examples/flights.yaml` (excerpt fixture)
- Auto Ontology v1.2.0 (read-only local copy `vendor/auto-ontology`, its converter package `apache-ossie-nvidia-auto-ontology` in the ossie-converters repo). I did not see a real Auto Ontology export, because the converter package was not available; the sample fixture is built from its code and tests and is labelled as not a real export.

**Field names relied on.** Root: `version`, `name`, `description`, `ai_context`, `datasets`, `relationships`, `metrics`, `nonportable_extensions`. Data set: `name`, `source`, `primary_key`, `unique_keys`, `description`, `ai_context`, `fields`, `metrics`. Field: `name`, `expression` (`sql` or `dialects`), `dimension`, `label`, `description`, `datatype`, `ai_context`. Relationship: `name`, `from`, `to`, `from_columns`, `to_columns` (from is the many side). Metric: `name`, `expression`, `description`. `ai_context` is a string or `{instructions, synonyms, examples}`. `nonportable_extensions` is a list of `{vendor_name, data}` (it replaced `custom_extensions`). Datatype values: String, Integer, Decimal, Float, Boolean, Date, Time, DateTime, DateTimeTz, Opaque.

**Where the spec and Auto Ontology differ.** Export follows the spec. Import also accepts Auto Ontology's variant: a flat document with `version: "0.2.0"`, snake_case names with the original name kept as a synonym in `ai_context`, descriptions folded over several lines, and its own `NVIDIA_AUTO_ONTOLOGY` extension (kept as data, otherwise ignored). A file in Auto Ontology's own native format (not an Ossie export) is refused with a sentence that says to export Ossie from it.

### What maps to what

| Context Studio | Ossie |
|---|---|
| Data set (a table) | `datasets[]`: `name` (technical name), `source` (`<source>.<table>`), `description` (what it is), `primary_key` |
| Field (a column) | `fields[]`: `name`, `expression.sql` (the column), `label` (business name), `description` (meaning), `datatype`, `dimension` |
| Connection (`joins_to`) | `relationships[]`: `from`, `to`, `from_columns`, `to_columns` |
| Measure (metric concept) | `metrics[]`: `name`, `description`, `expression.sql` (the calculation) |
| Owner, steward, area, status, glossary term, synonyms, unit, business name of a measure, whether the calculation is a full query or an expression, whether drafts are included | `nonportable_extensions` with `vendor_name: CONTEXT_STUDIO`, on the object they belong to (never invented core fields) |

Ossie has no place for: approval status, who owns or stewards something, glossary terms, areas, and our confidence and origin labels; they travel only in our vendor extension. Ossie things we do not use on import: field types (we do not store types as business facts), `dimension`, `unique_keys`, `ai_context.examples` and `instructions`, `ontology` and `ontology_mappings`, other vendors' extensions, per-dialect expressions other than the first. Import lists what it ignored in `ignored`.

Our measures' calculations are full SQL queries, not Ossie expressions; they are written as the metric's `expression.sql` and marked `calculation_form: full_query` in our extension.

### Export

`ossie.export_report(conn, scope=None, include_drafts=False)` returns `{text, filename, scope, counts: {datasets, fields, connections, measures}, left_out}`. `ossie.export_model(...)` returns just the YAML text. Scope: `None` or `"company"` (everything), `{"kind": "domain"|"subdomain"|"dataset", "id": ...}` or the string `"dataset:<id>"`. Approved content only by default (see below); with `include_drafts` the rest is included and marked `status: draft` in our extension. If nothing is approved the error `nothing_to_export` says so plainly. A scope that does not exist, or a dataset that is not a table, is refused with a sentence.

Approved only is never empty while approved things exist. It writes every approved measure and every confirmed or read-from-source value, plus the data sets and fields those need so the file is valid: an approved data set, a data set holding a confirmed name or description (on it or its fields), or a data set an approved measure is calculated from. A data set that is not approved is written with `status: draft` in our extension and only its confirmed and read-from-source values; unconfirmed suggestions are never written. When such data sets are in the file, its header comment (and the description) says: "Data sets that are not approved yet are included so the measures make sense, and are marked as drafts." `nothing_to_export` (400) only when nothing is approved or confirmed in the scope.

### Import

Everything lands as a suggestion with a plain origin label (`From Auto Ontology` when the file carries that vendor extension, otherwise `From an Ossie file`, or the caller's own label). Nothing is confirmed or approved, and no approved or confirmed value is changed. Matching is by technical name (data set and field). How it lands: text for an empty or unconfirmed field or data set cell becomes a suggested workbook cell with the origin shown; a connection becomes a draft connection; a measure becomes a new draft measure carrying the calculation. A measure with the same name but a different calculation never overwrites the approved one; it is added as a separate draft measure (id `metric:<slug>-2` and so on) that `studio/overlaps.py` detection finds as a case. The same calculation again is recognised as already there.

Preview item statuses: `suggest` (will be added), `same` (already there), `kept` (a confirmed or read-from-source value is kept), `alternative` (a suggestion is already there and is kept; the file's different text is stored beside it), `differs` (a different calculation, will be added beside yours), `new` (not in our scan; created only when `create_new` is true), `unmatched` (a field that is not in our scan), `ambiguous` (more than one match). Item ids: `dataset:<name>`, `dataset:<ds>.what_it_is`, `field:<ds>.<field>.label|meaning`, `connection:<name>`, `measure:<name>`. Data sets created with `create_new` have kind `ossie_import`, a location of the form `ossie-import/<id>`, are marked missing by scans (never scanned) and have no system or area.

Limits (in `ossie.LIMITS`): 5 MB file, nesting depth 32, 600,000 nodes, 400,000 characters per string, 2,000 data sets, 60,000 fields, 5,000 metrics, 5,000 relationships. The parser handles a YAML subset only: no anchors, aliases, merge keys, tags, complex keys, directives or more than one document; these are refused with a sentence, never guessed. No `eval`, no imports from the file, and no file path is ever read from the file.

### Routes

All take `person` (query or body; absent means the default person).

| Route | What it does |
|---|---|
| `GET /api/ossie/export?scope=company\|domain\|subdomain\|dataset&id=<id>&drafts=1` | Download, `Content-Type: application/yaml`, filename `meridian-company.ossie.yaml` or `meridian-<name>.ossie.yaml`. 400 `nothing_to_export` with a plain sentence when nothing is approved or confirmed (add `drafts=1` for drafts, marked as such). |
| `POST /api/ossie/import/preview` body `{text, source?: "auto_ontology"\|"other", create_new?}` | Writes nothing. Returns `{origin, model_name, items, ignored, will_apply, new_items, note, counts}`. `counts` is `{datasets, fields, text, connections, measures}`, each with `in_file`, `matched`/`known`, `new`, `not_matched` (measures also `differs`; text has `suggest`, `kept` and `alternatives`). |
| `POST /api/ossie/import/apply` body `{text, source?, subdomain_id, create_new?}` | Adds suggestions, then runs overlap detection. 201 with `{applied, result: {fields_and_text, alternatives, connections, measures, datasets_created}, affected_datasets: [{id, title}], new_cases: [{id, title, kind_label}], overlaps_found, area}`. |

Permissions. Export: the governance lead may take anything; anyone else only a domain, subdomain or data set they own or steward (403 `not_yours` otherwise, and the whole company is the lead's alone). Apply: only the steward or owner of the target area (`subdomain_id`) or the governance lead, the same rule as `POST /api/datasets/add` (403 `not_yours`; 400 `subdomain_required`). `subdomain_id` is required: with `create_new` the new data sets get that subdomain, so they have an owner and a steward and appear in that steward's work; without `create_new` it is still used to place new measures that no existing data set covers. A file over 10 MB is refused (`too_large`). Any `OssieError` is a 400 with a plain sentence and its `code`.

An imported suggestion shows its origin in the workbook cell detail: "From Auto Ontology. It is a suggestion until a person checks it." (or "From another tool"). An import never replaces an existing suggestion. If the cell already holds an unconfirmed suggestion with different text, that suggestion stays and the incoming text is stored beside it (`wb_cells.alts_json`, shown on the workbook cell as `alternatives: [{value, origin, same}]` while the cell is still a suggestion). The cell detail reads "Another suggestion, from Auto Ontology: ..." with a "Use this one" button, which confirms that text through the normal edit and clears the alternatives. If the text is the same, only the origin is added (`same: true`, no count). Importing the same file again adds nothing. A measure that differs from an approved one is added beside it as a draft and shows up in Same or different? as "Same measure, more than one calculation" with both candidates.

### Verified against the real spec

Fetched on 2026-11-13 from apache/ossie `main` (raw files, not the blog or a summary):
- https://raw.githubusercontent.com/apache/ossie/main/core-spec/spec.md
- https://raw.githubusercontent.com/apache/ossie/main/core-spec/spec.yaml
- https://raw.githubusercontent.com/apache/ossie/main/core-spec/ossie-schema.json (copy in `tests/fixtures/ossie/ossie-schema.json`)
- https://raw.githubusercontent.com/apache/ossie/main/examples/renamed_fields.yaml and `tpcds_semantic_model.yaml`
- file list from https://api.github.com/repos/apache/ossie/git/trees/main?recursive=1 (the spec lives in `core-spec/`, not at the repository root; the root paths are 404)

Checked: every exported field name against `spec.md`; and `tests/test_ossie.py::Export::test_05b_export_validates_against_the_spec_schema` validates real exports against the upstream JSON schema with `tests/jsonschema_lite.py` (a small standard-library validator; it also applies the rules the schema cannot say: unique names, one namespace per data set for fields and metrics, key columns that exist). The company export and a data set export from the sample data both validate.

Things to know, not fixed because the spec does not decide them:
- `label` is described as "Label for categorization". We use it for the business name of a field. No example in the spec uses `label`, so another tool may read it differently.
- Measures are written at the model root with a full SQL query as `expression` (we mark `calculation_form: full_query` in our extension). That is schema-valid, but the spec's metrics are expressions over data set fields, so another tool may not be able to run ours as it would its own.
- A relationship's `from` should be the many side. Our `joins_to` direction is not guaranteed many-to-one, so a connection can come out reversed.
- On `main` (0.3.0.dev0) an extension's `data` is an object (earlier versions used a JSON string) and `custom_extensions` is now `nonportable_extensions`; we write the new names and read both.
- Auto Ontology's real output was not available. The fixture is shaped after its documented converter and is not a real export.

`OssieError` carries a plain sentence (`str(e)`) and a `code`; routes should return it as a 400. `ossie.import_model(conn, text, person, origin, apply=False, ...)` is a single entry point that previews or applies.

## Joins and measure check

Code: `studio/joins.py` and `studio/measurecheck.py` (standard library only; routes and hooks below are wired). Tests: `tests/test_joins.py`, `tests/test_measurecheck.py` (no network; a fake judge is injected). Implements DESIGN section 10, points 2 and 3. Both modules create their own tables with `CREATE TABLE IF NOT EXISTS` on first use (`join_checks`, `measure_reference`, `measure_checks`, `measure_approvals`, `measure_approval_history`); `store.reset_all` clears them.

### Joins where the names differ (`joins.py`)

`joins.find(conn, judge="auto", sources_dir=None, apply=True)` returns a report: `{candidate_pairs, dropped_before_measuring, measured, passed_gate, dropped_by_measuring, closest_misses, judged, suggested, not_same, abstained, not_yet_judged, new_suggestions, model_connected, passed}`. `judge`: `"auto"` is the connected model (none connected means nothing is suggested), `None` is no model, or any function taking the evidence dict and returning `{verdict: same_key|not|unsure, reason}`. `apply=False` measures and judges but writes nothing (the judge cache is not written either).

Steps and thresholds (`joins.THRESHOLDS`):
1. Candidates, no model, no values read: scanned SQL database columns that are not masked, not decimal or date, with at least 20 different values; the "one" side has at least 98% different values among filled ones; the two fields are in different tables; the names share no word after abbreviation expansion (shared-word pairs belong to the first pass in `drafting/physical.py`); the "many" side is at most 50% empty; value ranges overlap. Pairs that already have any `joins_to` / `same_as_candidate` connection, in either direction and whatever its status, are skipped, so a rejected connection is never raised again. Name and meaning similarity is only used to order the list and is given to the model.
2. Measured gate on the real values (read-only): at least 90% of the different values on the many side are found on the one side (real keys are normally 95%+; 90% tolerates some orphan records and drops partial overlaps); at least 20 different values each side; and for whole-number keys the chance that a random whole number in the many side's range is on the one side must be at most 50% (otherwise two unbroken sequences 1..N overlap whatever they mean). On the real store this last rule removed 55 pairs such as claim number against prescription number, which all scored 100%.
3. Model judgement only for survivors, at most 40 pairs per run. Unsure, a bad answer, an exception or no model all mean abstain. "Not" and "same key" answers are cached in `join_checks` against the measured numbers, so the same evidence is not asked twice.
4. Survivors become draft connections (`joins_to` inside one system, `same_as_candidate` across systems, like the first pass), confidence at most 0.85, with `detail.found_by = "Found by matching values"`, `detail.how` = "Found by matching values: 9,812 of 9,840 different member number values in Claim header are found in Member (member number). The assistant read both fields and agrees: ...", plus the numbers, and an open `join_candidate` issue. They show in the Connections tab of both data sets (evidence cell and "N% of values match") as suggestions, and `review.relation_decision` / `resolve_issue` accept or reject them as today.

### Measure check (`measurecheck.py`)

- `run_check(conn, measure_id, db_path=None, save=True)` returns `{measure_id, status: matches|differs|cannot_check|fails, headline, details:[{against, period?, status, mine?, reference?, difference?, note?}], figure, fingerprint, needs_reason, checked_at}` and saves it. The reference is the figure recorded by `record_reference(conn, measure_id, value, actor, period_start?, period_end?, note?)` (or `spec.approved_figure`), and/or the same measure elsewhere (another measure with the same name; dashboard figures and saved calculations linked to it), both limited to the common period with `overlaps.latest_quarter` and `overlaps.restrict_sql` (called, not copied). Tolerance 0.5% (or 0.005 absolute). A result that is a list rather than one figure, or a calculation that cannot be limited to a period, is "cannot be checked" with the reason.
- `latest(conn, measure_id)` the saved result (with `stale: true` when the calculation changed since); `history(conn, measure_id)` earlier approvals; `approval_summary` both.
- `approval_gate(conn, measure_id, reason)` for the approval screen: `{allowed, needs_reason, status, message, result}`. `require_before_approval(conn, measure_id, reason)` raises `review.Problem(message, "check_needs_reason", 409)` when the check fails or differs and the reason is empty; a measure that cannot be checked passes and the message starts "This measure could not be checked: ...". `batch_ok(conn, measure_id)` is true only for `matches`.
- `record_approval(conn, measure_id, actor, reason)` stores the approved calculation's fingerprint. `sync_approvals(conn)` sends an approved measure whose normalised calculation (comments, spacing, letter case outside quotes, trailing semicolon ignored) no longer matches back to `draft`, keeps the old approval in `measure_approval_history`, records a `calculation_changed` decision, and returns the ids. An approved measure with no record gets its current calculation recorded (the first run is a baseline).
- Only read-only statements run: one SELECT or WITH, no ATTACH / PRAGMA / write words, `sqlrun.run_readonly` (read-only connection, deny-by-default authorizer), 200 rows, 5 seconds. Failures give a plain sentence, never SQL or error text.

### Wired in (what is in the app now)

Hooks, all in place: `review.decide` (approve: `require_before_approval` before, `record_approval` after, and the `calculation_changed` marker is cleared), `review.batch_approve` (`batch_ok`), `measurecheck.sync_and_reopen(conn, actor)` (= `sync_approvals` then a data set holding a changed measure goes from approved back to in progress) after `workbook.patch` (so also `apply`), `ossie.apply_import`, `overlaps.decide` and at server start (`boot.setup`), `joins.find(conn, apply=True)` at the end of `draft.run` (result key `joins_by_values`), `store.reset_all` clears the five tables. `boot.setup` also calls `measurecheck.load_reference_figures`, which records an expected figure from `sources/reference_figures.json` for a measure of the same name that has none.

The approval fingerprint is `measurecheck.calc_fingerprint(spec)`: the calculation's normalised SQL, plus the plain-words "how it is worked out" text when one is set. The workbook cannot edit the SQL, so changing those words is how a steward changes a calculation there; with no words set the fingerprint is exactly the SQL fingerprint.

`workbook.review_dataset`: a measure held back by `check_needs_reason` is counted in `review_result.left_for_reason` (and appears in `skipped` with `code: "check_needs_reason"`); the data set is then not marked approved. The Approvals screen asks for the written reason on that measure and approves it with `POST /api/datasets/{id}/review {action: "approve", tab: "measures", row_ids: [id], note: reason}`.

Workbook: `can_find` (steward, owner, custodian or the lead) shows the "Look for connections by matching values" button; deleting a row on the Connections tab rejects that connection (a later search does not bring it back). `GET /api/approvals` gives each waiting item a `measures` list (id, label, status, `check`, `reference`, `changed_since_approval`, `thing`).

### Routes (wired)

| Route | What it does |
|---|---|
| `POST /api/joins/find {person}` | lead, or steward/owner/custodian of any area; returns `{found_new, message, suggestions: [{relation_id, new, evidence, found_by}], model_connected, report}`; `message` is one plain sentence (also when nothing is found, and when no assistant is connected) |
| `GET /api/measures/{id}/check` | the saved check (a new one when none exists, the calculation changed, or an expected figure was recorded after it), expected figure, approval, `changed_since_approval`, `can_record` |
| `POST /api/measures/{id}/check {person}` | checks now (area steward or owner, or the lead) |
| `POST /api/measures/{id}/reference {person, value, period_start?, period_end?, note?}` | records the expected figure (`figure_required`, `period_incomplete` errors), records a decision, then checks |
| `GET /api/measures/{id}/approval-gate?reason=` | what the approval screen shows |
| existing `POST /api/datasets/{id}/review` and the concept approve route | a blocked measure comes back as a `Problem` (409 `check_needs_reason`) on the concept route; in data set review it lands in `skipped` and `left_for_reason` |

## Behaviour and wording fixes (Context Studio, November)

- `POST /api/datasets/{id}/review` (approve): `review_result.skipped[]` entries for a measure held by an open "Same or different?" case have `code: "conflict_open"`, a plain `why` and `case: {id, title}`. Those rows are not marked approved. `review_result.blocked` lists every skipped item that is not waiting for a reason; `left_for_reason` counts only the `check_needs_reason` ones. A client must not report success when `approved_items` is 0.
- `GET /api/approvals`: each `measures[]` entry has `open_case` (`{id, title, kind_label}` or `null`). While it is set the measure cannot be approved.
- `GET /api/thing/{kind}/{id}`:
  - `missing_items[]`: `{text, case, href}` for each entry of `missing` (`case` is `{id, title}` and `href` is `#/overlaps/<id>` when an open case is behind the gap, otherwise both `null`). `missing` is still a list of strings.
  - Measures: `how_worked_out` is the plain reading of the calculation unless a person wrote words; `conditions` uses plain dates ("1 April to 30 June 2026"); an approved measure with a reason has the field `approval_reason` ("Why it was approved") and `approval: {approved_by, approved_at, reason}`.
  - Owner and steward fields (terms, measures, rules): only people in the organisation are shown as owner or steward (state `confirmed`, `why` "Set once for the area and inherited here."). A name read from a source that is not one of the organisation's people is never the owner: it appears in `why` ("Named in the source: X"), or as the value with state `source` when nobody holds the role.
  - `history[]` entries include `reason`. A changed calculation on an approved measure adds "Calculation changed" and returns the measure to draft; this now also happens through `PATCH /api/thing`, `PATCH /api/concepts/{id}` and the glossary sheet routes.
- `GET /api/measures/{id}/check`: "the approved figure" is now "the expected figure" everywhere. `reference.period_text` is the period in plain words ("April to June 2026"); stored results are re-worded on read. The workbook shows "99.5% of values match" and never rounds up to 100% unless every value matches.
- `GET /api/overlaps/{id}` (decided cases): `reopen_effects: {will_restore[], cannot_restore[], note}` says before reopening what goes back (earlier names, wording, calculations still equal to what the decision set) and what stays (merges). `history[]` entries gain `restored[]` and `not_undone[]`. A raw snapshot is never returned.
- `POST /api/overlaps/{id}/reopen`: puts back what the decision changed (only fields nobody has edited since) and re-checks affected measures.
- `GET /api/overlaps` things: a dashboard tile is labelled "dashboard figure on <dashboard>"; a measure merged away is no longer listed as a use of the keeper.
- `POST /api/datasets/add` returns `overlaps_found` (same-or-different detection runs after a data set is added).
- Ossie export: measure `owner`/`steward` follow the owner rule above; a name only found in a source is exported as `owner_named_in_source` / `steward_named_in_source`.
