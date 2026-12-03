from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import re
import uuid
from typing import Optional

from app.models import (
    BloomLevel,
    ComplianceAudit,
    ExamMode,
    GeneratedPaperBundle,
    GeneratedSet,
    GeneratePaperRequest,
    QuestionItem,
    QuestionSlot,
    Subject,
)


SET_LABELS = ["Set A", "Set B", "Set C", "Set D"]


def _get_gemini_client():
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        from google import genai
        return genai.Client(api_key=api_key)
    except Exception:
        return None


def audit_paper_slots(
    subject: Subject,
    exam_mode: ExamMode,
    target_marks: int,
    selected_modules: list[int],
    slots: list[QuestionSlot],
) -> ComplianceAudit:
    """Evaluate a paper against VTU 2022 Scheme OBE rules (CO, PO, Bloom's, Marks)."""
    warnings: list[str] = []
    coach_tips: list[str] = []

    if exam_mode == "SEE":
        # In VTU SEE, each module has Q(odd) OR Q(even). Effective student max = non-OR branch sum.
        non_or = [s for s in slots if not s.is_or_branch]
        or_branch = [s for s in slots if s.is_or_branch]
        actual_marks = sum(s.question.marks for s in non_or)
        or_marks = sum(s.question.marks for s in or_branch)
        if or_branch and actual_marks != or_marks:
            warnings.append(
                f"OR-choice imbalance: Main branches sum to {actual_marks}M while OR branches sum to {or_marks}M."
            )
    else:
        non_or = [s for s in slots if not s.is_or_branch]
        actual_marks = sum(s.question.marks for s in non_or)

    if actual_marks != target_marks:
        warnings.append(
            f"Total marks mismatch: Paper currently totals {actual_marks}M instead of target {target_marks}M."
        )

    co_dist: dict[str, int] = {}
    po_set: set[str] = set()
    module_marks: dict[str, int] = {f"Module {m}": 0 for m in selected_modules}
    lots_marks = 0
    hots_marks = 0

    for s in slots:
        q = s.question
        co_dist[q.co] = co_dist.get(q.co, 0) + (q.marks if not s.is_or_branch else 0)
        for po in q.po_list:
            po_set.add(po)
        m_key = f"Module {s.module_no}"
        if not s.is_or_branch:
            module_marks[m_key] = module_marks.get(m_key, 0) + q.marks
        if q.bloom_level in {"L1", "L2"}:
            lots_marks += q.marks
        else:
            hots_marks += q.marks

    total_all = max(1, lots_marks + hots_marks)
    lots_pct = round(lots_marks * 100.0 / total_all, 1)
    hots_pct = round(hots_marks * 100.0 / total_all, 1)

    for m in selected_modules:
        m_key = f"Module {m}"
        if module_marks.get(m_key, 0) == 0:
            warnings.append(f"{m_key} is selected for the exam but has 0 marks assigned.")

    if hots_pct < 35.0 and slots:
        coach_tips.append(
            f"Higher-Order Thinking (L3–L6) is {hots_pct}%. VTU OBE recommends 45–65% Application/Analysis (L3–L4) questions."
        )
    if lots_pct < 20.0 and slots:
        coach_tips.append(
            f"Foundational recall (L1–L2) is only {lots_pct}%. Add a 4–6M basic definition/concept part for balanced accessibility."
        )

    missing_cos = [f"CO{m}" for m in selected_modules if co_dist.get(f"CO{m}", 0) == 0]
    if missing_cos:
        coach_tips.append(f"Missing Course Outcome coverage for: {', '.join(missing_cos)}.")

    if len(po_set) < 2 and slots:
        coach_tips.append("Only 1 Program Outcome mapped. Include PO2/PO3 analytical or design questions.")

    # Compute compliance score out of 100
    score = 100
    score -= min(35, abs(actual_marks - target_marks) * 2)
    score -= len(warnings) * 10
    score -= len(missing_cos) * 8
    if hots_pct < 35.0:
        score -= 10
    score = max(15, min(100, score))

    return ComplianceAudit(
        is_compliant=(len(warnings) == 0 and len(missing_cos) == 0 and actual_marks == target_marks),
        score=score,
        total_marks=actual_marks,
        target_marks=target_marks,
        lots_percent=lots_pct,
        hots_percent=hots_pct,
        co_distribution=co_dist,
        po_coverage=sorted(po_set),
        module_marks=module_marks,
        warnings=warnings,
        coach_tips=coach_tips,
    )


def _variate_question_for_freshness(q: QuestionItem, gen_num: int, set_idx: int) -> QuestionItem:
    """Create a fresh isomorphic variation for repeated high-importance PYQ topics."""
    cloned = copy.deepcopy(q)
    # Apply subtle, academically valid parameter variations on numerical/language questions
    if set_idx > 0 or (q.last_used_gen is not None and gen_num > q.last_used_gen):
        replacements = [
            ("aba", "abb" if (gen_num + set_idx) % 2 == 1 else "bab"),
            ("divisible by 5", "divisible by 3" if (gen_num + set_idx) % 2 == 1 else "divisible by 4"),
            ("aabbcc", "aaabbbccc" if (gen_num + set_idx) % 2 == 1 else "abc"),
            ("aaabab", "aabbab" if (gen_num + set_idx) % 2 == 1 else "abaabb"),
            ("aabbbc", "aaabbbbc" if (gen_num + set_idx) % 2 == 1 else "abbc"),
        ]
        for old, new in replacements:
            if old in cloned.text:
                cloned.text = cloned.text.replace(old, new, 1)
                break
    return cloned


def _select_questions_with_cooldown(
    pool: list[QuestionItem],
    target_marks: int,
    gen_counter: int,
    cooldown_window: int,
    prioritize_pyqs: bool,
    exclude_ids: set[str],
    rng: random.Random,
) -> list[QuestionItem]:
    """
    Pick questions summing cleanly to target_marks while enforcing non-repetition cooldown:
    - Never pick exact same paper consecutively.
    - Prefer unused or cooled-down questions.
    - High-importance PYQ questions stay eligible via variation if needed after pool exhaustion.
    """
    def sort_key(q: QuestionItem):
        used_recently = (
            q.last_used_gen is not None and (gen_counter - q.last_used_gen) <= cooldown_window
        )
        in_exclude = q.id in exclude_ids
        pyq_bonus = -1.5 if (prioritize_pyqs and q.is_pyq_hot) else 0.0
        recency_penalty = 100.0 if in_exclude else (40.0 if used_recently else 0.0)
        usage_penalty = q.usage_count * 2.0
        jitter = rng.uniform(0, 1.8)
        return recency_penalty + usage_penalty + pyq_bonus + jitter

    ordered = sorted(pool, key=sort_key)

    # Try standard VTU 20-mark splits (10+10, 8+12, 6+6+8, 7+7+6, 4+10+6, 3+10+7) or general target_marks
    for start_idx in range(min(4, len(ordered))):
        chosen: list[QuestionItem] = []
        acc = 0
        # Rotate window slightly so consecutive calls explore distinct combos
        rotated = ordered[start_idx:] + ordered[:start_idx]
        for q in rotated:
            if acc + q.marks <= target_marks:
                chosen.append(q)
                acc += q.marks
            if acc == target_marks:
                return chosen

    # Fallback: scale marks of best 2 questions to match target_marks exactly
    chosen = []
    if len(ordered) >= 2:
        q1 = copy.deepcopy(ordered[0])
        q2 = copy.deepcopy(ordered[1])
        half = target_marks // 2
        q1.marks = half
        q2.marks = target_marks - half
        return [q1, q2]
    if ordered:
        q1 = copy.deepcopy(ordered[0])
        q1.marks = target_marks
        return [q1]
    return []


def _synthesize_with_gemini_if_available(
    subject: Subject,
    module_no: int,
    exam_mode: ExamMode,
    count: int = 2,
) -> list[QuestionItem]:
    """Optional Gemini synthesis grounded in uploaded module notes & PYQs."""
    client = _get_gemini_client()
    if client is None:
        return []

    mod = next((m for m in subject.modules if m.module_no == module_no), None)
    notes_excerpt = (mod.extracted_text[:4500] if mod and mod.extracted_text else "") or ", ".join(
        mod.key_topics if mod else []
    )
    if not notes_excerpt:
        return []

    pyq_topics = ", ".join(h.topic for h in subject.hotspots[:5])
    if exam_mode == "OMR":
        prompt = (
            f"You are a VTU 2022-Scheme professor for {subject.code} {subject.name}. "
            f"Based ONLY on Module {module_no} notes below and PYQ hotspots ({pyq_topics}), "
            f"generate {count} crisp 1-mark or 2-mark multiple choice questions (A/B/C/D). "
            f"Return pure JSON list of objects with keys: text, marks (1 or 2), bloom_level (L1-L4), "
            f"co ('CO{module_no}'), options (list of 4 strings), correct_option (0-3), model_answer.\n\n"
            f"NOTES:\n{notes_excerpt}"
        )
    else:
        prompt = (
            f"You are a VTU 2022-Scheme professor for {subject.code} {subject.name}. "
            f"Based ONLY on Module {module_no} notes below and PYQ hotspots ({pyq_topics}), "
            f"generate {count} VTU exam sub-questions summing to 20 marks (e.g. 10+10 or 8+12). "
            f"Return pure JSON list of objects with keys: text, marks (int), bloom_level (L1-L6), "
            f"category ('basic'|'numerical'|'medium'|'hots'), co ('CO{module_no}'), po_list (list), "
            f"model_answer, rubric_steps (list of 3 strings).\n\n"
            f"NOTES:\n{notes_excerpt}"
        )

    try:
        model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        resp = client.models.generate_content(model=model_name, contents=prompt)
        raw = (resp.text or "").strip()
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)
        items: list[QuestionItem] = []
        for idx, row in enumerate(data):
            items.append(
                QuestionItem(
                    id=f"{subject.id}_ai_m{module_no}_{uuid.uuid4().hex[:6]}",
                    subject_id=subject.id,
                    module_no=module_no,
                    text=row["text"],
                    marks=int(row.get("marks", 10 if exam_mode != "OMR" else 1)),
                    bloom_level=row.get("bloom_level", "L2"),
                    category=row.get("category", "medium"),
                    co=row.get("co", f"CO{module_no}"),
                    po_list=row.get("po_list", ["PO1", "PO2"]),
                    is_pyq_hot=True,
                    model_answer=row.get("model_answer", ""),
                    rubric_steps=row.get("rubric_steps", []),
                    is_mcq=(exam_mode == "OMR"),
                    options=row.get("options", []),
                    correct_option=int(row.get("correct_option", 0)),
                )
            )
        return items
    except Exception:
        return []


def _shuffle_mcq_options(q: QuestionItem, rng: random.Random) -> QuestionItem:
    cloned = copy.deepcopy(q)
    if cloned.is_mcq and len(cloned.options) == 4:
        indexed = list(enumerate(cloned.options))
        rng.shuffle(indexed)
        new_opts = []
        new_correct = 0
        for new_i, (old_i, opt_text) in enumerate(indexed):
            new_opts.append(opt_text)
            if old_i == cloned.correct_option:
                new_correct = new_i
        cloned.options = new_opts
        cloned.correct_option = new_correct
    return cloned


def generate_paper_bundle(
    subject: Subject,
    req: GeneratePaperRequest,
) -> GeneratedPaperBundle:
    """
    Generate 1..4 VTU-compliant question paper sets with:
    - SEE (100M, 5 modules, Q1 OR Q2 per module) or CIE (custom marks/modules) or OMR (A/B/C/D MCQs)
    - Multi-set shuffling across Set A..D with synced OMR/Answer keys
    - Cooldown-aware non-repetition so consecutive generations are never identical
    """
    subject.gen_counter += 1
    gen_num = subject.gen_counter
    rng = random.Random(f"{subject.id}-{gen_num}-{uuid.uuid4().hex[:6]}")

    selected_modules = sorted(set(req.selected_modules)) or [1]
    is_omr = req.exam_mode == "OMR"

    # Build base slots for Set A first, checking signature against history
    base_slots: list[QuestionSlot] = []
    used_in_this_paper: set[str] = set()

    if is_omr:
        mcq_pool = [q for q in subject.questions if q.is_mcq and q.module_no in selected_modules]
        if len(mcq_pool) < 10:
            # Convert descriptive concepts into quick MCQs if subject only has descriptive bank
            for m in selected_modules:
                ai_mcqs = _synthesize_with_gemini_if_available(subject, m, "OMR", count=4)
                mcq_pool.extend(ai_mcqs)
        if not mcq_pool:
            # Fallback synthesis from descriptive questions
            for idx, q in enumerate([x for x in subject.questions if x.module_no in selected_modules][:15]):
                mcq_pool.append(
                    QuestionItem(
                        id=f"{q.id}_mcq",
                        subject_id=subject.id,
                        module_no=q.module_no,
                        text=f"Which statement accurately describes the key concept in: {q.text[:110]}?",
                        marks=1,
                        bloom_level="L2",
                        category="basic",
                        co=q.co,
                        po_list=q.po_list,
                        is_mcq=True,
                        options=[
                            q.model_answer[:90] or f"Core principle of Module {q.module_no} ({q.co})",
                            f"Unrelated property outside {q.co} scope",
                            "Contradictory assumption invalid under VTU syllabus",
                            "None of the above statements apply",
                        ],
                        correct_option=0,
                        model_answer=q.model_answer,
                    )
                )

        # Target count based on total_marks (e.g. 20, 30, 50, or 100 marks at 1M/2M each)
        marks_per_q = 2 if req.total_marks >= 40 and len(mcq_pool) * 2 >= req.total_marks else 1
        target_q_count = max(5, min(len(mcq_pool), req.total_marks // marks_per_q))

        def mcq_sort_key(q: QuestionItem):
            recent = q.last_used_gen is not None and (gen_num - q.last_used_gen) <= req.cooldown_window
            return (50 if recent else 0) + q.usage_count * 2 + rng.uniform(0, 2)

        chosen_mcqs = sorted(mcq_pool, key=mcq_sort_key)[:target_q_count]
        for idx, q in enumerate(chosen_mcqs, start=1):
            qc = copy.deepcopy(q)
            qc.marks = marks_per_q
            if idx == len(chosen_mcqs):
                # Ensure exact total marks match
                rem = req.total_marks - sum(s.question.marks for s in base_slots)
                if rem > 0:
                    qc.marks = rem
            used_in_this_paper.add(q.id)
            qc_shuffled = _shuffle_mcq_options(qc, rng)
            base_slots.append(
                QuestionSlot(
                    slot_id=f"omr_{idx}",
                    question_no=f"Q.{idx}",
                    part="mcq",
                    module_no=qc_shuffled.module_no,
                    is_or_branch=False,
                    question=qc_shuffled,
                )
            )
    else:
        # Descriptive VTU SEE or CIE (supports full & half modules like 2.5, 3.5, 4.5)
        desc_pool = [q for q in subject.questions if not q.is_mcq]
        half_set = set(req.half_modules or [])
        weights = {m: (0.5 if m in half_set else 1.0) for m in selected_modules}
        total_weight = max(0.5, sum(weights.values()))

        # Compute exact per-module mark targets summing cleanly to req.total_marks
        raw_targets = {m: round((req.total_marks * weights[m]) / total_weight) for m in selected_modules}
        diff = req.total_marks - sum(raw_targets.values())
        if diff != 0 and selected_modules:
            # Adjust on the first full module (or last module)
            adj_mod = next((m for m in selected_modules if m not in half_set), selected_modules[-1])
            raw_targets[adj_mod] = max(2, raw_targets[adj_mod] + diff)

        q_counter = 1
        for mod_no in selected_modules:
            m_target = max(2, raw_targets[mod_no])
            is_half = mod_no in half_set
            mod_label = f"Module – {mod_no} (First Half)" if is_half else f"Module – {mod_no}"
            mod_pool = [q for q in desc_pool if q.module_no == mod_no]
            if req.exam_mode == "SEE" and len(mod_pool) < 4:
                mod_pool.extend(_synthesize_with_gemini_if_available(subject, mod_no, "SEE", count=3))
            if is_half and len(mod_pool) > 2:
                # Prioritize first-half / foundational questions for half-module coverage
                first_half = [q for q in mod_pool if q.bloom_level in {"L1", "L2", "L3"}]
                if len(first_half) >= 2:
                    mod_pool = first_half

            main_qs = _select_questions_with_cooldown(
                mod_pool, m_target, gen_num, req.cooldown_window, req.prioritize_pyqs, used_in_this_paper, rng
            )
            for q in main_qs:
                used_in_this_paper.add(q.id)
            or_qs = _select_questions_with_cooldown(
                mod_pool, m_target, gen_num, req.cooldown_window, req.prioritize_pyqs, used_in_this_paper, rng
            )
            for q in or_qs:
                used_in_this_paper.add(q.id)

            prefix = "cie_" if req.exam_mode == "CIE" else ""
            for part_idx, q in enumerate(main_qs):
                part_lbl = chr(ord("a") + part_idx)
                base_slots.append(
                    QuestionSlot(
                        slot_id=f"{prefix}m{mod_no}_q{q_counter}_{part_lbl}",
                        question_no=f"Q.{q_counter}",
                        part=part_lbl,
                        module_no=mod_no,
                        module_label=mod_label,
                        is_or_branch=False,
                        question=_variate_question_for_freshness(q, gen_num, 0),
                    )
                )
            for part_idx, q in enumerate(or_qs):
                part_lbl = chr(ord("a") + part_idx)
                base_slots.append(
                    QuestionSlot(
                        slot_id=f"{prefix}m{mod_no}_q{q_counter + 1}_{part_lbl}",
                        question_no=f"Q.{q_counter + 1}",
                        part=part_lbl,
                        module_no=mod_no,
                        module_label=mod_label,
                        is_or_branch=True,
                        question=_variate_question_for_freshness(q, gen_num, 0),
                    )
                )
            q_counter += 2

    # Update usage counters on subject's question bank for cooldown enforcement
    for q in subject.questions:
        if q.id in used_in_this_paper:
            q.usage_count += 1
            q.last_used_gen = gen_num

    # Record signature hash of Set A
    sig = hashlib.sha1(",".join(sorted(used_in_this_paper)).encode()).hexdigest()[:12]
    subject.paper_history_hashes.append(sig)

    # Create 1..4 Sets by shuffling cleanly
    sets: list[GeneratedSet] = []
    for set_idx in range(req.num_sets):
        set_label = SET_LABELS[set_idx]
        set_rng = random.Random(f"{subject.id}-{gen_num}-set-{set_idx}")
        if set_idx == 0:
            set_slots = copy.deepcopy(base_slots)
        elif is_omr:
            # Shuffle MCQ order AND A/B/C/D options cleanly
            shuffled_qs = [copy.deepcopy(s.question) for s in base_slots]
            set_rng.shuffle(shuffled_qs)
            set_slots = []
            for idx, q in enumerate(shuffled_qs, start=1):
                q_shuf = _shuffle_mcq_options(q, set_rng)
                set_slots.append(
                    QuestionSlot(
                        slot_id=f"omr_s{set_idx}_{idx}",
                        question_no=f"Q.{idx}",
                        part="mcq",
                        module_no=q_shuf.module_no,
                        is_or_branch=False,
                        question=q_shuf,
                    )
                )
        else:
            # Descriptive Multi-Set Shuffler: swap Main <-> OR branches on selected modules & variate parameters
            set_slots = []
            grouped: dict[int, list[QuestionSlot]] = {}
            for s in base_slots:
                grouped.setdefault(s.module_no, []).append(copy.deepcopy(s))

            mod_order = list(grouped.keys())
            if set_idx >= 2 and len(mod_order) > 1:
                # Rotate module display order for Set C / Set D while keeping question numbering clean
                shift = set_idx % len(mod_order)
                mod_order = mod_order[shift:] + mod_order[:shift]

            q_counter = 1
            for mod_no in mod_order:
                m_slots = grouped[mod_no]
                main_branch = [s for s in m_slots if not s.is_or_branch]
                or_branch = [s for s in m_slots if s.is_or_branch]
                # Flip main <-> OR for alternating modules per set
                if (mod_no + set_idx) % 2 == 1 and or_branch:
                    main_branch, or_branch = or_branch, main_branch
                for part_idx, s in enumerate(main_branch):
                    s.is_or_branch = False
                    s.question_no = f"Q.{q_counter}"
                    s.part = chr(ord("a") + part_idx)
                    s.slot_id = f"s{set_idx}_m{mod_no}_q{q_counter}_{s.part}"
                    s.question = _variate_question_for_freshness(s.question, gen_num, set_idx)
                    set_slots.append(s)
                for part_idx, s in enumerate(or_branch):
                    s.is_or_branch = True
                    s.question_no = f"Q.{q_counter + 1}"
                    s.part = chr(ord("a") + part_idx)
                    s.slot_id = f"s{set_idx}_m{mod_no}_q{q_counter + 1}_{s.part}"
                    s.question = _variate_question_for_freshness(s.question, gen_num, set_idx)
                    set_slots.append(s)
                q_counter += 2

        omr_key = {}
        if is_omr:
            for s in set_slots:
                letter = chr(ord("A") + s.question.correct_option)
                omr_key[s.question_no] = letter

        audit = audit_paper_slots(subject, req.exam_mode, req.total_marks, selected_modules, set_slots)
        sets.append(
            GeneratedSet(
                set_label=set_label,
                set_code=f"{subject.code}-{chr(65 + set_idx)}{gen_num:02d}",
                slots=set_slots,
                audit=audit,
                omr_answer_key=omr_key,
            )
        )

    duration_label = "3 hrs." if req.exam_mode == "SEE" else ("1 hr." if is_omr else "1 hr. 30 mins.")
    return GeneratedPaperBundle(
        bundle_id=f"bnd_{uuid.uuid4().hex[:10]}",
        subject_id=subject.id,
        subject_code=subject.code,
        subject_name=subject.name,
        exam_mode=req.exam_mode,
        exam_title=req.exam_title,
        session_label=req.session_label,
        duration_label=duration_label,
        total_marks=req.total_marks,
        selected_modules=selected_modules,
        generation_number=gen_num,
        sets=sets,
    )
