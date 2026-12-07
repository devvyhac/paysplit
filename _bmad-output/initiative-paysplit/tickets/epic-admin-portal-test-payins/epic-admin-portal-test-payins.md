---
type: epic
title: "E06: Admin Portal & Test Pay-Ins"
parent: initiative-paysplit
covers:
  - CAP-6
okrs:
  - OKR-3
  - OKR-4
  - OKR-5
invariants:
  - INV-8
  - INV-13
  - INV-14
sources:
  - _bmad-output/initiative-paysplit/initiative-paysplit.md
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
companions:
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
after:
  - epic-identity-onboarding-kyc
  - epic-salary-collection-ledger
  - epic-split-execution-disbursements
  - epic-visibility-statements-notifications
refined: true
risk: medium
---

# E06: Admin Portal & Test Pay-Ins

## Description

Delivers role-gated `/admin/*` inspection endpoints (overview, users, salary payments, reconciliation, audit logs), admin-initiated sandbox test pay-ins (`admin_pay_in_runs` -> `simulate_pay_in()`), curated OpenAPI + Postman/curl collection, README, tool-choice writeup, free-tier deployment, and 3–5 minute E2E demo (absorbing Master Spec `E10` and `E13`).

## Outcome

Seeded admins inspect platform state and trigger sandbox test pay-ins through the real webhook/split pipeline, and the entire API ships live with judge-ready documentation and demo (`OKR-3`, `OKR-4`, `OKR-5`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-3 | P0 + P1 backend capabilities live against real sandboxes | Greenfield | 100% of P0 flows live on free-tier URL | 100% of P0 + P1 flows live with demo & OpenAPI | P0 + P1 + P2 stretch live with observability | Live URL + 3–5 min demo | S1, S2 |
| OKR-4 | Backend security & KYC gating enforcement | Greenfield | Customer tokens get `403` on `/admin/*` | Audit logs on all admin actions, masked PII | Zero high-severity findings | Route-enumeration & RBAC tests | S1 |
| OKR-5 | API usability & assessment documentation completeness | Greenfield | Live OpenAPI + README + tool-choice writeup | Curated OpenAPI + Postman/curl collection | Client teams integrate without questions | Judge review & interview | S2 |

## Invariants

- **INV-8 — Backend KYC gating:** WHILE a user's KYC status is not `approved`, PaySplit shall block rule activation, split execution, external transfers, and Wallet-to-salary movements on the backend.
- **INV-13 — Real sandbox integrations:** PaySplit shall integrate real provider sandboxes behind vendor-agnostic ports while keeping the core split engine and ledger free of provider SDK imports.
- **INV-14 — Secrets and PII protection:** PaySplit shall encrypt sensitive identifiers (`BVN`, `NIN`, account numbers) at rest, mask them in API responses, and omit secrets and PII from logs.

## Requirements

- **E06-REQ-01 — Admin RBAC & audit:** WHEN a seeded admin calls `/admin/*`, `require_admin` shall authorize access, reject customer tokens with `403`, and audit every admin action.
- **E06-REQ-02 — Admin inspection & reconciliation:** WHEN an admin queries `/admin/overview`, `/users`, `/salary-payments`, `/reconciliation`, or `/audit-logs`, `admin` shall return masked platform metrics and mismatches.
- **E06-REQ-03 — Admin test pay-in:** WHEN an admin triggers `POST /admin/pay-ins` for a KYC-approved user, `admin` shall invoke `simulate_pay_in()` via the real webhook pipeline and record `admin_pay_in_runs`.
- **E06-REQ-04 — Curated API docs & writeup:** PaySplit shall ship curated `openapi.json`, Postman/curl collection, `README.md`, and tool-choice writeup covering every architecture and sandbox decision.
- **E06-REQ-05 — Free-tier deployment:** PaySplit shall deploy API, worker, and Neon PostgreSQL on Render with migrations applied and live provider webhook URLs configured.
- **E06-REQ-06 (OKR-3, OKR-4, OKR-5) — Live E2E demo:** WHEN the live deployed API runs the 3–5 minute E2E demo, all P0+P1 flows, duplicate webhook no-op, and reconciliation shall pass.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Admin RBAC (`require_admin`), overview/user/salary/reconciliation inspection & admin test pay-in | E06-REQ-01, E06-REQ-02, E06-REQ-03 | INV-8, INV-13, INV-14 | OKR-3, OKR-4 |
| **S2** | Curated OpenAPI, Postman/curl collection, README, tool-choice writeup, Render/Neon deploy & demo | E06-REQ-04, E06-REQ-05, E06-REQ-06 | INV-13 | OKR-3, OKR-5 |

## Done when

- Route-enumeration tests confirm customer tokens receive `403` on every `/admin/*` route, and admin test pay-ins flow through `POST /webhooks/payments` as `admin_test` (`OKR-3`, `OKR-4`).
- Public Render URL + Neon DB + worker run live with curated `openapi.json`, Postman/curl collection, `README.md`, tool-choice writeup, and 3–5 min E2E demo (`OKR-3`, `OKR-5`).

## Boundaries

- Non-goal: Admin profile self-service (`E10-S7`, P2) unless time remains.
- Touch point: `Render`, `Neon`, `Sentry` — production free-tier hosting and error tracking; finalized in this epic.

## References

- parent — _bmad-output/initiative-paysplit/initiative-paysplit.md, section Capabilities
- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Epic map (E06)
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Structural seed and operations & Contract index
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E10, E13)
