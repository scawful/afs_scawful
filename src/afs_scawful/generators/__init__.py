"""Training data generators hosted in afs-scawful."""

from .base import (
    BaseGenerator,
    GenerationResult,
    TrainingSample,
    clean_instruction,
    clean_sample_instruction,
    is_malformed_output,
    read_jsonl,
    write_jsonl,
)

__all__ = [
    "BaseGenerator",
    "AsmAugmentConfig",
    "AsmAugmentGenerator",
    "DocSectionConfig",
    "DocSectionGenerator",
    "GenerationResult",
    "TrainingSample",
    "clean_instruction",
    "clean_sample_instruction",
    "is_malformed_output",
    "read_jsonl",
    "write_jsonl",
]

def __getattr__(name: str):
    if name in {"DocSectionConfig", "DocSectionGenerator"}:
        from . import doc_sections
        return getattr(doc_sections, name)
    if name in {"AsmAugmentConfig", "AsmAugmentGenerator"}:
        from . import asm_augment
        return getattr(asm_augment, name)
    if name in {
        "CotConfig", "CotFormat", "CotGenerator", "GeminiClient", "LLMClient", "format_cot_sample",
    }:
        from . import cot as _cot
        return getattr(_cot, name)
    if name in {"CleaningStats", "clean_dataset", "clean_sample"}:
        from . import data_cleaner as _dc
        return getattr(_dc, name)
    if name in {
        "APIBackend", "HuggingFaceBackend", "LlamaCppBackend", "MLXBackend", "ModelBackend",
        "ModelGenerator", "ModelGeneratorConfig", "ModelType", "available_backends",
    }:
        from . import model_generator as _mg
        return getattr(_mg, name)
    raise AttributeError(name)
