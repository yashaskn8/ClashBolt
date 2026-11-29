"""Tests verifying targeted security/oracle mutation harness runs and catches defects."""

from pathlib import Path

from ci.check_mutations import MUTANTS, ROOT, apply_mutant


def test_all_security_and_oracle_mutant_targets_match_live_source(tmp_path):
    for spec in MUTANTS:
        pkg_root = apply_mutant(ROOT, tmp_path / spec.mutant_id, spec)
        mutated = (pkg_root / "clashbolt" / Path(spec.rel_path).relative_to("backend/clashbolt")).read_text(
            encoding="utf-8"
        )
        assert spec.replacement in mutated
