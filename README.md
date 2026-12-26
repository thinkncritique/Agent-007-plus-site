# Agent-007-plus

Agent 007+ (Team D) sets up a new warehouse in SAP Logistics Management (LGM) from the files a
warehouse manager already has, plus SAP S/4HANA data when available. It builds one warehouse
model in which every value says where it came from, asks only for what is missing, checks
everything before loading, and hands a readiness report to a consultant.

## Status: milestone 3 – the whole route, up to the consultant's sign-off

### Milestone 3 (new)

From an approved blueprint to a signed readiness report. One run folder per warehouse; every
command rebuilds the model from the same inputs, so an approval or a signature only counts for
the version it was given for.

| Diagram step | Command | What happens |
|---|---|---|
| 1–3, doors one and two | `plan` | model + S/4HANA, blueprint completed (goods receipt and packing places, packing station, fixed shelves, stock upload in pieces, express cut-off), check catalogue C01–C14, one-page preview |
| door three | `approve --by Anna` | only when nothing is red and every check passes; bound to the version |
| 6 | `export` | `import/`: 01 organisational model, 03 storage bins, 05 fixed bins, 06 stock upload, plus the load plan and the manual entry list (storage areas, packing station, cut-off rule) |
| 7 | `verify --exports FOLDER` | reads LGM's own exports and compares them with the blueprint, step by step; a mismatch blocks the following steps |
| 8 | `verify` (smoke test), `confirm liveSmoke` | S1 test delivery put away to its fixed shelf with the right temperature, S2 every product has a putaway shelf, S3/S4 express before / after the cut-off, S5 stock in LGM = S/4HANA; plus a live checklist a person runs in LGM and confirms |
| 8 | `report`, `signoff --by Conrad` | readiness report with gates, planned vs. found, checks, the yellow lines to check, smoke test; sign-off only when every gate is green |
| arrow back | (with `signoff`) | `site_template.json`: areas, shelf weights, packing station and cut-off of this go-live, used as `--template` for the next warehouse |

```bash
python -m agent007 demo runs/weber        # the whole mission on the sample data, LGM simulated
# or step by step:
python -m agent007 plan runs/weber "Tenant Data Inventory Templates/Claude Simulated Files/Inventory_split_location.xlsx" \
    --chat samples/chat_answers_weber_round4.json --s4 "SAP S4 Hana Templates/Claude Simulated"
python -m agent007 approve runs/weber --by "Anna"
python -m agent007 export runs/weber
python -m agent007 simulate-lgm runs/weber            # demo only; with a real LGM, export the lists there
python -m agent007 verify runs/weber
python -m agent007 confirm runs/weber step7 --by "Warehouse team"
python -m agent007 confirm runs/weber liveSmoke --by "Warehouse team"
python -m agent007 signoff runs/weber --by "Consultant Conrad"
```

The page uses the SAP Fiori Horizon look (shell bar with the SAP logo in `assets/sap-logo.png`, font 72 from SAP's theming package with Arial as fallback). It is a student project, not an SAP product, and says so in the page header.

The web page opens on a **Demo** tab: the Weber Beverages mission in 13 steps, from Anna's files to
Conrad's signature – only click *Next* (or press →). Every step runs the real code (`agent007/demo_steps.py`)
with a simulated LGM. The tab *Try your own files* has the same route as buttons (section 4, go-live).

**What is real and what is simulated.** Agent 007+ never writes to LGM (no setup API; the
playground is shared). The import files and the export reader follow the formats seen in the LGM
playground. *Simulated*: the LGM exports after the import (`simulate-lgm`, labelled SIMULATED)
and, in the demo, the confirmations of the cut-off rule and the live test. Nothing has been
imported into a real LGM yet. VERIFY before a real go-live: the stock upload template (not
downloadable in the playground), the exact template column texts, the storage-area ID length, and
which processing rule holds an express cut-off.

The smoke test already earned its place: in the first demo run it found that a recount answer
(WA-151: 200 pieces, not 210) had not reached the stock upload file. Fixed in `blueprint.py`.

### Milestone 2

LGM gets products, units and batches from SAP S/4HANA by replication; they are display-only in LGM.
So Agent 007+ now reads the same S/4HANA data before the setup (read only) and merges it in:

- **Reads S/4HANA** through the standard APIs `API_PRODUCT_SRV` (products with descriptions, units,
  plants, storage data) and `API_MATERIAL_STOCK_SRV` (stock). `agent007/s4.py` has a mock source
  (OData JSON files) and a real-system source (HTTP GET only, **not yet tested against a real system**).
- **Matches products** by product number or by the old item number (`ProductOldID`). A match by name
  only is marked *assumed*; a product with the same stock in pieces is *suggested*, never applied.
- **Fills gaps** from S/4HANA: pieces per crate, weights, chilled storage, best-before tracking,
  plant name, storage location. Each value says it came from S/4HANA.
- **Finds conflicts** where a customer file and S/4HANA disagree. Both values are kept, nothing is
  calculated from an undecided value, and the question says where a correction belongs
  (a wrong S/4HANA value has to be fixed in S/4HANA, because LGM shows S/4HANA's value).
- **Cross-checks**: product maintained for the plant; stock in the files vs. stock in S/4HANA
  (with a hint when a pieces-per-crate value explains the difference); a chilled product on a
  shelf in an ambient area ("Make A-03-07 part of the chilled area?").
- **Answer rounds**: the customer's answers go into the chat JSON as `decisions` and the model is
  rebuilt. Answers can set values, move a shelf to another area, or leave a product out. After
  `maxCustomerRounds` (template, default 3), open questions are handed to the consultant.

Example (the "Split columns" sample):

| Round | Open questions | What happened |
|---|---|---|
| 1 | 15 (3 conflicts) | 20 vs 24 pieces per crate for CC-500, stock 210 vs 200 for WA-151, CC-510 (kept chilled in S/4HANA) on an ambient shelf, fresh milk not set up for plant 1010, empties not in S/4HANA |
| 2 | 3 | answers applied; CC-500 is sold chilled (Anna's answer), so its shelf A-03-07 is the next question |
| 3 | 1, to the consultant | only "fresh milk not maintained for plant 1010" is left: a change in S/4HANA |

Answer format (see `samples/chat_answers_weber_round2.json`):

```json
{"round": 2, "decisions": [
  {"about": "product CC-500", "field": "piecesPerPackingUnit", "value": 20},
  {"about": "stock CC-510@A-03-08", "field": "temperatureCheck", "value": "CHILL"},
  {"about": "product EMP-01", "field": "include", "value": "leave out"}]}
```

To check before a real system is used (VERIFY): the temperature condition codes (`02` = chilled is
the mock's setting; in S/4HANA they are customer settings), the plant data (the mock uses a
simplified shape), and the field names of the expanded API entities.

### Milestone 1

What works:

- Reads `.xlsx` and `.csv` files in English or German (e.g. *Regal / Ebene / Fach*, *Menge*, *MHD*).
- Understands many ways of writing a shelf place: `Aisle A, Shelf 3, Slot 7`, `A3/8`, `B-2-4`,
  `Regal C - Ebene 1 - Fach 3`, typos like `Aisel`, `Kühlraum K1, Fach 2`, `Floor area E`.
- Handles German numbers and dates (`9,0`, `20.12.2026`), units typed into quantities
  (`6 Kisten`) and lost leading zeros (slot `7` → `07`).
- Maps unit words to ISO codes (`Kiste`, `Kasten`, `crate`, `CRT` → `CR`), as LGM does.
- Builds bins with the LGM structure (aisle / stack / level; the customer's *slot* is LGM's *stack*)
  and LGM's bin-name rule (A–Z, 0–9, `-`, `_`, max. 40 characters).
- Labels every value with its source and a status: **ok**, **assumed** (template or rule),
  **missing**. Missing and assumed values become open questions; nothing is guessed silently.

Later milestones added S/4HANA (2) and the route to the sign-off (3).

## Run it

Command line (only needs `openpyxl`):

```bash
python -m agent007 build "Tenant Data Inventory Templates/Claude Simulated Files/Lagerbestand_DE.xlsx" \
    --chat samples/chat_answers_weber.json --out model.json

# milestone 2: with S/4HANA (mock) data, then with the customer's answers (rounds 2 and 3)
python -m agent007 build "Tenant Data Inventory Templates/Claude Simulated Files/Inventory_split_location.xlsx" \
    --chat samples/chat_answers_weber_round2.json --s4 "SAP S4 Hana Templates/Claude Simulated"
```

A real S/4HANA system: `--s4 https://<host> --s4-user <user>` with the password in the
environment variable `S4_PASSWORD` (read only, untested).

Web page (needs internet once for the install):

```bash
pip install -r requirements.txt
uvicorn agent007.api:app --reload
# open http://127.0.0.1:8000, choose a file, paste samples/chat_answers_weber.json, click "Build model"
```

Tests:

```bash
python -m pytest -q
```

## Layout

| Path | What it is |
|---|---|
| `agent007/ingest.py` | Reads files, maps English/German column names, parses numbers and dates |
| `agent007/locations.py` | Turns written shelf places into aisle / level / slot and bin names |
| `agent007/units.py` | Unit words → ISO codes (internal / commercial / ISO, as in LGM) |
| `agent007/model.py` | The warehouse model: every value has value, source, status, note |
| `agent007/builder.py` | Builds the model from files, a template and chat answers; creates open questions |
| `agent007/s4.py` | Reads SAP S/4HANA: mock OData files or a real system (read only) |
| `agent007/reconcile.py` | Milestone 2: matching, filling from S/4HANA, conflicts, cross-checks, answers |
| `agent007/blueprint.py` | Milestone 3: completes the blueprint for LGM; version fingerprint |
| `agent007/checks.py` | Milestone 3: doors one and two, check catalogue |
| `agent007/preview.py` | Milestone 3: the one-page preview for the client |
| `agent007/lgm_files.py` | Milestone 3: import files, load plan, export reader, comparison, simulated LGM |
| `agent007/smoke.py` | Milestone 3: smoke test and live checklist |
| `agent007/report.py` | Milestone 3: readiness report and sign-off gates |
| `agent007/pipeline.py` | Milestone 3: run folder and the commands |
| `agent007/templates/` | Warehouse-type templates (defaults are always marked *assumed*) |
| `agent007/api.py`, `agent007/static/` | FastAPI app and a one-page UI |
| `samples/chat_answers_weber.json` | Example chat answers for the Weber Beverages test data (round 1) |
| `samples/chat_answers_weber_round2.json` … `round4.json` | The customer's answers (rounds 2, 3) and the consultant's decision (round 4) |
| `tests/` | Milestone 1 (files), 2 (S/4HANA, conflicts, rounds), 3 (route to the sign-off): 61 tests |
| `Playground Templates/` | Templates and screenshots downloaded from the LGM playground |
| `SAP S4 Hana Templates/`, `Tenant Data Inventory Templates/` | Test data |
