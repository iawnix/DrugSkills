"""Tests for ultra-large library inspection, curation, exact-boundary sharding, and 3D ligand prep."""

from __future__ import annotations

import shutil
from pathlib import Path

from cadd_kit.core import mollib


SAMPLE_CSV = """\
smile,IAWID
CC1CN(C2CCNCC2)CC(C)O1,MOL_01
CC1CN(C2CCNCC2)CC(C)O1,MOL_01_DUP
NC1=NCC(CO)S1.[Na+],MOL_02
CCc1nc(CN(C)c2ncc3cn[nH]c3n2)no1,MOL_03
Cc1ccc2c(c1)CC(C(=O)O)N2,MOL_04
INVALID(((SMILES,MOL_BAD
c1ccccc1,MOL_TINY
"""


def test_inspect_and_curate_library(tmp_path: Path):
    src = tmp_path / "lib.csv"
    src.write_text(SAMPLE_CSV, encoding="utf-8")

    info = mollib.inspect_library(str(src))
    assert info["total_records"] == 7
    assert info["detected_smiles_col"] == "smile"
    assert info["detected_id_col"] == "IAWID"

    out = tmp_path / "curated.csv"
    cur = mollib.curate_library(str(src), str(out), rule="agrochemical", deduplicate=True, strip_salts=True)
    assert cur["stats"]["dropped_invalid"] == 1
    assert cur["stats"]["dropped_duplicate"] == 1
    assert cur["stats"]["kept_rows"] >= 3
    assert out.exists()


def test_shard_library_exact_boundaries(tmp_path: Path):
    # Test both exact multiple (10 / 5 = 2 shards) and non-multiple (11 / 5 = 3 shards)
    for n_rows, expected_shards in [(10, 2), (11, 3), (5, 1)]:
        src = tmp_path / f"in_{n_rows}.csv"
        lines = ["smile,IAWID"] + [f"CCCC,M{i}" for i in range(n_rows)]
        src.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res = mollib.shard_library(str(src), str(tmp_path / f"shards_{n_rows}"), shard_size=5)
        assert res["shard_count"] == expected_shards
        assert res["total_rows_written"] == n_rows


def test_prepare_ligands_3d_openbabel_and_ligprep(tmp_path: Path):
    src = tmp_path / "small.csv"
    src.write_text(
        "smile,IAWID\n"
        "CCc1nc(CN(C)c2ncc3cn[nH]c3n2)no1,IAW0001\n"
        "Cc1ccc2c(c1)CC(C(=O)O)N2,IAW0002\n",
        encoding="utf-8",
    )

    if shutil.which("obabel"):
        ob_res = mollib.prepare_ligands_3d(
            str(src),
            str(tmp_path / "ob_out"),
            backend="openbabel",
            output_format="pdbqt",
            ph=7.0,
        )
        assert ob_res["prepared_count"] == 2
        assert Path(ob_res["manifest_path"]).exists()

    lp_res = mollib.prepare_ligands_3d(
        str(src),
        str(tmp_path / "lp_out"),
        backend="ligprep",
        profile_name="pbs_gpu",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    assert lp_res["job"]["status"] == "rendered"
    assert "ligprep -epik" in Path(lp_res["job"]["script_path"]).read_text(encoding="utf-8")
