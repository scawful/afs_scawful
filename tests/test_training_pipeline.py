"""Comprehensive tests for training pipeline.

Tests data generation, quality scoring, rehearsal buffers, and full pipeline execution.
"""

import json

import pytest

from afs_scawful.generators.base import TrainingSample
from afs_scawful.training.pipeline import DataPipeline, PipelineConfig
from afs_scawful.training.rehearsal import RehearsalBuffer, RehearsalBufferConfig


@pytest.fixture
def sample_jsonl_file(tmp_path):
    """Create a sample JSONL file for pipeline tests."""
    path = tmp_path / "samples.jsonl"
    samples = [
        {"instruction": f"Q{i}", "output": f"A{i}", "input": "", "domain": "test", "source": "test", "quality_score": 0.7}
        for i in range(10)
    ]
    path.write_text("\n".join(json.dumps(s) for s in samples), encoding="utf-8")
    return path


class TestTrainingSample:
    """Test TrainingSample data structure."""

    def test_create_sample(self):
        sample = TrainingSample(
            instruction="Test question",
            input="",
            output="Test answer",
            thinking="Test reasoning",
            domain="test",
            source="test_source"
        )

        assert sample.instruction == "Test question"
        assert sample.output == "Test answer"
        assert sample.domain == "test"

    def test_to_dict(self):
        sample = TrainingSample(
            instruction="Q",
            input="",
            output="A",
            thinking="T",
            domain="d",
            source="s"
        )

        d = sample.to_dict()
        assert isinstance(d, dict)
        assert d["instruction"] == "Q"
        assert d["output"] == "A"

    def test_quality_score_default(self):
        sample = TrainingSample(
            instruction="Q",
            input="",
            output="A",
            thinking="T",
            domain="d",
            source="s"
        )

        # Default quality score should be >= 0
        assert sample.quality_score >= 0.0
        assert sample.quality_score <= 1.0


class TestRehearsalBuffer:
    """Test rehearsal buffer for preventing catastrophic forgetting."""

    def test_create_buffer(self):
        config = RehearsalBufferConfig()
        buffer = RehearsalBuffer(config=config)

        assert buffer.config == config
        assert len(buffer.samples) == 0

    def test_load_from_jsonl(self, tmp_path):
        # Create test JSONL
        jsonl_path = tmp_path / "test.jsonl"
        samples = [
            {"instruction": "Q1", "output": "A1", "thinking": "T1", "domain": "d", "source": "s", "quality_score": 0.8},
            {"instruction": "Q2", "output": "A2", "thinking": "T2", "domain": "d", "source": "s", "quality_score": 0.6},
        ]

        with open(jsonl_path, 'w') as f:
            for s in samples:
                f.write(json.dumps(s) + '\n')

        # Load into buffer
        buffer = RehearsalBuffer()
        loaded = buffer.load_from_jsonl(jsonl_path)

        assert loaded == 2
        assert len(buffer.samples) == 2

    def test_select_top_samples(self):
        buffer = RehearsalBuffer(
            config=RehearsalBufferConfig(top_ratio=0.5, quality_threshold=0.0)
        )

        # Add samples with varying quality
        for i in range(10):
            buffer.samples.append(TrainingSample(
                instruction=f"Q{i}",
                input="",
                output=f"A{i}",
                thinking="T",
                domain="d",
                source="s",
                quality_score=i / 10.0
            ))

        # Select top 50%
        retained = buffer.select_top_samples()

        assert retained == 5
        assert len(buffer.samples) == 5
        # Check that highest quality samples were kept
        assert all(s.quality_score >= 0.5 for s in buffer.samples)

    def test_merge_with_new_data(self):
        # Create buffer with old samples
        buffer = RehearsalBuffer()
        for i in range(5):
            buffer.samples.append(TrainingSample(
                instruction=f"Old{i}",
                input="",
                output=f"A{i}",
                thinking="T",
                domain="d",
                source="old",
                quality_score=0.8
            ))

        # Create new samples
        new_samples = [
            TrainingSample(
                instruction=f"New{i}",
                input="",
                output=f"A{i}",
                thinking="T",
                domain="d",
                source="new",
                quality_score=0.7
            )
            for i in range(10)
        ]

        # Merge with 30% rehearsal ratio
        merged = buffer.merge_with_new_data(new_samples, rehearsal_ratio=0.3, shuffle=False)

        # Should have new samples + some rehearsal samples
        assert len(merged) > len(new_samples)
        # Check that both old and new samples are present
        assert any(s.source == "old" for s in merged)
        assert any(s.source == "new" for s in merged)

    def test_save_and_load(self, tmp_path):
        # Create buffer
        buffer1 = RehearsalBuffer()
        buffer1.samples = [
            TrainingSample(
                instruction="Q",
                input="",
                output="A",
                thinking="T",
                domain="d",
                source="s",
                quality_score=0.9
            )
        ]

        # Save
        save_path = tmp_path / "buffer.jsonl"
        saved = buffer1.save(save_path)
        assert saved == 1

        # Load into new buffer
        buffer2 = RehearsalBuffer()
        loaded = buffer2.load_from_jsonl(save_path)
        assert loaded == 1
        assert buffer2.samples[0].instruction == "Q"


class TestTrainingPipeline:
    """Test full training pipeline."""

    @pytest.mark.slow
    def test_pipeline_basic_flow(self, tmp_path, sample_jsonl_file):
        # Create basic pipeline config
        config = PipelineConfig(
            input_paths=[sample_jsonl_file],
            output_dir=tmp_path,
            expand_vocab=False,
            extract_entities=False,
            score_quality=False,
            apply_phase1_augment=False,
            apply_phase2_augment=False,
            deduplicate=False,
            split_data=False,
        )

        # Run pipeline
        pipeline = DataPipeline(config)
        result = pipeline.run()

        assert result.input_count > 0
        assert result.output_count > 0

    @pytest.mark.slow
    def test_pipeline_with_quality_filtering(self, tmp_path, sample_jsonl_file):
        config = PipelineConfig(
            input_paths=[sample_jsonl_file],
            output_dir=tmp_path,
            min_quality_score=0.7,
            expand_vocab=False,
            extract_entities=False,
            apply_phase1_augment=False,
            apply_phase2_augment=False,
            deduplicate=False,
            split_data=False,
        )

        pipeline = DataPipeline(config)
        result = pipeline.run()

        # Should filter some samples
        assert result.output_count <= result.input_count


@pytest.mark.integration
class TestIntegration:
    """Integration tests for full workflows."""

    @pytest.mark.slow
    def test_full_training_workflow(self, tmp_path):
        """Test complete workflow: generate → process → train-ready."""

        # 1. Generate samples
        samples = [
            TrainingSample(
                instruction=f"Question {i}",
                input="",
                output=f"Answer {i}",
                thinking="Reasoning",
                domain="test",
                source="integration_test",
                quality_score=0.5 + (i * 0.1)
            )
            for i in range(10)
        ]

        # 2. Save to JSONL
        raw_path = tmp_path / "raw.jsonl"
        with open(raw_path, 'w') as f:
            for s in samples:
                f.write(json.dumps(s.to_dict()) + '\n')

        # 3. Process through pipeline
        output_dir = tmp_path / "processed"
        config = PipelineConfig(
            input_paths=[raw_path],
            output_dir=output_dir,
            min_quality_score=0.0,
            expand_vocab=False,
            extract_entities=False,
            score_quality=False,
            apply_phase1_augment=False,
            apply_phase2_augment=False,
            deduplicate=False,
        )

        pipeline = DataPipeline(config)
        result = pipeline.run()

        # 4. Verify outputs
        assert result.output_count > 0
        assert (output_dir / "train.jsonl").exists()
        assert (output_dir / "val.jsonl").exists()

    @pytest.mark.slow
    def test_rehearsal_workflow(self, tmp_path):
        """Test rehearsal buffer workflow."""

        # 1. Create v1 data
        v1_samples = [
            TrainingSample(
                instruction=f"V1 Q{i}",
                input="",
                output=f"V1 A{i}",
                thinking="T",
                domain="d",
                source="v1",
                quality_score=0.9
            )
            for i in range(20)
        ]

        v1_path = tmp_path / "v1.jsonl"
        with open(v1_path, 'w') as f:
            for s in v1_samples:
                f.write(json.dumps(s.to_dict()) + '\n')

        # 2. Build rehearsal buffer
        buffer = RehearsalBuffer(config=RehearsalBufferConfig(top_ratio=0.3))
        buffer.load_from_jsonl(v1_path, version="v1")
        buffer.select_top_samples()

        rehearsal_path = tmp_path / "rehearsal.jsonl"
        buffer.save(rehearsal_path)

        # 3. Create v2 data
        v2_samples = [
            TrainingSample(
                instruction=f"V2 Q{i}",
                input="",
                output=f"V2 A{i}",
                thinking="T",
                domain="d",
                source="v2",
                quality_score=0.8
            )
            for i in range(30)
        ]

        # 4. Merge with rehearsal
        merged = buffer.merge_with_new_data(v2_samples, rehearsal_ratio=0.3)

        # 5. Verify mix
        assert len(merged) > len(v2_samples)
        v1_count = sum(1 for s in merged if s.source == "v1")
        v2_count = sum(1 for s in merged if s.source == "v2")
        assert v1_count > 0
        assert v2_count > 0


# Property-based tests
@pytest.mark.slow
class TestProperties:
    """Property-based tests for invariants."""

    def test_pipeline_output_smaller_or_equal(self, tmp_path, sample_jsonl_file):
        """Pipeline should never increase sample count (only filter/dedupe)."""

        config = PipelineConfig(
            input_paths=[sample_jsonl_file],
            output_dir=tmp_path,
            min_quality_score=0.0,
            expand_vocab=False,
            extract_entities=False,
            score_quality=False,
            apply_phase1_augment=False,  # No augmentation to ensure this property
            apply_phase2_augment=False,
            deduplicate=False,
        )

        pipeline = DataPipeline(config)
        result = pipeline.run()

        assert result.output_count <= result.input_count

    def test_quality_scores_bounded(self):
        """Quality scores should always be in [0, 1]."""

        for _ in range(100):
            sample = TrainingSample(
                instruction="Q",
                input="",
                output="A",
                thinking="T",
                domain="d",
                source="s"
            )

            assert 0.0 <= sample.quality_score <= 1.0


@pytest.mark.parametrize("split", [True, False])
def test_training_only_transforms(tmp_path, monkeypatch, split):
    raw = tmp_path / "raw.jsonl"
    buffer = tmp_path / "buffer.jsonl"
    rows = [
        dict(instruction=f"Write a routine to load {i}", output=f"\tLDA #{i}\n\tRTS",
             domain="asm", sample_id=str(i), source="fixture", quality_score=0.8)
        for i in range(10)
    ]
    raw.write_text("\n".join(map(json.dumps, rows)))
    buffer.write_text("\n".join(map(json.dumps, [
        *rows, dict(rows[0], output="NOP", source="replay", sample_id="replay"),
    ])))
    pipeline = DataPipeline(PipelineConfig(
        input_paths=[raw], output_dir=tmp_path, rehearsal_buffer_path=buffer,
        split_data=split, deduplicate=False, score_quality=False, extract_entities=False,
        phase1_paraphrase_count=1,
    ))
    fitted = set()
    fit = pipeline._expand_tokenizer

    def capture(samples):
        fitted.update(s.sample_id for s in samples)
        fit(samples)

    monkeypatch.setattr(pipeline, "_expand_tokenizer", capture)
    result = pipeline.run()
    parts = {k: list(map(json.loads, p.read_text().splitlines()))
             for k, p in result.output_paths.items()}
    train = parts["train_jsonl" if split else "all_jsonl"]
    held = parts.get("val_jsonl", []) + parts.get("test_jsonl", [])
    assert len(held) == (2 if split else 0)
    assert all(s["source"] == "fixture" for s in held)
    assert result.rehearsal_count == 1 and "replay" in fitted
    assert fitted.isdisjoint(s["sample_id"] for s in held)
    parents = [s["_metadata"]["parent_id"] for s in train if "parent_id" in s["_metadata"]]
    assert len(parents) == result.augmented_count == (17 if split else 21)
    assert set(parents) == fitted
    assert result.output_count == len(train) + len(held)


def test_dedup_keeps_distinct_assembly_operands(tmp_path):
    pipeline = DataPipeline(PipelineConfig(output_dir=tmp_path))
    samples = [
        TrainingSample(instruction="Load", output=f"LDA #{i}\nRTS", domain="asm")
        for i in (1, 2, 1)
    ]
    assert pipeline._deduplicate(samples) == samples[:2]


def test_pipeline_cli_export_and_status(tmp_path, sample_jsonl_file):
    import subprocess
    import sys
    from pathlib import Path

    cli = Path(__file__).resolve().parents[1] / "src/afs_scawful/cli/pipeline.py"
    subprocess.run([
        sys.executable, str(cli), "run", "--input", str(sample_jsonl_file),
        "--output", str(tmp_path), "--skip-dedupe", "--skip-scoring",
        "--skip-entities", "--skip-vocab", "--quiet",
    ], check=True)
    status = subprocess.check_output([
        sys.executable, str(cli), "status", "--dir", str(tmp_path),
    ], text=True)
    assert "Output samples: 10" in status
    assert len((tmp_path / "train.jsonl").read_text().splitlines()) == 8
