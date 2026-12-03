from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field


ExamFormat = Literal["descriptive", "omr"]
ExamMode = Literal["SEE", "CIE", "OMR"]
QuestionCategory = Literal["basic", "numerical", "medium", "hots"]
BloomLevel = Literal["L1", "L2", "L3", "L4", "L5", "L6"]


class ModuleNote(BaseModel):
    module_no: int
    title: str
    summary: str = ""
    key_topics: list[str] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)
    char_count: int = 0
    extracted_text: str = ""


class PYQRecord(BaseModel):
    filename: str
    session: str
    extracted_questions: int = 0
    raw_preview: str = ""


class PYQHotspot(BaseModel):
    topic: str
    frequency: int
    modules: list[int] = Field(default_factory=list)
    weight: float = 1.0


class QuestionItem(BaseModel):
    id: str
    subject_id: str
    module_no: int
    text: str
    marks: int = 10
    bloom_level: BloomLevel = "L2"
    category: QuestionCategory = "medium"
    co: str = "CO1"
    po_list: list[str] = Field(default_factory=lambda: ["PO1", "PO2"])
    is_pyq_hot: bool = False
    pyq_frequency: int = 0
    pyq_sessions: list[str] = Field(default_factory=list)
    has_diagram: bool = False
    diagram_data_url: Optional[str] = None
    model_answer: str = ""
    rubric_steps: list[str] = Field(default_factory=list)
    # OMR / MCQ support
    is_mcq: bool = False
    options: list[str] = Field(default_factory=list)
    correct_option: int = 0
    # Cooldown / history tracking
    usage_count: int = 0
    last_used_gen: Optional[int] = None


class Subject(BaseModel):
    id: str
    year: int = 3
    semester: int = 5
    code: str
    name: str
    scheme: str = "2022 Scheme"
    default_format: ExamFormat = "descriptive"
    co_descriptions: dict[str, str] = Field(default_factory=dict)
    modules: list[ModuleNote] = Field(default_factory=list)
    pyqs: list[PYQRecord] = Field(default_factory=list)
    hotspots: list[PYQHotspot] = Field(default_factory=list)
    questions: list[QuestionItem] = Field(default_factory=list)
    gen_counter: int = 0
    paper_history_hashes: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class CreateSubjectRequest(BaseModel):
    year: int = 3
    semester: int = 5
    code: str
    name: str
    default_format: ExamFormat = "descriptive"
    module_count: int = 5


class GeneratePaperRequest(BaseModel):
    subject_id: str
    exam_mode: ExamMode = "SEE"
    total_marks: int = 100
    selected_modules: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    half_modules: list[int] = Field(default_factory=list)
    module_coverage: Optional[float] = None
    num_sets: int = Field(default=1, ge=1, le=4)
    exam_title: str = "Fifth Semester B.E./B.Tech. Degree Examination"
    session_label: str = "Dec.2026 / Jan.2027"
    include_answer_key: bool = True
    prioritize_pyqs: bool = True
    cooldown_window: int = 2


class QuestionSlot(BaseModel):
    slot_id: str
    question_no: str  # e.g. "Q.1", "Q.2"
    part: str  # "a", "b", "c", or "mcq"
    module_no: int
    module_label: Optional[str] = None
    is_or_branch: bool = False
    question: QuestionItem


class ComplianceAudit(BaseModel):
    is_compliant: bool
    score: int  # 0-100
    total_marks: int
    target_marks: int
    lots_percent: float
    hots_percent: float
    co_distribution: dict[str, int]
    po_coverage: list[str]
    module_marks: dict[str, int]
    warnings: list[str] = Field(default_factory=list)
    coach_tips: list[str] = Field(default_factory=list)


class GeneratedSet(BaseModel):
    set_label: str  # "Set A", "Set B", ...
    set_code: str
    slots: list[QuestionSlot]
    audit: ComplianceAudit
    omr_answer_key: dict[str, str] = Field(default_factory=dict)


class GeneratedPaperBundle(BaseModel):
    bundle_id: str
    subject_id: str
    subject_code: str
    subject_name: str
    exam_mode: ExamMode
    exam_title: str
    session_label: str
    duration_label: str
    total_marks: int
    selected_modules: list[int]
    generation_number: int
    sets: list[GeneratedSet]
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class AuditManualRequest(BaseModel):
    subject_id: str
    exam_mode: ExamMode = "SEE"
    target_marks: int = 100
    selected_modules: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    slots: list[QuestionSlot]


class UpdateQuestionDiagramRequest(BaseModel):
    diagram_data_url: Optional[str] = None
    text: Optional[str] = None
    marks: Optional[int] = None
    bloom_level: Optional[BloomLevel] = None


class VisualContentMetrics(BaseModel):
    ink_coverage_pct: float = 0.0
    text_line_density: float = 0.0
    diagram_detected: bool = False
    active_zones: int = 0
    brightness_mean: float = 255.0


class EvaluatePageRequest(BaseModel):
    subject_id: str
    bundle_id: Optional[str] = None
    set_label: str = "Set A"
    usn: str = "1VT22CS001"
    page_number: int = 1
    mode: ExamFormat = "descriptive"
    lenient_concept_mode: bool = True
    image_base64: Optional[str] = None
    demo_transcript: Optional[str] = None
    visual_metrics: Optional[VisualContentMetrics] = None


class BookletPageInput(BaseModel):
    page_number: int = 1
    image_base64: Optional[str] = None
    demo_transcript: Optional[str] = None
    visual_metrics: Optional[VisualContentMetrics] = None


class EvaluateBookletRequest(BaseModel):
    subject_id: str
    bundle_id: Optional[str] = None
    set_label: str = "Set A"
    usn: str = "1VT22CS001"
    mode: ExamFormat = "descriptive"
    lenient_concept_mode: bool = True
    pages: list[BookletPageInput] = Field(default_factory=list)


class QuestionScoreItem(BaseModel):
    question_ref: str
    co: str
    max_marks: float
    awarded_marks: float
    answer_complexity: str = "Basic (L1–L2)"
    pages_spanned: str = "Page 1"
    concept_match: str
    diagram_status: str = "Not required"
    feedback: str
    confidence: float = 0.92


class PageEvaluationResult(BaseModel):
    eval_id: str
    subject_id: str
    usn: str
    page_number: int
    mode: ExamFormat
    engine_used: str
    detected_usn: str
    extracted_summary: str
    question_scores: list[QuestionScoreItem]
    page_total: float
    page_max: float
    content_analytics: dict = Field(default_factory=dict)
    flagged_for_review: bool = False
    flag_reason: str = ""
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())


class OverrideScoreRequest(BaseModel):
    question_ref: str
    new_marks: float
