from __future__ import annotations

import base64
from pathlib import Path
from typing import Optional

from app.ingestion import (
    compute_pyq_hotspots,
    extract_key_topics,
    extract_text_from_bytes,
    parse_vtu_pyq_text,
)
from app.models import ModuleNote, PYQRecord, QuestionItem, Subject


def _svg_data_url(svg_body: str) -> str:
    encoded = base64.b64encode(svg_body.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


SAMPLE_DFA_SVG = _svg_data_url(
    """<svg xmlns="http://www.w3.org/2000/svg" width="420" height="145" viewBox="0 0 420 145">
  <rect width="420" height="145" fill="#ffffff" rx="8"/>
  <defs>
    <marker id="arr" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
      <path d="M0,0 L0,6 L8,3 z" fill="#1e293b"/>
    </marker>
  </defs>
  <line x1="18" y1="75" x2="54" y2="75" stroke="#1e293b" stroke-width="2" marker-end="url(#arr)"/>
  <circle cx="80" cy="75" r="22" fill="#eef2ff" stroke="#4f46e5" stroke-width="2"/>
  <text x="80" y="80" text-anchor="middle" font-family="monospace" font-size="13" font-weight="bold" fill="#1e293b">q0</text>
  <line x1="102" y1="75" x2="174" y2="75" stroke="#1e293b" stroke-width="2" marker-end="url(#arr)"/>
  <text x="138" y="65" text-anchor="middle" font-family="monospace" font-size="12" fill="#4f46e5">a</text>
  <circle cx="200" cy="75" r="22" fill="#eef2ff" stroke="#4f46e5" stroke-width="2"/>
  <text x="200" y="80" text-anchor="middle" font-family="monospace" font-size="13" font-weight="bold" fill="#1e293b">q1</text>
  <line x1="222" y1="75" x2="294" y2="75" stroke="#1e293b" stroke-width="2" marker-end="url(#arr)"/>
  <text x="258" y="65" text-anchor="middle" font-family="monospace" font-size="12" fill="#4f46e5">b</text>
  <circle cx="322" cy="75" r="24" fill="#ecfdf5" stroke="#059669" stroke-width="2"/>
  <circle cx="322" cy="75" r="18" fill="none" stroke="#059669" stroke-width="2"/>
  <text x="322" y="80" text-anchor="middle" font-family="monospace" font-size="13" font-weight="bold" fill="#065f46">q2</text>
  <path d="M 70 55 C 60 22, 100 22, 90 55" fill="none" stroke="#1e293b" stroke-width="1.8" marker-end="url(#arr)"/>
  <text x="80" y="25" text-anchor="middle" font-family="monospace" font-size="11" fill="#334155">b</text>
  <path d="M 312 55 C 302 22, 342 22, 332 55" fill="none" stroke="#1e293b" stroke-width="1.8" marker-end="url(#arr)"/>
  <text x="322" y="25" text-anchor="middle" font-family="monospace" font-size="11" fill="#334155">a,b</text>
</svg>"""
)

SAMPLE_FLOW_SVG = _svg_data_url(
    """<svg xmlns="http://www.w3.org/2000/svg" width="440" height="120" viewBox="0 0 440 120">
  <rect width="440" height="120" fill="#ffffff" rx="8"/>
  <defs>
    <marker id="a2" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
      <path d="M0,0 L0,6 L8,3 z" fill="#334155"/>
    </marker>
  </defs>
  <rect x="14" y="38" width="90" height="44" rx="6" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.8"/>
  <text x="59" y="64" text-anchor="middle" font-family="sans-serif" font-size="11" font-weight="600" fill="#1e293b">Prior Art</text>
  <line x1="104" y1="60" x2="128" y2="60" stroke="#334155" stroke-width="1.8" marker-end="url(#a2)"/>
  <rect x="132" y="38" width="90" height="44" rx="6" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.8"/>
  <text x="177" y="64" text-anchor="middle" font-family="sans-serif" font-size="11" font-weight="600" fill="#1e293b">Filing</text>
  <line x1="222" y1="60" x2="246" y2="60" stroke="#334155" stroke-width="1.8" marker-end="url(#a2)"/>
  <rect x="250" y="38" width="90" height="44" rx="6" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.8"/>
  <text x="295" y="64" text-anchor="middle" font-family="sans-serif" font-size="11" font-weight="600" fill="#1e293b">Examination</text>
  <line x1="340" y1="60" x2="364" y2="60" stroke="#334155" stroke-width="1.8" marker-end="url(#a2)"/>
  <rect x="368" y="38" width="60" height="44" rx="6" fill="#ecfdf5" stroke="#059669" stroke-width="1.8"/>
  <text x="398" y="64" text-anchor="middle" font-family="sans-serif" font-size="11" font-weight="600" fill="#065f46">Grant</text>
</svg>"""
)


def _dedupe_questions(items: list[QuestionItem]) -> list[QuestionItem]:
    seen: dict[str, QuestionItem] = {}
    for q in items:
        norm = " ".join(q.text.lower().split())[:95]
        if norm in seen:
            existing = seen[norm]
            existing.pyq_frequency += 1
            for s in q.pyq_sessions:
                if s not in existing.pyq_sessions:
                    existing.pyq_sessions.append(s)
            existing.is_pyq_hot = True
        else:
            seen[norm] = q
    return list(seen.values())


def build_initial_subjects(raw_root: Optional[Path] = None) -> list[Subject]:
    """Load real BCS503 & BRMK557 notes + PYQs from data/raw if available, plus rich curated banks."""
    if raw_root is None:
        raw_root = Path(__file__).resolve().parent.parent / "data" / "raw"

    # ---------------- 1. BCS503: Theory of Computation ----------------
    bcs_titles = {
        1: "Introduction to Finite Automata, DFA, NFA & Epsilon-NFA",
        2: "Regular Expressions, Equivalence, Minimization & Pumping Lemma",
        3: "Context-Free Grammars (CFG), Parse Trees & Pushdown Automata (PDA)",
        4: "Properties of CFLs, Normal Forms (CNF/GNF) & Pumping Lemma",
        5: "Introduction to Turing Machines, Decidability & Halting Problem",
    }
    bcs_topics = {
        1: ["Alphabet, Strings & Languages", "DFA Design", "NFA to DFA Conversion", "Epsilon-NFA", "Language Divisibility"],
        2: ["Regular Expressions", "Kleene's Theorem & State Elimination", "DFA Minimization (Table Filling)", "Pumping Lemma for Regular Languages", "Closure Properties"],
        3: ["Context-Free Grammars", "LMD, RMD & Ambiguity", "Parse Trees", "Pushdown Automata (PDA)", "CFG to PDA Conversion"],
        4: ["Chomsky Normal Form (CNF)", "Greibach Normal Form (GNF)", "Elimination of Useless/Unit/Epsilon Productions", "Pumping Lemma for CFLs", "Closure Properties of CFLs"],
        5: ["Turing Machine Model & Tape", "TM Construction & Transition Diagrams", "Multitape & Non-Deterministic TM", "Recursively Enumerable Languages", "Halting Problem & PCP"],
    }

    bcs_modules: list[ModuleNote] = []
    for m_no in range(1, 6):
        note_path = raw_root / "BCS503" / "notes" / f"BCS503-module-{m_no}-written.pdf"
        extracted = ""
        src_files = []
        if note_path.exists():
            src_files.append(note_path.name)
            extracted = extract_text_from_bytes(note_path.name, note_path.read_bytes())
        topics = extract_key_topics(extracted, limit=8) if len(extracted) > 200 else bcs_topics[m_no]
        summary = (
            f"VTU 2022 Scheme Module {m_no}: {bcs_titles[m_no]}."
            + (" Full digital text extracted." if len(extracted) > 200 else " Handwritten PDF indexed via module syllabus & PYQ blueprint.")
        )
        bcs_modules.append(
            ModuleNote(
                module_no=m_no,
                title=bcs_titles[m_no],
                summary=summary,
                key_topics=topics,
                source_files=src_files,
                char_count=len(extracted),
                extracted_text=extracted[:18000],
            )
        )

    bcs_pyqs: list[PYQRecord] = []
    bcs_qs: list[QuestionItem] = []
    pyq_dir = raw_root / "BCS503" / "pyqs"
    if pyq_dir.exists():
        for p in sorted(pyq_dir.glob("*.pdf")):
            txt = extract_text_from_bytes(p.name, p.read_bytes())
            sess = p.stem.replace("BCS503-", "").replace("-", " ").title()
            rec, qs = parse_vtu_pyq_text("bcs503", p.name, sess, txt)
            bcs_pyqs.append(rec)
            bcs_qs.extend(qs)

    # Supplement with additional curated VTU TOC questions (with diagrams & OMR MCQs)
    bcs_extra: list[QuestionItem] = [
        QuestionItem(
            id="bcs503_extra_m1_1",
            subject_id="bcs503",
            module_no=1,
            text="Design a DFA to accept strings over {a, b} containing 'ab' as a substring. Draw the transition diagram shown below and trace 'baab'.",
            marks=10,
            bloom_level="L3",
            category="numerical",
            co="CO1",
            po_list=["PO1", "PO2", "PO3"],
            is_pyq_hot=True,
            has_diagram=True,
            diagram_data_url=SAMPLE_DFA_SVG,
            model_answer="States q0 (start), q1 (seen 'a'), q2 (accept, seen 'ab'). Trace baab: q0->q0->q1->q1->q2 (Accepted).",
            rubric_steps=["Correct 3 states & start/accept notation (3M)", "All transitions for a,b defined (4M)", "String trace verification (3M)"],
        ),
        QuestionItem(
            id="bcs503_extra_m1_2",
            subject_id="bcs503",
            module_no=1,
            text="Differentiate between DFA, NFA, and Epsilon-NFA with formal 5-tuple definitions.",
            marks=6,
            bloom_level="L2",
            category="basic",
            co="CO1",
            po_list=["PO1"],
            model_answer="5-tuple (Q, Sigma, delta, q0, F); delta differs: QxSigma->Q for DFA, ->2^Q for NFA, ->2^Q on Sigma U {eps} for e-NFA.",
            rubric_steps=["5-tuple definition (2M)", "Comparison table of transition functions & determinism (4M)"],
        ),
        QuestionItem(
            id="bcs503_extra_m2_1",
            subject_id="bcs503",
            module_no=2,
            text="Analyze the given Finite Automaton diagram and derive its equivalent Regular Expression using the state elimination method.",
            marks=8,
            bloom_level="L4",
            category="medium",
            co="CO2",
            po_list=["PO1", "PO2"],
            is_pyq_hot=True,
            has_diagram=True,
            diagram_data_url=SAMPLE_DFA_SVG,
            model_answer="Eliminate intermediate state q1: R = b*a(a)*b(a+b)* = b*a+b(a+b)*.",
            rubric_steps=["Initial GNFA setup (2M)", "Elimination of state q1 with label merge (4M)", "Simplified Regular Expression (2M)"],
        ),
        QuestionItem(
            id="bcs503_extra_m3_1",
            subject_id="bcs503",
            module_no=3,
            text="Evaluate whether the grammar E -> E + E | E * E | id is ambiguous by constructing two distinct parse trees for 'id + id * id', and rewrite it as an unambiguous grammar.",
            marks=10,
            bloom_level="L5",
            category="hots",
            co="CO3",
            po_list=["PO1", "PO2", "PO3"],
            model_answer="Two parse trees (+ higher vs * higher) prove ambiguity. Unambiguous: E->E+T|T, T->T*F|F, F->id.",
            rubric_steps=["Two distinct parse trees (4M)", "Ambiguity justification (2M)", "Precedence-enforcing unambiguous grammar (4M)"],
        ),
        QuestionItem(
            id="bcs503_extra_m4_1",
            subject_id="bcs503",
            module_no=4,
            text="Apply the CYK membership test concept and explain why converting a CFG to Chomsky Normal Form (CNF) aids parsing efficiency.",
            marks=6,
            bloom_level="L4",
            category="medium",
            co="CO4",
            po_list=["PO1", "PO2"],
            model_answer="CNF restricts productions to A->BC or A->a, producing binary parse trees enabling O(n^3) dynamic programming (CYK).",
            rubric_steps=["CNF production constraints (2M)", "Binary parse tree property & CYK complexity (4M)"],
        ),
        QuestionItem(
            id="bcs503_extra_m5_1",
            subject_id="bcs503",
            module_no=5,
            text="Analyze the Halting Problem of Turing Machines and prove that it is undecidable using diagonalization/contradiction.",
            marks=10,
            bloom_level="L4",
            category="hots",
            co="CO5",
            po_list=["PO1", "PO2", "PO4"],
            is_pyq_hot=True,
            model_answer="Assume decider H(<M,w>). Construct D(<M>) that loops if H accepts and halts if H rejects; D(<D>) yields contradiction.",
            rubric_steps=["Problem definition & decider assumption H (3M)", "Diagonalization machine D construction (4M)", "Contradiction proof on D(<D>) (3M)"],
        ),
        # OMR/MCQs for BCS503
        QuestionItem(
            id="bcs503_mcq_1", subject_id="bcs503", module_no=1, is_mcq=True, marks=1, bloom_level="L1", co="CO1",
            text="In a Deterministic Finite Automaton (DFA), the transition function delta maps Q x Sigma to:",
            options=["Q", "2^Q", "Sigma*", "F"], correct_option=0,
            model_answer="Q (a single unique next state).",
        ),
        QuestionItem(
            id="bcs503_mcq_2", subject_id="bcs503", module_no=2, is_mcq=True, marks=1, bloom_level="L2", co="CO2",
            text="Which theorem establishes the equivalence between Finite Automata and Regular Expressions?",
            options=["Kleene's Theorem", "Rice's Theorem", "Pumping Lemma", "Cook's Theorem"], correct_option=0,
            model_answer="Kleene's Theorem.",
        ),
        QuestionItem(
            id="bcs503_mcq_3", subject_id="bcs503", module_no=3, is_mcq=True, marks=1, bloom_level="L2", co="CO3",
            text="Pushdown Automata (PDA) differ from Finite Automata primarily due to the addition of:",
            options=["An unbounded Stack", "Two-way read/write Tape", "Random Access Memory", "Multiple Input Heads"], correct_option=0,
            model_answer="An unbounded Stack (LIFO memory).",
        ),
        QuestionItem(
            id="bcs503_mcq_4", subject_id="bcs503", module_no=4, is_mcq=True, marks=1, bloom_level="L1", co="CO4",
            text="Every production in Chomsky Normal Form (CNF) is of the form:",
            options=["A -> BC or A -> a", "A -> aB or A -> a", "A -> a* or A -> b", "A -> BCD"], correct_option=0,
            model_answer="A -> BC or A -> a.",
        ),
        QuestionItem(
            id="bcs503_mcq_5", subject_id="bcs503", module_no=5, is_mcq=True, marks=1, bloom_level="L2", co="CO5",
            text="The Halting Problem for Turing Machines is classified as:",
            options=["Undecidable (Recursively Enumerable)", "Decidable in Polynomial Time", "Regular", "Context-Free"], correct_option=0,
            model_answer="Undecidable (Recursively Enumerable).",
        ),
    ]

    bcs_all_qs = _dedupe_questions(bcs_qs + bcs_extra)
    bcs_subject = Subject(
        id="bcs503",
        year=3,
        semester=5,
        code="BCS503",
        name="Theory of Computation",
        scheme="2022 Scheme",
        default_format="descriptive",
        co_descriptions={
            "CO1": "Design finite state machines (DFA, NFA, e-NFA) for regular languages.",
            "CO2": "Apply regular expressions, minimization, and pumping lemma for regular sets.",
            "CO3": "Construct Context-Free Grammars and Pushdown Automata for CFLs.",
            "CO4": "Simplify CFGs into CNF/GNF and prove non-context-freeness.",
            "CO5": "Design Turing Machines and analyze decidability & halting problems.",
        },
        modules=bcs_modules,
        pyqs=bcs_pyqs,
        hotspots=compute_pyq_hotspots(bcs_all_qs),
        questions=bcs_all_qs,
    )

    # ---------------- 2. BRMK557: Research Methodology and IPR ----------------
    brmk_titles = {
        1: "Introduction to Engineering Research, Ethics & Problem Formulation",
        2: "Literature Review, Technical Reading, Attributions & Citations",
        3: "Intellectual Property Rights (IPR), Patents & Process of Patenting",
        4: "Copyrights, Related Rights and Trademarks",
        5: "Industrial Designs, Geographical Indications (GI) & Patent Case Studies",
    }
    brmk_modules: list[ModuleNote] = []
    for m_no in range(1, 6):
        docx_path = raw_root / "BRMK557" / "notes" / f"BRMK557-module-{m_no}-pdf.docx"
        extracted = ""
        src_files = []
        if docx_path.exists():
            src_files.append(docx_path.name)
            extracted = extract_text_from_bytes(docx_path.name, docx_path.read_bytes())
        topics = extract_key_topics(extracted, limit=8)
        brmk_modules.append(
            ModuleNote(
                module_no=m_no,
                title=brmk_titles[m_no],
                summary=f"Extracted {len(extracted):,} characters from {docx_path.name if src_files else 'syllabus'}.",
                key_topics=topics,
                source_files=src_files,
                char_count=len(extracted),
                extracted_text=extracted[:20000],
            )
        )

    brmk_pyqs: list[PYQRecord] = []
    brmk_qs: list[QuestionItem] = []
    brmk_pyq_dir = raw_root / "BRMK557" / "pyqs"
    if brmk_pyq_dir.exists():
        for p in sorted(brmk_pyq_dir.glob("*.pdf")):
            txt = extract_text_from_bytes(p.name, p.read_bytes())
            sess = p.stem.replace("BRMK557-", "").replace("-", " ").title()
            rec, qs = parse_vtu_pyq_text("brmk557", p.name, sess, txt)
            brmk_pyqs.append(rec)
            brmk_qs.extend(qs)

    brmk_extra: list[QuestionItem] = [
        QuestionItem(
            id="brmk557_extra_m3_diag",
            subject_id="brmk557",
            module_no=3,
            text="Illustrate the end-to-end Patenting Process lifecycle (Prior Art Search to Grant) using the workflow diagram below and explain each milestone.",
            marks=10,
            bloom_level="L3",
            category="medium",
            co="CO3",
            po_list=["PO1", "PO6", "PO8"],
            is_pyq_hot=True,
            has_diagram=True,
            diagram_data_url=SAMPLE_FLOW_SVG,
            model_answer="Prior Art Search -> Drafting & Filing -> Publication (18 months) -> Examination Request -> FER Response -> Patent Grant.",
            rubric_steps=["Flowchart stages (3M)", "Prior art & filing forms (3M)", "Examination & grant timeline (4M)"],
        ),
        QuestionItem(
            id="brmk557_extra_m1_hots",
            subject_id="brmk557",
            module_no=1,
            text="Evaluate a real-world engineering research scenario involving data fabrication vs. self-plagiarism and propose an ethical compliance checklist.",
            marks=10,
            bloom_level="L5",
            category="hots",
            co="CO1",
            po_list=["PO8", "PO12"],
            model_answer="Fabrication invents synthetic data; self-plagiarism reuses prior text without attribution. Checklist covers raw data logs, citation audits, and IRB/ethics review.",
            rubric_steps=["Distinction between fabrication & self-plagiarism (4M)", "Compliance checklist (6M)"],
        ),
        # Rich OMR / MCQ bank for BRMK557 (10+ MCQs across all 5 modules)
        QuestionItem(
            id="brmk557_mcq_1", subject_id="brmk557", module_no=1, is_mcq=True, marks=1, bloom_level="L1", co="CO1",
            text="Which of the following constitutes research misconduct involving making up data or results?",
            options=["Fabrication", "Peer Review", "Citation Mapping", "Literature Synthesis"], correct_option=0,
            model_answer="Fabrication is inventing data or results and recording/reporting them.",
        ),
        QuestionItem(
            id="brmk557_mcq_2", subject_id="brmk557", module_no=1, is_mcq=True, marks=1, bloom_level="L2", co="CO1",
            text="What is the primary difference between Descriptive Research and Analytical Research?",
            options=[
                "Descriptive reports facts/surveys; Analytical critically evaluates existing data",
                "Descriptive is only for patents; Analytical is only for copyrights",
                "Descriptive uses no data; Analytical uses only questionnaires",
                "Both are identical in methodology",
            ], correct_option=0,
            model_answer="Descriptive research describes characteristics, while Analytical evaluates facts critically.",
        ),
        QuestionItem(
            id="brmk557_mcq_3", subject_id="brmk557", module_no=2, is_mcq=True, marks=1, bloom_level="L2", co="CO2",
            text="What is the main purpose of conducting a Prior Art / Literature Review before starting experimental work?",
            options=[
                "Identify knowledge gaps and avoid duplicating solved problems",
                "Increase the page count of the bibliography",
                "Bypass patent examination fees",
                "Replace experimental validation entirely",
            ], correct_option=0,
            model_answer="Identify research gaps and build on existing verified knowledge.",
        ),
        QuestionItem(
            id="brmk557_mcq_4", subject_id="brmk557", module_no=2, is_mcq=True, marks=1, bloom_level="L1", co="CO2",
            text="Which citation failure occurs when an author cites a paper without actually reading its primary findings?",
            options=["Spurious / Second-hand Citation", "Bibliographic Indexing", "Peer Attribution", "Open Access Archiving"], correct_option=0,
            model_answer="Spurious / Second-hand Citation.",
        ),
        QuestionItem(
            id="brmk557_mcq_5", subject_id="brmk557", module_no=3, is_mcq=True, marks=1, bloom_level="L1", co="CO3",
            text="Under Indian Patent Law, what are the three mandatory criteria for patentability?",
            options=[
                "Novelty, Inventive Step (Non-obviousness), and Industrial Applicability",
                "Low cost, Artistic beauty, and Digital format",
                "Publication in a journal, Academic degree, and Copyright registration",
                "Trade secrecy, Brand logo, and Geographic origin",
            ], correct_option=0,
            model_answer="Novelty, Inventive Step, and Industrial Applicability.",
        ),
        QuestionItem(
            id="brmk557_mcq_6", subject_id="brmk557", module_no=3, is_mcq=True, marks=1, bloom_level="L2", co="CO3",
            text="How long is the standard term of a granted Patent in India from the date of filing?",
            options=["20 years", "10 years", "60 years", "5 years"], correct_option=0,
            model_answer="20 years from the filing date.",
        ),
        QuestionItem(
            id="brmk557_mcq_7", subject_id="brmk557", module_no=4, is_mcq=True, marks=1, bloom_level="L1", co="CO4",
            text="Which symbol designates a federally/officially registered Trademark?",
            options=["®", "™", "©", "℠"], correct_option=0,
            model_answer="® denotes a registered trademark; ™ is used for unregistered marks.",
        ),
        QuestionItem(
            id="brmk557_mcq_8", subject_id="brmk557", module_no=4, is_mcq=True, marks=1, bloom_level="L2", co="CO4",
            text="Copyright protection primarily safeguards:",
            options=[
                "Original expression of ideas (literary, software code, artistic works)",
                "Abstract mathematical theorems and raw ideas",
                "Mechanical engine inventions only",
                "Geographical agricultural names",
            ], correct_option=0,
            model_answer="Original expression of ideas, not raw ideas themselves.",
        ),
        QuestionItem(
            id="brmk557_mcq_9", subject_id="brmk557", module_no=5, is_mcq=True, marks=1, bloom_level="L1", co="CO5",
            text="The Curcuma (Turmeric) patent revocation case is a landmark example of:",
            options=[
                "Challenging a patent using documented Traditional Knowledge as Prior Art",
                "Trademark infringement in software icons",
                "Industrial design piracy in automobiles",
                "Copyright violation in music streaming",
            ], correct_option=0,
            model_answer="CSIR proved prior art in ancient Indian texts to revoke the US turmeric wound-healing patent.",
        ),
        QuestionItem(
            id="brmk557_mcq_10", subject_id="brmk557", module_no=5, is_mcq=True, marks=1, bloom_level="L2", co="CO5",
            text="Darjeeling Tea and Mysore Silk are protected under which category of Intellectual Property?",
            options=["Geographical Indications (GI)", "Utility Patents", "Trade Secrets", "Software Copyrights"], correct_option=0,
            model_answer="Geographical Indications (GI).",
        ),
    ]

    brmk_all_qs = _dedupe_questions(brmk_qs + brmk_extra)
    brmk_subject = Subject(
        id="brmk557",
        year=3,
        semester=5,
        code="BRMK557",
        name="Research Methodology and IPR",
        scheme="2022 Scheme",
        default_format="descriptive",
        co_descriptions={
            "CO1": "Understand research engineering methodology, motivation, and ethical conduct.",
            "CO2": "Perform effective literature review, technical reading, and proper citations.",
            "CO3": "Explain IPR frameworks, patentability criteria, and patent filing process.",
            "CO4": "Apply legal principles of Copyrights, ownership, and Trademarks.",
            "CO5": "Evaluate Industrial Designs, Geographical Indications, and IP case studies.",
        },
        modules=brmk_modules,
        pyqs=brmk_pyqs,
        hotspots=compute_pyq_hotspots(brmk_all_qs),
        questions=brmk_all_qs,
    )

    return [bcs_subject, brmk_subject]
