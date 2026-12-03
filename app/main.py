from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.evaluator import evaluate_booklet, evaluate_scanned_page
from app.ingestion import (
    compute_pyq_hotspots,
    extract_key_topics,
    extract_text_from_bytes,
    parse_vtu_pyq_text,
)
from app.models import (
    AuditManualRequest,
    CreateSubjectRequest,
    EvaluateBookletRequest,
    EvaluatePageRequest,
    GeneratedPaperBundle,
    GeneratePaperRequest,
    ModuleNote,
    OverrideScoreRequest,
    PageEvaluationResult,
    QuestionItem,
    Subject,
    UpdateQuestionDiagramRequest,
)
from app.seed_demo import build_initial_subjects
from app.vtu_engine import audit_paper_slots, generate_paper_bundle

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STORE_FILE = DATA_DIR / "store.json"
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="VTU PaperAI Studio", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AppStore:
    def __init__(self) -> None:
        self.subjects: dict[str, Subject] = {}
        self.bundles: dict[str, GeneratedPaperBundle] = {}
        self.evaluations: dict[str, PageEvaluationResult] = {}
        self.load_or_seed()

    def load_or_seed(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if STORE_FILE.exists():
            try:
                raw = json.loads(STORE_FILE.read_text(encoding="utf-8"))
                self.subjects = {k: Subject(**v) for k, v in raw.get("subjects", {}).items()}
                self.bundles = {k: GeneratedPaperBundle(**v) for k, v in raw.get("bundles", {}).items()}
                self.evaluations = {k: PageEvaluationResult(**v) for k, v in raw.get("evaluations", {}).items()}
                if self.subjects:
                    return
            except Exception:
                pass
        for s in build_initial_subjects(DATA_DIR / "raw"):
            self.subjects[s.id] = s
        self.save()

    def save(self) -> None:
        payload = {
            "subjects": {k: v.model_dump() for k, v in self.subjects.items()},
            "bundles": {k: v.model_dump() for k, v in self.bundles.items()},
            "evaluations": {k: v.model_dump() for k, v in self.evaluations.items()},
        }
        STORE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")


store = AppStore()


@app.get("/api/health")
def health():
    gemini_live = bool(os.getenv("GEMINI_API_KEY", "").strip())
    return {
        "status": "ok",
        "gemini_live": gemini_live,
        "engine_label": "Gemini 2.5 Flash Live" if gemini_live else "Smart Grounded Demo Mode",
        "subjects_count": len(store.subjects),
        "bundles_count": len(store.bundles),
        "evaluations_count": len(store.evaluations),
    }


@app.get("/api/subjects")
def list_subjects(year: Optional[int] = None, semester: Optional[int] = None):
    items = list(store.subjects.values())
    if year is not None:
        items = [s for s in items if s.year == year]
    if semester is not None:
        items = [s for s in items if s.semester == semester]
    # Omit bulky extracted_text from list view for fast UI loading
    compact = []
    for s in items:
        d = s.model_dump()
        for m in d["modules"]:
            m["extracted_text"] = m["extracted_text"][:500]
        compact.append(d)
    return {"subjects": compact}


@app.get("/api/subjects/{subject_id}")
def get_subject(subject_id: str):
    subj = store.subjects.get(subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    return subj


@app.post("/api/subjects")
def create_subject(req: CreateSubjectRequest):
    sid = f"{req.code.lower().replace(' ', '')}_{uuid.uuid4().hex[:4]}"
    modules = [
        ModuleNote(
            module_no=i,
            title=f"Module {i}",
            summary="Upload notes (.pdf, .docx, .txt) to index module concepts.",
        )
        for i in range(1, req.module_count + 1)
    ]
    co_desc = {f"CO{i}": f"Demonstrate mastery of Module {i} concepts in {req.name}." for i in range(1, req.module_count + 1)}
    subj = Subject(
        id=sid,
        year=req.year,
        semester=req.semester,
        code=req.code.upper().strip(),
        name=req.name.strip(),
        default_format=req.default_format,
        co_descriptions=co_desc,
        modules=modules,
    )
    store.subjects[sid] = subj
    store.save()
    return subj


@app.post("/api/subjects/{subject_id}/upload-module")
async def upload_module_notes(
    subject_id: str,
    module_no: int = Form(...),
    title: str = Form(""),
    file: UploadFile = File(...),
):
    subj = store.subjects.get(subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")

    raw_bytes = await file.read()
    text = extract_text_from_bytes(file.filename or "notes.txt", raw_bytes)
    topics = extract_key_topics(text, limit=10)

    target_mod = next((m for m in subj.modules if m.module_no == module_no), None)
    if target_mod is None:
        target_mod = ModuleNote(module_no=module_no, title=title or f"Module {module_no}")
        subj.modules.append(target_mod)
        subj.modules.sort(key=lambda m: m.module_no)

    if title.strip():
        target_mod.title = title.strip()
    if file.filename and file.filename not in target_mod.source_files:
        target_mod.source_files.append(file.filename)
    target_mod.extracted_text = (target_mod.extracted_text + "\n" + text).strip()[:25000]
    target_mod.char_count = len(target_mod.extracted_text)
    if topics:
        target_mod.key_topics = topics
    target_mod.summary = f"Indexed {target_mod.char_count:,} chars from {', '.join(target_mod.source_files)}."

    # Auto-seed starter questions from uploaded notes if module has fewer than 2 questions
    existing_mod_qs = [q for q in subj.questions if q.module_no == module_no]
    if len(existing_mod_qs) < 2 and topics:
        for idx, topic in enumerate(topics[:3]):
            subj.questions.append(
                QuestionItem(
                    id=f"{subject_id}_note_m{module_no}_{uuid.uuid4().hex[:5]}",
                    subject_id=subject_id,
                    module_no=module_no,
                    text=f"Explain {topic} with neat conceptual steps and practical engineering relevance.",
                    marks=10 if idx < 2 else 6,
                    bloom_level="L2" if idx == 0 else "L3",
                    category="basic" if idx == 0 else "medium",
                    co=f"CO{min(5, module_no)}",
                    po_list=["PO1", "PO2"],
                    model_answer=f"Grounded in {file.filename}: covers {topic}.",
                    rubric_steps=[f"Core definition of {topic} (3M)", "Detailed explanation / steps (4M)", "Example / application (3M)"],
                )
            )
            subj.questions.append(
                QuestionItem(
                    id=f"{subject_id}_note_mcq_m{module_no}_{uuid.uuid4().hex[:5]}",
                    subject_id=subject_id,
                    module_no=module_no,
                    is_mcq=True,
                    text=f"Which principle best characterizes {topic} in Module {module_no}?",
                    marks=1,
                    bloom_level="L2",
                    co=f"CO{min(5, module_no)}",
                    options=[
                        f"Primary mechanism defined under {topic}",
                        "Unrelated secondary protocol",
                        "Deprecated manual heuristic",
                        "None of the above",
                    ],
                    correct_option=0,
                    model_answer=f"Primary mechanism defined under {topic}.",
                )
            )

    store.save()
    return {"module": target_mod, "added_topics": topics}


@app.post("/api/subjects/{subject_id}/upload-pyq")
async def upload_pyq(
    subject_id: str,
    session: str = Form("2025 Exam"),
    file: UploadFile = File(...),
):
    subj = store.subjects.get(subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")

    raw_bytes = await file.read()
    text = extract_text_from_bytes(file.filename or "pyq.pdf", raw_bytes)
    rec, new_qs = parse_vtu_pyq_text(subject_id, file.filename or "pyq.pdf", session, text)
    subj.pyqs.append(rec)

    existing_texts = {" ".join(q.text.lower().split())[:95]: q for q in subj.questions}
    added = 0
    for q in new_qs:
        key = " ".join(q.text.lower().split())[:95]
        if key in existing_texts:
            existing_texts[key].pyq_frequency += 1
            existing_texts[key].is_pyq_hot = True
            if session not in existing_texts[key].pyq_sessions:
                existing_texts[key].pyq_sessions.append(session)
        else:
            subj.questions.append(q)
            existing_texts[key] = q
            added += 1

    subj.hotspots = compute_pyq_hotspots(subj.questions)
    store.save()
    return {"pyq": rec, "added_questions": added, "hotspots": subj.hotspots}


@app.post("/api/subjects/{subject_id}/questions")
def add_question(subject_id: str, q: QuestionItem):
    subj = store.subjects.get(subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    q.id = q.id or f"{subject_id}_custom_{uuid.uuid4().hex[:6]}"
    q.subject_id = subject_id
    subj.questions.insert(0, q)
    subj.hotspots = compute_pyq_hotspots(subj.questions)
    store.save()
    return q


@app.patch("/api/subjects/{subject_id}/questions/{question_id}")
def update_question(subject_id: str, question_id: str, req: UpdateQuestionDiagramRequest):
    subj = store.subjects.get(subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    target = next((q for q in subj.questions if q.id == question_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Question not found")
    if req.diagram_data_url is not None:
        target.diagram_data_url = req.diagram_data_url
        target.has_diagram = bool(req.diagram_data_url)
    if req.text is not None:
        target.text = req.text
    if req.marks is not None:
        target.marks = req.marks
    if req.bloom_level is not None:
        target.bloom_level = req.bloom_level
    store.save()
    return target


@app.post("/api/generate")
def generate_paper(req: GeneratePaperRequest):
    subj = store.subjects.get(req.subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    bundle = generate_paper_bundle(subj, req)
    store.bundles[bundle.bundle_id] = bundle
    store.save()
    return bundle


@app.get("/api/bundles")
def list_bundles(subject_id: Optional[str] = None):
    items = list(store.bundles.values())
    if subject_id:
        items = [b for b in items if b.subject_id == subject_id]
    items.sort(key=lambda b: b.created_at, reverse=True)
    return {"bundles": items[:25]}


@app.post("/api/audit-manual")
def audit_manual_paper(req: AuditManualRequest):
    subj = store.subjects.get(req.subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    return audit_paper_slots(subj, req.exam_mode, req.target_marks, req.selected_modules, req.slots)


@app.post("/api/evaluate/page")
def evaluate_page(req: EvaluatePageRequest):
    subj = store.subjects.get(req.subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    bundle = store.bundles.get(req.bundle_id) if req.bundle_id else None
    result = evaluate_scanned_page(subj, req, bundle)
    store.evaluations[result.eval_id] = result
    store.save()
    return result


@app.post("/api/evaluate/booklet")
def evaluate_booklet_endpoint(req: EvaluateBookletRequest):
    subj = store.subjects.get(req.subject_id)
    if not subj:
        raise HTTPException(status_code=404, detail="Subject not found")
    bundle = store.bundles.get(req.bundle_id) if req.bundle_id else None
    result = evaluate_booklet(subj, req, bundle)
    store.evaluations[result.eval_id] = result
    store.save()
    return result


@app.patch("/api/evaluate/{eval_id}/override")
def override_evaluation_score(eval_id: str, req: OverrideScoreRequest):
    ev = store.evaluations.get(eval_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Evaluation record not found")
    updated = False
    for item in ev.question_scores:
        if item.question_ref == req.question_ref:
            item.awarded_marks = max(0.0, min(item.max_marks, req.new_marks))
            item.feedback = item.feedback + " [Faculty Adjusted]"
            updated = True
    if not updated:
        raise HTTPException(status_code=404, detail="Question ref not found")
    ev.page_total = round(sum(i.awarded_marks for i in ev.question_scores), 2)
    ev.flagged_for_review = False
    store.save()
    return ev


@app.get("/api/gradebook/{subject_id}")
def get_gradebook(subject_id: str):
    evs = [e for e in store.evaluations.values() if e.subject_id == subject_id]
    by_usn: dict[str, dict] = {}
    co_earned: dict[str, float] = {}
    co_possible: dict[str, float] = {}
    basic_earned = 0.0
    basic_possible = 0.0
    complex_earned = 0.0
    complex_possible = 0.0
    ink_values: list[float] = []

    for ev in evs:
        row = by_usn.setdefault(
            ev.detected_usn,
            {
                "usn": ev.detected_usn,
                "pages": 0,
                "total_awarded": 0.0,
                "total_max": 0.0,
                "flagged": False,
                "mode": ev.mode,
                "evaluations": [],
            },
        )
        row["pages"] += 1
        row["total_awarded"] = round(row["total_awarded"] + ev.page_total, 2)
        row["total_max"] = round(row["total_max"] + ev.page_max, 2)
        row["flagged"] = row["flagged"] or ev.flagged_for_review
        row["evaluations"].append(ev.model_dump())

        if ev.content_analytics and ev.content_analytics.get("ink_coverage_pct"):
            ink_values.append(float(ev.content_analytics["ink_coverage_pct"]))

        for qs in ev.question_scores:
            co_earned[qs.co] = co_earned.get(qs.co, 0.0) + qs.awarded_marks
            co_possible[qs.co] = co_possible.get(qs.co, 0.0) + qs.max_marks
            if qs.answer_complexity.startswith("Basic"):
                basic_earned += qs.awarded_marks
                basic_possible += qs.max_marks
            else:
                complex_earned += qs.awarded_marks
                complex_possible += qs.max_marks

    co_attainment = {
        co: round((co_earned[co] / co_possible[co]) * 100.0, 1)
        for co in sorted(co_possible.keys())
        if co_possible[co] > 0
    }
    return {
        "students": sorted(by_usn.values(), key=lambda r: r["usn"]),
        "co_attainment": co_attainment,
        "total_pages_scanned": len(evs),
        "content_breakdown": {
            "basic_awarded": round(basic_earned, 2),
            "basic_max": round(basic_possible, 2),
            "basic_pct": round((basic_earned / basic_possible) * 100.0, 1) if basic_possible > 0 else 0.0,
            "complex_awarded": round(complex_earned, 2),
            "complex_max": round(complex_possible, 2),
            "complex_pct": round((complex_earned / complex_possible) * 100.0, 1) if complex_possible > 0 else 0.0,
            "avg_ink_coverage_pct": round(sum(ink_values) / len(ink_values), 1) if ink_values else 0.0,
        },
    }


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))
