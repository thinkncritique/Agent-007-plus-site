# Agent-007-plus

Agent 007+ (Team D) sets up a new warehouse in SAP Logistics Management (LGM) from the files a
warehouse manager already has, plus SAP S/4HANA data when available. It builds one warehouse
model in which every value says where it came from, asks only for what is missing, checks
everything before loading, and hands a readiness report to a consultant.

## Status: milestone 1 – customer files → warehouse model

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

Not yet (later milestones): S/4HANA data and conflicts, the full check catalogue, preview and
approval, LGM import files, export comparison, smoke test, readiness report.

## Try it online

Open the GitHub Pages site of this repository, pick a sample file and click *Build model*.
Everything runs in your browser; no file is uploaded anywhere.

## Run it locally

Command line (only needs `openpyxl`):

```bash
python -m agent007 build "Tenant Data Inventory Templates/Claude Simulated Files/Lagerbestand_DE.xlsx" \
    --chat samples/chat_answers_weber.json --out model.json
```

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
| `agent007/templates/` | Warehouse-type templates (defaults are always marked *assumed*) |
| `agent007/api.py`, `agent007/static/` | FastAPI app and a one-page UI |
| `samples/chat_answers_weber.json` | Example chat answers for the Weber Beverages test data |
| `tests/` | Tests on the three simulated warehouse files |
| `SAP S4 Hana Templates/Claude Simulated/`, `Tenant Data Inventory Templates/Claude Simulated Files/` | Fictional test data (Weber Beverages) |
| `index.html`, `.nojekyll` | The GitHub Pages site: runs the same Python code in the browser via Pyodide |
