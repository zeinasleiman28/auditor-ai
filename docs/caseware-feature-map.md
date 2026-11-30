# Caseware feature map (30 Nov 2026)

What Caseware's cloud product does, read from its public pages on 30 Nov 2026, beside what
this program does today. It feeds `docs/plan.md`; it does not change the plan's order by
itself. The "Auditor AI today" column was checked in this folder on 30 Nov (branch
`feat/import-reads-the-file`). Every Caseware line is written in our own words from a public
page listed under "Sources".

## Read this first: what may be taken from Caseware

Caseware's customer agreement (Master Product and Services Agreement, section 2.5) says a
customer may not use the product to build a rival product (xi), may not copy it or make
works derived from it (x), may not frame or mirror any part of it in another product (xii),
and may not use the "Caseware" name without written approval (16.1 vii). The agreement binds
a customer, a pilot programme included (2.4). It does not mention demos by name; the terms of
a trial were not checked.

What that means for this project. This is a reading of the agreement, not legal advice.

- **Take:** what the work is (import, adjust, group, state, review, sign, lock, roll
  forward). These steps come from the audit itself (ISA, IFRS) and from how the firm works.
- **Take from public pages only:** which functions exist. Not from a demo account, a trial,
  or the firm's own licensed copy.
- **Do not take:** Caseware's screens copied element for element, its wording, its template
  and checklist text, its product and agent names ("Verity", "DAS", "Sherlock"), its logo.
- **Do not say** "Caseware clone" or "replica" in the product, the poster, or a sale.
- Before a second firm pays for it: one hour with a lawyer on this section.

`docs/plan.md` step 2 ("The screens follow Caseware", from screenshots) is the step this
touches. See "Changes proposed to the plan" below.

## The map

| Area | What Caseware does | Auditor AI today | Missing | Plan step |
|---|---|---|---|---|
| Firm, client, engagement | Firm space, client entities, one engagement per client and period, engagement types (audit, review, compilation) | Home, client, engagement, trial balance inside it (ADR 0013) | Several engagements open at once; more than one engagement type | none |
| Import | CSV or Excel upload; the user assigns the file's columns to fields; option to include zero-balance accounts; re-import; direct import from accounting packages (QuickBooks Online, Xero); desktop reads .xls | Reads the worksheet, columns, period and currency by itself and proves them (plan step 1); .xlsx and .xls | Imports from accounting packages | none |
| Trial balance view | Accounts tab and Financial Groups tab; several grouping structures; customisable columns | Accounts mapped to statement lines; mappings saved per client | A groups view the accountant can open; lead schedules | 7 |
| Adjustments | Adjusting entries posted to the trial balance; sign-off of the trial balance and adjustments; export of adjustments | None; an adjustment means a new export | All of it | 5 |
| Financial statements | Built from the trial balance inside the engagement; notes from a library; note references; tables with calculations; prior-year columns; export to Word; print options and watermark | Statements built and tied to the trial balance; Excel export | Notes and disclosures; Word export; print layout | **not in the plan** |
| Checks before sign-off | Checks for statement accuracy, disclosure completeness and internal consistency | Gates: trial balance balances, every account mapped, mappings final, statements tie to the trial balance, balance sheet balances | Disclosure completeness | 8 |
| Review and sign-off | Sign-off roles and schemes per document; review tools that show changes, open items and higher-risk areas; issues and review notes with owners; audit trail | One sign-off; "Prepared by" is typed | Roles; issues and review notes; a record of who changed what | 6 (roles only) |
| Working papers | Documents page; checklists; procedures generated from the assessed risks; evidence linked to the procedure | None | All of it | 7 |
| Client requests | Requests sent to the client, answers and files returned into the engagement, an agent that checks the answers | None | All of it | **not in the plan** |
| Planning | Materiality form; risk assessment; trial balance variance analysis against thresholds; analytics tests; sampling | None | All of it | 8 (risk only) |
| Close | Lockdown, archive with a reference copy, carry forward to next year | Signed period saved as one engagement file; "Start next period" | Lockdown date rules | none |
| Groups of companies | Consolidation, dimensions, non-annual periods | None | All of it | none (not needed now) |
| AI | One assistant across the engagement, with agents per phase: disclosure checklist, document reading into working papers, risk suggestions, whole-engagement review, client-answer validation, an Excel add-in. Each suggestion carries a citation and is accepted, edited or overridden by the auditor | Coordinator, mapping agent, grounded answers about figures; evaluation harness | Review, risk and disclosure agents; document reading | 8 |
| Firm level | Practice dashboards, quality management, time and billing | None | All of it | none (not needed now) |
| Access and security | Access by role; data kept apart per engagement; SOC 2 Type II and ISO 27001 stated | Files on the firm's computer; network guard; threat model | Sign-in | 6 |

## Where this program is already ahead

- **The import.** Caseware's help page for CSV and Excel import has the user assign the
  columns. Plan step 1 reads and proves them. This is the first thing to show a firm.
- **The firm keeps its files.** The platform on these pages is a cloud service (Caseware
  also still sells the desktop Working Papers).

## Changes proposed to the plan (need Zeina's yes)

1. **Step 2, reworded.** "The screens follow the same order of work as the firm's audit
   file: home, client, engagement, data, adjustments, statements, sign-off. Our own layout,
   wording and names." No screenshots of Caseware as the build target.
2. **New step after 5: notes to the statements and Word export.** The firm cannot issue
   statements without notes, and its report template is a Word document. Statements are the
   product; this is the largest gap in the map.
3. **Step 6 widened:** roles, plus issues and review notes with an owner and a status, plus
   a change record. One feature set; all three need to know who is signed in.
4. **New small step before 8: materiality and trial balance variance analysis.** Arithmetic,
   no model. The risk agent in step 8 needs both as inputs.
5. **Client requests:** after step 8. It needs sign-in and documents first.
6. **Step 8 rule:** every agent suggestion names the row or document it rests on, and is
   accepted, edited or overridden. Same rule as "prove it, do it, show it".

## Sources

- https://www.caseware.com/legal/master-product-and-services-agreement
- https://www.caseware.com/platform-overview
- https://www.caseware.com/capabilities/confident-completion
- https://www.caseware.com/capabilities/clear-engagement-control
- https://www.caseware.com/capabilities/streamlined-fieldwork
- https://prd-webflow.caseware.com/capabilities/informed-planning
- https://prd-webflow.caseware.com/platform/ai
- https://www.caseware.com/news/caseware-launches-verity-to-bring-workflow-native-ai-agents-directly-into-assurance-engagements
- https://www.caseware.com/docs/en/cloud/caseware-cloud/explore/what-s-new/whats-new-cloud-engagements
- https://www.caseware.com/docs/en/cloud/caseware-cloud/engagement-management/data-import/import-the-trial-balance-from-a-csv-or-excel-file
- https://www.caseware.com/docs/en/desktop/audit-desktop/user/t-using-the-import-feature
