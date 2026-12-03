from __future__ import annotations

import io
import re
from collections import Counter
from typing import Iterable

from docx import Document
from pypdf import PdfReader

from app.models import (
    BloomLevel,
    PYQHotspot,
    PYQRecord,
    QuestionCategory,
    QuestionItem,
)


STOPWORDS = {
    "define", "explain", "following", "with", "example", "examples", "write",
    "short", "notes", "neat", "diagram", "obtain", "design", "convert",
    "show", "that", "given", "using", "what", "which", "from", "into",
    "module", "questions", "question", "full", "answer", "choosing",
    "marks", "bloom", "level", "course", "outcomes", "prove", "consider",
    "list", "mention", "brief", "discuss", "interpret", "identify",
    "recall", "process", "state", "also", "such", "their", "them", "this",
    "these", "must", "available", "related", "protect", "protection",
}


def extract_text_from_bytes(filename: str, raw_bytes: bytes) -> str:
    """Extract readable text from .docx, .pdf, or plain text uploads."""
    lower = filename.lower()
    if lower.endswith(".docx"):
        doc = Document(io.BytesIO(raw_bytes))
        parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_txt = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                if row_txt:
                    parts.append(row_txt)
        return "\n".join(parts)

    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for page in reader.pages:
            txt = page.extract_text() or ""
            if txt.strip():
                pages.append(txt.strip())
        return "\n".join(pages)

    return raw_bytes.decode("utf-8", errors="ignore")


def extract_key_topics(text: str, limit: int = 12) -> list[str]:
    """Pull salient topic terms/phrases from module text."""
    if not text or len(text.strip()) < 40:
        return []
    # Capture capitalized multi-word technical phrases first
    phrases = re.findall(r"\b(?:[A-Z][a-zA-Z0-9\-]+(?:\s+[A-Z][a-zA-Z0-9\-]+){1,3})\b", text)
    cleaned = []
    for ph in phrases:
        words = [w.lower() for w in ph.split()]
        if any(w in {"module", "syllabus", "table", "contents", "vtu", "page", "figure"} for w in words):
            continue
        if len(ph) > 5:
            cleaned.append(ph.strip())
    counts = Counter(cleaned)
    topics = [t for t, _ in counts.most_common(limit)]
    if len(topics) < limit:
        words = re.findall(r"\b[a-zA-Z]{5,}\b", text.lower())
        w_counts = Counter(w for w in words if w not in STOPWORDS)
        for w, _ in w_counts.most_common(limit):
            cap = w.capitalize()
            if cap not in topics and len(topics) < limit:
                topics.append(cap)
    return topics[:limit]


def _classify_category(bloom: BloomLevel, text: str) -> QuestionCategory:
    low = text.lower()
    if any(k in low for k in ["design", "construct", "devise", "optimize", "synthesize", "create"]):
        return "hots" if bloom in {"L4", "L5", "L6"} else "numerical"
    if any(k in low for k in ["convert", "minimize", "obtain", "show the moves", "calculate", "derive", "grammar", "turing machine", "dfa", "nfa", "pda", "regular expression"]):
        return "numerical"
    if bloom in {"L1", "L2"} and any(k in low for k in ["define", "list", "recall", "what is", "short notes", "meaning"]):
        return "basic"
    if bloom in {"L5", "L6"}:
        return "hots"
    return "medium"


def parse_vtu_pyq_text(
    subject_id: str,
    filename: str,
    session: str,
    raw_text: str,
) -> tuple[PYQRecord, list[QuestionItem]]:
    """Parse VTU question paper text into structured Module-wise QuestionItems."""
    if not raw_text or len(raw_text.strip()) < 80:
        return (
            PYQRecord(
                filename=filename,
                session=session,
                extracted_questions=0,
                raw_preview="Scanned/image PDF detected (ready for Vision/manual tagging).",
            ),
            [],
        )

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    current_module = 1
    current_q_num = 1
    parsed_items: list[QuestionItem] = []

    buffer_part = ""
    buffer_lines: list[str] = []

    def flush_buffer():
        nonlocal buffer_part, buffer_lines
        if not buffer_part or not buffer_lines:
            buffer_part = ""
            buffer_lines = []
            return
        joined = " ".join(buffer_lines)
        # Skip boilerplate footer lines
        joined = re.sub(r"\b\d+\s+of\s+\d+\b", "", joined)
        joined = re.sub(r"VTU-\d{2}-\d{2}-\d{4}.*", "", joined)
        joined = re.sub(r"(?:AD\s*-\s*)+AD", "", joined)
        joined = re.sub(r"\s+", " ", joined).strip()

        # Look for trailing `Marks Lx COy` pattern
        mlc = re.search(r"\b(\d{1,2})\s+(L[1-6])\s+(CO[1-5])\b", joined)
        marks = 10
        bloom: BloomLevel = "L2"
        co = f"CO{min(5, max(1, current_module))}"
        if mlc:
            marks = int(mlc.group(1))
            bloom = mlc.group(2)  # type: ignore[assignment]
            co = mlc.group(3)
            joined = (joined[: mlc.start()] + joined[mlc.end() :]).strip()

        if len(joined) >= 18:
            # Infer module from question number (Q1-2 -> M1, Q3-4 -> M2, ..., Q9-10 -> M5)
            inferred_mod = min(5, max(1, (current_q_num + 1) // 2))
            mod = current_module or inferred_mod
            needs_diag = any(
                k in joined.lower()
                for k in ["diagram", "flowchart", "fig.", "dfa", "nfa", "turing", "pda", "transition"]
            )
            cat = _classify_category(bloom, joined)
            po_map = {
                "basic": ["PO1"],
                "numerical": ["PO1", "PO2", "PO3"],
                "medium": ["PO1", "PO2"],
                "hots": ["PO1", "PO2", "PO3", "PO4"],
            }
            qid = f"{subject_id}_pyq_{re.sub(r'[^a-z0-9]', '', session.lower())}_m{mod}_q{current_q_num}{buffer_part}"
            parsed_items.append(
                QuestionItem(
                    id=qid,
                    subject_id=subject_id,
                    module_no=mod,
                    text=joined,
                    marks=marks if 2 <= marks <= 20 else 10,
                    bloom_level=bloom,
                    category=cat,
                    co=co,
                    po_list=po_map.get(cat, ["PO1", "PO2"]),
                    is_pyq_hot=True,
                    pyq_frequency=1,
                    pyq_sessions=[session],
                    has_diagram=needs_diag,
                    model_answer=f"Expected VTU answer covering key principles from Module {mod} ({co}).",
                    rubric_steps=[
                        f"Core concept / definition & notation ({max(1, marks // 4)}M)",
                        f"Step-by-step derivation / diagram / construction ({max(2, marks // 2)}M)",
                        f"Final conclusion / verification / example ({max(1, marks - max(1, marks // 4) - max(2, marks // 2))}M)",
                    ],
                )
            )
        buffer_part = ""
        buffer_lines = []

    for ln in lines:
        mod_match = re.search(r"Module\s*[–\-:]\s*([1-5])", ln, re.IGNORECASE)
        if mod_match:
            flush_buffer()
            current_module = int(mod_match.group(1))
            continue

        if re.fullmatch(r"OR", ln, re.IGNORECASE):
            flush_buffer()
            continue

        q_match = re.match(r"^Q\.?\s*(\d{1,2})\s*([a-c])\.\s*(.*)$", ln, re.IGNORECASE)
        if q_match:
            flush_buffer()
            current_q_num = int(q_match.group(1))
            current_module = min(5, max(1, (current_q_num + 1) // 2))
            buffer_part = q_match.group(2).lower()
            if q_match.group(3):
                buffer_lines.append(q_match.group(3))
            continue

        part_match = re.match(r"^([a-c])\.\s*(.*)$", ln)
        if part_match and buffer_part != part_match.group(1).lower():
            flush_buffer()
            buffer_part = part_match.group(1).lower()
            if part_match.group(2):
                buffer_lines.append(part_match.group(2))
            continue

        if buffer_part:
            if any(skip in ln for skip in ["Time: 3 hrs", "Max. Marks:", "USN", "Fifth Semester"]):
                continue
            buffer_lines.append(ln)

    flush_buffer()
    return (
        PYQRecord(
            filename=filename,
            session=session,
            extracted_questions=len(parsed_items),
            raw_preview=" ".join(lines[:8])[:260],
        ),
        parsed_items,
    )


def compute_pyq_hotspots(questions: Iterable[QuestionItem], top_k: int = 10) -> list[PYQHotspot]:
    """Identify recurring high-importance concepts across PYQ questions."""
    concept_hits: Counter[str] = Counter()
    concept_modules: dict[str, set[int]] = {}

    keyword_buckets = [
        ("DFA / NFA & Epsilon-NFA Construction", ["dfa", "nfa", "epsilon", "finite automata", "divisible"]),
        ("Regular Expressions & Kleene's Theorem", ["regular expression", "kleene", "state elimination", "minimization", "table filling"]),
        ("Pumping Lemma (Regular & CFL)", ["pumping lemma", "pumping theorem", "not regular", "not context"]),
        ("CFG, Ambiguity & Parse Trees", ["cfg", "context free", "ambiguous", "lmd", "rmd", "parse tree"]),
        ("Pushdown Automata (PDA) & CFG-to-PDA", ["pda", "pushdown"]),
        ("Normal Forms (CNF / GNF) & Simplification", ["cnf", "gnf", "chomsky", "greibach", "useless symbols"]),
        ("Turing Machine Design & Variants", ["turing machine", "multitape", "halting", "recursively enumerable"]),
        ("Research Flow, Motivation & Ethics", ["research flow", "motivation", "ethics", "plagiarism", "fabrication", "credit"]),
        ("Literature Review & Citation Networks", ["literature review", "citation", "prior art", "existing knowledge"]),
        ("Patents, Eligibility & Patenting Process", ["patent", "patentable", "novelty", "process of patenting"]),
        ("Copyrights & Registration Flowchart", ["copyright", "copy right", "infringement"]),
        ("Trademarks & Symbols", ["trademark", "symbols"]),
        ("Industrial Designs & Geographical Indications (GI)", ["industrial design", "geographical indication", "gi", "turmeric", "curcuma"]),
    ]

    for q in questions:
        low = q.text.lower()
        for label, triggers in keyword_buckets:
            if any(t in low for t in triggers):
                weight = max(1, q.pyq_frequency)
                concept_hits[label] += weight
                concept_modules.setdefault(label, set()).add(q.module_no)

    hotspots = []
    for label, freq in concept_hits.most_common(top_k):
        hotspots.append(
            PYQHotspot(
                topic=label,
                frequency=freq,
                modules=sorted(concept_modules.get(label, set())),
                weight=round(min(2.0, 1.0 + freq * 0.2), 2),
            )
        )
    return hotspots
