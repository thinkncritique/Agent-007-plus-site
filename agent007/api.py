"""Web API and a minimal page (milestones 1 and 2).

Run on your computer (needs internet once for the install):
    pip install -r requirements.txt
    uvicorn agent007.api:app --reload
then open http://127.0.0.1:8000
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse

from .builder import build_model, load_template
from .s4 import MockS4

app = FastAPI(title="Agent 007+", version="0.2.0")
STATIC = Path(__file__).parent / "static"
S4_MOCK = Path(__file__).resolve().parents[1] / "SAP S4 Hana Templates" / "Claude Simulated"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/model")
async def create_model(files: List[UploadFile] = File(...),
                       chat: Optional[str] = Form(None),
                       template: str = Form("small_beverage_wholesaler"),
                       s4: bool = Form(False)):
    """Upload customer files (+ optional chat answers as JSON text) and get the model back.
    s4=true merges the S/4HANA mock data (milestone 2)."""
    chat_answers = json.loads(chat) if chat else None
    s4_data = MockS4(S4_MOCK).read() if s4 else None
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for up in files:
            p = Path(tmp) / Path(up.filename).name
            p.write_bytes(await up.read())
            paths.append(p)
        model = build_model(paths, load_template(template), chat_answers, s4_data)
    return model.to_dict()
