"""Tests for structure auditing, pocket box extraction, receptor prep, and AF3/Boltz/ColabFold specs."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from cadd_kit.core import structure


SAMPLE_PDB = """\
ATOM      1  N   ALA A   1      10.000  10.000  10.000  1.00 20.00           N
ATOM      2  CA  ALA A   1      11.000  10.000  10.000  1.00 20.00           C
ATOM      3  C   ALA A   1      12.000  10.500  10.000  1.00 20.00           C
ATOM      4  N   GLY A   2      13.200  10.500  10.000  1.00 20.00           N
ATOM      5  CA  GLY A   2      14.200  11.000  10.000  1.00 20.00           C
ATOM      6  N   VAL A   8      15.000  12.000  10.000  1.00 20.00           N
ATOM      7  CA  VAL A   8      16.000  12.500  10.000  1.00 20.00           C
HETATM    8  P1  IHP A 901      10.000  12.000  12.000  1.00 20.00           P
HETATM    9  C1  JAI A 902      12.000  12.000  12.000  1.00 20.00           C
HETATM   10  O1  JAI A 902      14.000  14.000  14.000  1.00 20.00           O
HETATM   11  O   HOH A 999      20.000  20.000  20.000  1.00 20.00           O
END
"""


def test_audit_detects_missing_loop_and_cofactor(tmp_path: Path):
    pdb = tmp_path / "test.pdb"
    pdb.write_text(SAMPLE_PDB, encoding="utf-8")

    audit = structure.audit_structure(str(pdb))
    assert len(audit["protein_chains"]) == 1
    assert len(audit["missing_loops"]) == 1
    assert audit["missing_loops"][0]["missing_start"] == 3
    assert audit["missing_loops"][0]["missing_end"] == 7
    assert any(c["resname"] == "IHP" for c in audit["cofactors_detected"])
    assert audit["water_atoms"] == 1


def test_extract_pocket_box_and_prepare_receptor(tmp_path: Path):
    pdb = tmp_path / "test.pdb"
    pdb.write_text(SAMPLE_PDB, encoding="utf-8")

    lig_out = tmp_path / "ref_jai.pdb"
    box = structure.extract_pocket_box(
        str(pdb),
        ligand_resname="JAI",
        padding=5.0,
        min_size=20.0,
        extract_ligand_path=str(lig_out),
    )
    assert box["center"] == {"x": 13.0, "y": 13.0, "z": 13.0}
    assert box["size"] == {"x": 20.0, "y": 20.0, "z": 20.0}
    assert lig_out.exists()

    rec_out = tmp_path / "rec.pdbqt"
    prep = structure.prepare_receptor(
        str(pdb),
        str(rec_out),
        keep_resnames=["IHP"],
        exclude_resnames=["JAI"],
        output_format="pdbqt",
    )
    assert Path(prep["output_path"]).exists()
    assert "IHP" in prep["kept_cofactors"]
    assert "JAI" in prep["removed_resnames"]


def test_structure_prediction_specs_af3_boltz_colabfold(tmp_path: Path):
    seqs = [{"id": "A", "sequence": "MKTLLV"}, {"id": "B", "sequence": "ELPIAR"}]
    ligs = [{"id": "L", "smiles": "CC(=O)O"}]

    af3 = structure.submit_structure_prediction(
        backend="alphafold3",
        name="coi1_demo",
        protein_sequences=seqs,
        ligands=ligs,
        out_dir=str(tmp_path / "af3"),
        profile_name="ssh_hpc_af3",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    af3_json = json.loads(Path(af3["input_spec_path"]).read_text(encoding="utf-8"))
    assert af3_json["dialect"] == "alphafold3"
    assert len(af3_json["sequences"]) == 3
    af3_pbs = Path(af3["job"]["script_path"]).read_text(encoding="utf-8")
    assert "--model_dir=/opt/alphafold3/models" in af3_pbs
    assert "--db_dir=/opt/alphafold3/dbs" in af3_pbs
    assert "activate_alphafold3.sh" in af3_pbs

    boltz = structure.submit_structure_prediction(
        backend="boltz",
        name="coi1_boltz",
        protein_sequences=seqs,
        ligands=ligs,
        out_dir=str(tmp_path / "boltz"),
        profile_name="pbs_gpu",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    boltz_yaml = yaml.safe_load(Path(boltz["input_spec_path"]).read_text(encoding="utf-8"))
    assert boltz_yaml["version"] == 1
    assert len(boltz_yaml["sequences"]) == 3

    cf = structure.submit_structure_prediction(
        backend="colabfold",
        name="coi1_cf",
        protein_sequences=seqs,
        out_dir=str(tmp_path / "cf"),
        profile_name="local",
        dry_run=True,
        state_dir=str(tmp_path / "state"),
    )
    fasta = Path(cf["input_spec_path"]).read_text(encoding="utf-8")
    assert "MKTLLV:ELPIAR" in fasta
