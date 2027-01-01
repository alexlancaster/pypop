import copy
import pickle
import xml.etree.ElementTree as ET
from configparser import ConfigParser
from io import StringIO
from pathlib import Path

import numpy as np
import pytest
from base import in_temp_dir  # noqa: F401

from PyPop import hardyweinberg
from PyPop.datatypes import Genotype, Genotypes
from PyPop.haplo import (
    _EMHAPLOFREQ_FALLBACK_SEPARATORS,
    Emhaplofreq,
    Haplostats,
    _select_emhaplofreq_separator,
)
from PyPop.hardyweinberg import (
    HardyWeinberg,
    HardyWeinbergGuoThompson,
    _chen_statistic,
)
from PyPop.popanalysis import Main
from PyPop.utils import GENOTYPE_SEPARATOR, StringMatrix, XMLOutputStream
from PyPop.xslt import format_number_fixed_width  # noqa: F401

HAPLOSTATS_CONTROL = {
    "max_iter": 5000,
    "min_posterior": 0.000000001,
    "tol": 0.00001,
    "insert_batch_size": 2,
    "random_start": 0,
    "verbose": 0,
    "max_haps_limit": 10000,
}


def _build_allele_count(locus_data):
    counts = {}
    for a1, a2 in locus_data:
        counts[a1] = counts.get(a1, 0) + 1
        counts[a2] = counts.get(a2, 0) + 1
    return (counts, 2 * len(locus_data), 0, 0)


def _build_two_locus_matrix(rows, loci=("A", "B")):
    matrix = StringMatrix(len(rows), list(loci))
    for idx, row in enumerate(rows):
        for locus, pair in zip(loci, row):
            matrix[idx, locus] = pair
    return matrix


def _run_emhaplofreq_xml(matrix, locus_keys, num_init_cond=5):
    buf = StringIO()
    stream = XMLOutputStream(buf)
    haplo = Emhaplofreq(matrix, stream=stream, testMode=True)
    haplo.serializeStart()
    haplo.estHaplotypes(locusKeys=locus_keys, numInitCond=num_init_cond)
    haplo.serializeEnd()
    return ET.fromstring(buf.getvalue())


def test_genotype_preserves_order_and_unphased_equality():
    g1 = Genotype("02:01", "01:01")
    g2 = Genotype("01:01", "02:01")

    # Input allele order is preserved rather than silently sorted.
    assert g1.allele1 == "02:01"
    assert g1.allele2 == "01:01"
    assert g1.alleles == ("02:01", "01:01")
    assert g1[0] == "02:01"
    assert g1[1] == "01:01"
    assert g1[-1] == "01:01"
    assert g1[:] == ("02:01", "01:01")
    assert len(g1) == 2
    assert "02:01" in g1
    assert g1.index("01:01") == 1
    assert g1.count("02:01") == 1
    assert tuple(g1) == ("02:01", "01:01")
    a1, a2 = g1
    assert (a1, a2) == ("02:01", "01:01")
    assert g1.phased is False
    assert g1.phase_set is None
    assert not g1.is_homozygote()

    # Unphased genotypes compare equal and hash identically regardless of order.
    assert g1 == g2
    assert hash(g1) == hash(g2)
    assert g1 != ("02:01", "01:01")

    # as_unphased() yields canonical sorted order without mutating the original.
    canonical = g1.as_unphased()
    assert canonical.alleles == ("01:01", "02:01")
    assert canonical == g1 == g2
    assert g1.alleles == ("02:01", "01:01")
    assert canonical.as_unphased() is canonical

    hom = Genotype("01~01", "01~01")
    assert hom.is_homozygote()
    assert repr(hom) == "Genotype('01~01', '01~01')"
    assert repr(g1) == "Genotype('02:01', '01:01')"

    # Genotype is immutable and has no instance __dict__.
    assert not hasattr(g1, "__dict__")
    with pytest.raises(AttributeError, match="immutable"):
        g1.allele1 = "03:01"
    with pytest.raises(AttributeError, match="immutable"):
        del g1._alleles

    # Genotype is defined in PyPop.datatypes and also imported in hardyweinberg.
    assert hardyweinberg.Genotype is Genotype


def test_genotype_phased_unknown_and_partially_resolved_phase():
    # Phased genotypes (e.g. VCF 02:01|01:01 vs 01:01|02:01) preserve order in
    # equality and hashing.
    p1 = Genotype("02:01", "01:01", phased=True)
    p2 = Genotype("01:01", "02:01", phased=True)
    u1 = Genotype("02:01", "01:01", phased=False)

    assert p1.phased is True
    assert p1.phase_set is None
    assert p1.alleles == ("02:01", "01:01")
    assert p1 == Genotype("02:01", "01:01", phased=True)
    assert hash(p1) == hash(Genotype("02:01", "01:01", phased=True))
    assert p1 != p2
    assert p1 != u1
    assert p2 != u1
    assert repr(p1) == "Genotype('02:01', '01:01', phased=True)"

    # Homozygotes still preserve phase metadata in equality.
    assert Genotype("01:01", "01:01", phased=True) != Genotype(
        "01:01", "01:01", phased=False
    )

    # Partially resolved phase using phase_set (e.g. VCF PS block ID).
    ps_a = Genotype("02:01", "01:01", phased=True, phase_set=10042)
    ps_a_same = Genotype("02:01", "01:01", phased=True, phase_set=10042)
    ps_a_flipped = Genotype("01:01", "02:01", phased=True, phase_set=10042)
    ps_b = Genotype("02:01", "01:01", phased=True, phase_set=20084)

    assert ps_a.phased is True
    assert ps_a.phase_set == 10042
    assert ps_a == ps_a_same
    assert hash(ps_a) == hash(ps_a_same)
    assert ps_a != ps_a_flipped
    assert ps_a != ps_b
    assert ps_a != p1
    assert repr(ps_a) == "Genotype('02:01', '01:01', phased=True, phase_set=10042)"

    # Unknown phase (phased=None) preserves allele order without assuming
    # unphased equivalence.
    unk1 = Genotype("02:01", "01:01", phased=None)
    unk2 = Genotype("01:01", "02:01", phased=None)
    assert unk1.phased is None
    assert unk1.phase_set is None
    assert unk1 == Genotype("02:01", "01:01", phased=None)
    assert hash(unk1) == hash(Genotype("02:01", "01:01", phased=None))
    assert unk1 != unk2
    assert unk1 != u1
    assert unk1 != p1
    assert repr(unk1) == "Genotype('02:01', '01:01', phased=None)"

    # Explicit conversion to canonical unphased form agrees across all phase states.
    expected_unphased = Genotype("01:01", "02:01", phased=False)
    for g in (p1, p2, u1, ps_a, ps_a_flipped, ps_b, unk1, unk2):
        converted = g.as_unphased()
        assert converted == expected_unphased
        assert converted.alleles == ("01:01", "02:01")
        assert converted.phased is False
        assert converted.phase_set is None


def test_genotype_phase_validation_errors():
    with pytest.raises(TypeError, match="phased must be a bool or None"):
        Genotype("01:01", "02:01", phased="yes")

    with pytest.raises(TypeError, match="phased must be a bool or None"):
        Genotype("01:01", "02:01", phased=1)

    with pytest.raises(ValueError, match="phase_set can only be specified"):
        Genotype("01:01", "02:01", phased=False, phase_set=100)

    with pytest.raises(ValueError, match="phase_set can only be specified"):
        Genotype("01:01", "02:01", phased=None, phase_set="block1")

    with pytest.raises(TypeError):
        Genotype("01:01", "02:01", phased=True, phase_set=["unhashable"])


@pytest.mark.parametrize(
    "genotype",
    [
        Genotype("B~2", "A~1"),
        Genotype("B~2", "A~1", phased=True),
        Genotype("B~2", "A~1", phased=True, phase_set="block-1"),
        Genotype("B~2", "A~1", phased=None),
    ],
)
def test_genotype_pickle_and_deepcopy(genotype):
    unpickled = pickle.loads(pickle.dumps(genotype))
    copied = copy.deepcopy(genotype)

    for restored in (unpickled, copied):
        assert isinstance(restored, Genotype)
        assert restored == genotype
        assert restored.alleles == genotype.alleles
        assert restored.phased is genotype.phased
        assert restored.phase_set == genotype.phase_set


def test_genotypes_and_stringmatrix_use_genotype():
    matrix = StringMatrix(3, ["A", "B"], extraList=["ID"])
    matrix[0, "ID"] = "S1"
    matrix[1, "ID"] = "S2"
    matrix[2, "ID"] = "S3"
    matrix[0, "A"] = Genotype("02~01", "01~01")
    matrix[1, "A"] = ("03~01", "01~01")
    matrix[2, "A"] = ("02~01", "02~01")
    matrix[0, "B"] = ("08~01", "07~01")
    matrix[1, "B"] = ("07~01", "07~01")
    matrix[2, "B"] = ("08~01", "09~01")

    # Assigning a Genotype preserves its original allele order in StringMatrix.
    assert matrix["A"] == [
        ["02~01", "01~01"],
        ["03~01", "01~01"],
        ["02~01", "02~01"],
    ]

    # getGenotypes returns order-preserving Genotype objects for single & multi-locus keys.
    locus_a = matrix.getGenotypes("A")
    assert [g.alleles for g in locus_a] == [
        ("02~01", "01~01"),
        ("03~01", "01~01"),
        ("02~01", "02~01"),
    ]
    multi = matrix.getGenotypes("A:B")
    assert len(multi) == 3
    assert multi[0][0].alleles == ("02~01", "01~01")
    assert multi[0][1].alleles == ("08~01", "07~01")

    with pytest.raises(KeyError):
        matrix.getGenotypes("MISSING")
    with pytest.raises(KeyError):
        matrix.getGenotypes("ID")

    # Adapted StringMatrix methods handle delimiter-containing alleles, preserve
    # column order, and work cleanly even when extraList metadata columns exist.
    assert matrix.getUniqueAlleles("A") == ["01~01", "02~01", "03~01"]
    int_matrix = matrix.convertToInts()
    assert [g.alleles for g in int_matrix.getGenotypes("A")] == [
        (2, 1),
        (3, 1),
        (2, 2),
    ]
    assert int_matrix.flattenCols() == [2, 3, 2, 1, 1, 2, 2, 1, 2, 1, 1, 3]
    # Subject 0: het at A & B (2 pairs); Subject 1: het at A only (1 pair);
    # Subject 2: het at B only (1 pair).
    assert matrix.countPairs() == [2, 1, 1]
    assert int_matrix.countPairs() == [2, 1, 1]

    genotypes = Genotypes(matrix=matrix)
    locus_data = genotypes.getLocusDataAt("A")
    assert all(isinstance(g, Genotype) for g in locus_data)
    assert [g.alleles for g in locus_data] == [
        ("02~01", "01~01"),
        ("03~01", "01~01"),
        ("02~01", "02~01"),
    ]
    assert genotypes.getLocusData()["A"] == locus_data


def test_stringmatrix_haplotype_pairs_and_unique_haplos():
    # Same 5-subject dataset as test_CountPairs_Small / test_Haplostats_PyPopStringMatrix
    geno = StringMatrix(5, ["DRB", "B"])
    geno[0, "DRB"] = ("4", "11")
    geno[1, "DRB"] = ("2", "7")
    geno[2, "DRB"] = ("1", "13")
    geno[3, "DRB"] = ("7", "7")
    geno[4, "DRB"] = ("8", "11")
    geno[0, "B"] = ("62", "61")
    geno[1, "B"] = ("7", "44")
    geno[2, "B"] = ("27", "62")
    geno[3, "B"] = ("7", "44")
    geno[4, "B"] = ("51", "55")

    pairs = geno.getHaplotypePairs()
    assert [len(p) for p in pairs] == geno.countPairs() == [2, 2, 2, 1, 2]
    assert pairs[0] == [
        (("4", "62"), ("11", "61")),
        (("4", "61"), ("11", "62")),
    ]
    assert pairs[3] == [(("7", "7"), ("7", "44"))]

    assert geno.getUniqueHaplos() == [
        ("1", "27"),
        ("1", "62"),
        ("2", "7"),
        ("2", "44"),
        ("4", "61"),
        ("4", "62"),
        ("7", "7"),
        ("7", "44"),
        ("8", "51"),
        ("8", "55"),
        ("11", "51"),
        ("11", "55"),
        ("11", "61"),
        ("11", "62"),
        ("13", "27"),
        ("13", "62"),
    ]

    # Test missing-allele filtering, homozygotes, extra metadata, 3 loci, and delimiters.
    mat = StringMatrix(4, ["A", "B", "C"], extraList=["ID"])
    mat[0, "ID"] = "S1"
    mat[1, "ID"] = "S2"
    mat[2, "ID"] = "S3"
    mat[3, "ID"] = "S4"
    # S1: homozygous at all 3 loci -> 1 pair, 1 unique haplotype
    mat[0, "A"] = ("01~01", "01~01")
    mat[0, "B"] = ("07~01", "07~01")
    mat[0, "C"] = ("03~01", "03~01")
    # S2: heterozygous at all 3 loci -> 4 pairs, 8 unique haplotypes
    mat[1, "A"] = ("01~01", "02~01")
    mat[1, "B"] = ("07~01", "08~01")
    mat[1, "C"] = ("03~01", "04~01")
    # S3: missing at locus B -> excluded when untypedAllele="****"
    mat[2, "A"] = ("09~01", "10~01")
    mat[2, "B"] = ("****", "07~01")
    mat[2, "C"] = ("03~01", "04~01")
    # S4: heterozygous at 1 locus -> 1 pair
    mat[3, "A"] = ("01~01", "01~01")
    mat[3, "B"] = ("07~01", "07~01")
    mat[3, "C"] = ("03~01", "05~01")

    assert len(mat.getGenotypes("A", untypedAllele="****")) == 4
    assert len(mat.getGenotypes("B", untypedAllele="****")) == 3
    assert len(mat.getGenotypes("A:B:C", untypedAllele="****")) == 3

    complete_pairs = mat.getHaplotypePairs(untypedAllele="****")
    assert [len(p) for p in complete_pairs] == mat.countPairs(untypedAllele="****")
    assert [len(p) for p in complete_pairs] == [1, 4, 1]
    assert complete_pairs[0] == [
        (("01~01", "07~01", "03~01"), ("01~01", "07~01", "03~01"))
    ]

    haplos_ab = mat.getUniqueHaplos("A:B", untypedAllele="****")
    assert haplos_ab == [
        ("01~01", "07~01"),
        ("01~01", "08~01"),
        ("02~01", "07~01"),
        ("02~01", "08~01"),
    ]
    assert ("09~01", "****") not in haplos_ab

    # Single-locus getUniqueHaplos aligns with getUniqueAlleles.
    assert mat.getUniqueHaplos("A", untypedAllele="****") == [
        ("01~01",),
        ("02~01",),
        ("09~01",),
        ("10~01",),
    ]


@pytest.mark.parametrize(
    ("allele_a", "allele_b", "allele_c"),
    [
        ("01~01", "02~01", "03~01~02"),
        ("01:01", "02:01", "03:01:02"),
        ("A~B:C", "D-E/F", "G*H I"),
        ("~~", "~~~", "~~~~"),
    ],
)
def test_hardyweinberg_arbitrary_allele_delimiters(allele_a, allele_b, allele_c):
    # Rename baseline alleles to delimiter-containing strings while preserving
    # sort order (allele_a < allele_b < allele_c) so all statistics match.
    assert allele_a < allele_b < allele_c

    base_pairs = (
        [("A", "A")] * 10
        + [("A", "B")] * 12
        + [("B", "B")] * 8
        + [("A", "C")] * 4
        + [("B", "C")] * 3
        + [("C", "C")] * 1
    )
    mapping = {"A": allele_a, "B": allele_b, "C": allele_c}
    delim_pairs = [(mapping[x], mapping[y]) for x, y in base_pairs]

    hw_base = HardyWeinberg(
        locusData=base_pairs,
        alleleCount=_build_allele_count(base_pairs),
        lumpBelow=5,
        flagChenTest=1,
    )
    hw_delim = HardyWeinberg(
        locusData=delim_pairs,
        alleleCount=_build_allele_count(delim_pairs),
        lumpBelow=5,
        flagChenTest=1,
    )

    assert hw_delim.totalHomsObs == hw_base.totalHomsObs
    assert hw_delim.totalHetsObs == hw_base.totalHetsObs
    assert hw_delim.totalHomsExp == pytest.approx(hw_base.totalHomsExp)
    assert hw_delim.totalHetsExp == pytest.approx(hw_base.totalHetsExp)
    assert hw_delim.HWChisq == pytest.approx(hw_base.HWChisq)
    assert hw_delim.HWChisqPval == pytest.approx(hw_base.HWChisqPval)
    assert hw_delim.lumpedObservedGenotypes == hw_base.lumpedObservedGenotypes
    assert hw_delim.lumpedExpectedGenotypes == pytest.approx(
        hw_base.lumpedExpectedGenotypes
    )

    for g_base, pval_base in hw_base.chenPvalByGenotype.items():
        g_delim = Genotype(mapping[g_base[0]], mapping[g_base[1]])
        assert hw_delim.chenPvalByGenotype[g_delim] == pytest.approx(pval_base)

    for g_base, chi_base in hw_base.chisqByGenotype.items():
        g_delim = Genotype(mapping[g_base[0]], mapping[g_base[1]])
        assert hw_delim.chisqByGenotype[g_delim] == pytest.approx(chi_base)
        assert hw_delim.pvalByGenotype[g_delim] == pytest.approx(
            hw_base.pvalByGenotype[g_base]
        )

    # Verify XML serialization preserves exact allele identifiers and counts.
    buf = StringIO()
    hw_delim.serializeTo(XMLOutputStream(buf))
    root = ET.fromstring(buf.getvalue())
    table_counts = {
        Genotype(el.attrib["row"], el.attrib["col"]): int(el.find("observed").text)
        for el in root.findall("./genotypetable/genotype")
    }
    assert table_counts == {
        Genotype(allele_a, allele_a): 10,
        Genotype(allele_a, allele_b): 12,
        Genotype(allele_b, allele_b): 8,
        Genotype(allele_a, allele_c): 4,
        Genotype(allele_b, allele_c): 3,
        Genotype(allele_c, allele_c): 1,
    }


def test_hardyweinberg_unsorted_and_lumped_genotypes():
    # Lumped genotypes from Genotypes.getLocusDataAt should be canonical
    # Genotype objects so permutations merge cleanly.
    matrix = StringMatrix(6, ["A"])
    matrix[0, "A"] = ("01~01", "02~01")
    matrix[1, "A"] = ("02~01", "03~01")
    matrix[2, "A"] = ("02~01", "02~01")
    matrix[3, "A"] = ("02~01", "02~01")
    matrix[4, "A"] = ("02~01", "02~01")
    matrix[5, "A"] = ("02~01", "02~01")

    genotypes = Genotypes(matrix=matrix)
    locus_data = genotypes.getLocusDataAt("A", lumpValue=1)
    allele_count = genotypes.getAlleleCountAt("A", lumpValue=1)

    assert all(isinstance(g, Genotype) for g in locus_data)
    assert locus_data.count(Genotype("02~01", "lump")) == 2

    hw = HardyWeinberg(locusData=locus_data, alleleCount=allele_count, lumpBelow=1)
    assert hw.observedGenotypeCounts[Genotype("02~01", "lump")] == 2
    assert hw.observedGenotypeCounts[Genotype("02~01", "02~01")] == 4
    assert sum(hw.observedGenotypeCounts.values()) == 6

    # Raw unsorted tuples passed directly to HardyWeinberg should also merge.
    unsorted_data = [
        ("lump", "02~01"),
        ("02~01", "lump"),
        ("02~01", "02~01"),
        ("02~01", "02~01"),
    ]
    hw_direct = HardyWeinberg(
        locusData=unsorted_data,
        alleleCount=_build_allele_count(unsorted_data),
        lumpBelow=1,
    )
    assert hw_direct.observedGenotypeCounts[Genotype("02~01", "lump")] == 2
    assert hw_direct.observedGenotypeCounts[Genotype("02~01", "02~01")] == 2


def test_hardyweinberg_normalizes_phased_unknown_and_reversed_alleles():
    # Hardy-Weinberg equilibrium treats 0104/0203 and 0203/0104 as the same
    # unphased genotype regardless of input allele order or phase metadata.
    baseline_data = [
        Genotype("0104", "0104"),
        Genotype("0104", "0203"),
        Genotype("0104", "0203"),
        Genotype("0104", "0203"),
        Genotype("0104", "0203"),
        Genotype("0203", "0203"),
    ]
    mixed_phase_and_order_data = [
        Genotype("0104", "0104", phased=True, phase_set=10),
        Genotype("0203", "0104", phased=True, phase_set=10),
        Genotype("0104", "0203", phased=True, phase_set=20),
        Genotype("0203", "0104", phased=False),
        Genotype("0203", "0104", phased=None),
        Genotype("0203", "0203", phased=None),
    ]

    hw_base = HardyWeinberg(
        locusData=baseline_data,
        alleleCount=_build_allele_count(baseline_data),
        lumpBelow=1,
        flagChenTest=1,
    )
    hw_mixed = HardyWeinberg(
        locusData=mixed_phase_and_order_data,
        alleleCount=_build_allele_count(mixed_phase_and_order_data),
        lumpBelow=1,
        flagChenTest=1,
    )

    assert hw_mixed.observedGenotypeCounts == hw_base.observedGenotypeCounts
    assert hw_mixed.observedGenotypeCounts[Genotype("0104", "0203")] == 4
    assert hw_mixed.observedGenotypeCounts[Genotype("0203", "0104")] == 4
    assert hw_mixed.HWChisq == pytest.approx(hw_base.HWChisq)
    assert hw_mixed.HWChisqPval == pytest.approx(hw_base.HWChisqPval)
    assert hw_mixed.chenPvalByGenotype[Genotype("0104", "0203")] == pytest.approx(
        hw_base.chenPvalByGenotype[Genotype("0104", "0203")]
    )

    # XML genotype table and Guo-Thompson flattened matrix agree identically.
    buf_base, buf_mixed = StringIO(), StringIO()
    hw_base.serializeTo(XMLOutputStream(buf_base))
    hw_mixed.serializeTo(XMLOutputStream(buf_mixed))
    assert buf_mixed.getvalue() == buf_base.getvalue()

    hw_gt = HardyWeinbergGuoThompson(
        locusData=mixed_phase_and_order_data,
        alleleCount=_build_allele_count(mixed_phase_and_order_data),
        testing=True,
    )
    hw_gt.generateFlattenedMatrix()
    assert hw_gt.flattenedMatrix == [1, 4, 1]


def test_guothompson_flattened_matrix_with_tilde_alleles():
    locus_data = [
        ("01~01", "01~01"),
        ("01~01", "02~01"),
        ("02~01", "01~01"),
        ("02~01", "02~01"),
        ("02~01", "03~01~02"),
        ("03~01~02", "03~01~02"),
    ]
    hw_gt = HardyWeinbergGuoThompson(
        locusData=locus_data,
        alleleCount=_build_allele_count(locus_data),
        runMCMCTest=1,
        runPlainMCTest=1,
        dememorizationSteps=100,
        samplingNum=50,
        samplingSize=50,
        monteCarloSteps=1000,
        testing=True,
    )

    buf = StringIO()
    hw_gt.dumpTable("A", XMLOutputStream(buf))

    assert hw_gt.flattenedMatrix == [1, 2, 1, 0, 1, 1]
    assert hw_gt.flattenedMatrixNames == [
        Genotype("01~01", "01~01"),
        Genotype("01~01", "02~01"),
        Genotype("02~01", "02~01"),
        Genotype("01~01", "03~01~02"),
        Genotype("02~01", "03~01~02"),
        Genotype("03~01~02", "03~01~02"),
    ]
    assert hw_gt.totalGametes == 6

    root = ET.fromstring(f"<root>{buf.getvalue()}</root>")
    assert len(root.findall("./hardyweinbergGuoThompson")) == 2


def test_chen_statistic_accepts_genotype_and_tuple_with_tilde():
    allele_freqs = {"01~01": 0.5, "02~01": 0.5}
    counts = {
        Genotype("01~01", "01~01"): 3,
        Genotype("01~01", "02~01"): 4,
        Genotype("02~01", "02~01"): 3,
    }
    stat_geno = _chen_statistic(Genotype("01~01", "02~01"), allele_freqs, counts, 20)
    stat_rev_geno = _chen_statistic(
        Genotype("02~01", "01~01", phased=True), allele_freqs, counts, 20
    )
    stat_tuple = _chen_statistic(("01~01", "02~01"), allele_freqs, counts, 20)
    stat_rev_tuple = _chen_statistic(("02~01", "01~01"), allele_freqs, counts, 20)
    assert stat_geno == pytest.approx(stat_rev_geno)
    assert stat_geno == pytest.approx(stat_tuple)
    assert stat_geno == pytest.approx(stat_rev_tuple)


def test_select_emhaplofreq_separator():
    # Normal alleles without GENOTYPE_SEPARATOR reuse GENOTYPE_SEPARATOR directly.
    normal = [["01:01", "02:01", "07:01", "08:01"]]
    assert _select_emhaplofreq_separator(normal) == GENOTYPE_SEPARATOR

    # Alleles containing GENOTYPE_SEPARATOR fall back to an unused control byte.
    with_tilde = [["01~01", "02~01", "07~01", "08~01"]]
    sep = _select_emhaplofreq_separator(with_tilde)
    assert sep == _EMHAPLOFREQ_FALLBACK_SEPARATORS[0]
    assert sep != GENOTYPE_SEPARATOR

    # If the first fallback separator is also present, pick the next unused one.
    with_first_fallback = [[f"01~{_EMHAPLOFREQ_FALLBACK_SEPARATORS[0]}", "02"]]
    assert (
        _select_emhaplofreq_separator(with_first_fallback)
        == _EMHAPLOFREQ_FALLBACK_SEPARATORS[1]
    )

    # Exhausting all candidate separators raises ValueError.
    all_used = "".join((GENOTYPE_SEPARATOR, *_EMHAPLOFREQ_FALLBACK_SEPARATORS))
    with pytest.raises(ValueError, match="collision-free"):
        _select_emhaplofreq_separator([[all_used, all_used]])


@pytest.mark.parametrize(
    ("a_map", "b_map"),
    [
        (
            {"A1": "01~01", "A2": "02~01"},
            {"B1": "07~01", "B2": "08~01"},
        ),
        (
            {"A1": "01:01", "A2": "02:01"},
            {"B1": "07:01", "B2": "08:01"},
        ),
        (
            {"A1": "A~B:C", "A2": "D*E/F"},
            {"B1": "G-H~I", "B2": "J~K~L"},
        ),
        (
            {"A1": "~~1", "A2": "~~2"},
            {"B1": "~~~1", "B2": "~~~2"},
        ),
    ],
)
def test_emhaplofreq_arbitrary_allele_delimiters(a_map, b_map):
    base_rows = (
        [(("A1", "A1"), ("B1", "B1"))] * 6
        + [(("A1", "A2"), ("B1", "B2"))] * 5
        + [(("A2", "A1"), ("B2", "B1"))] * 3
        + [(("A2", "A2"), ("B2", "B2"))] * 4
        + [(("A1", "A2"), ("B1", "B1"))] * 2
    )
    delim_rows = [
        ((a_map[a1], a_map[a2]), (b_map[b1], b_map[b2]))
        for (a1, a2), (b1, b2) in base_rows
    ]

    root_base = _run_emhaplofreq_xml(_build_two_locus_matrix(base_rows), "A:B")
    root_delim = _run_emhaplofreq_xml(_build_two_locus_matrix(delim_rows), "A:B")

    for tag in ("uniquepheno", "uniquegeno", "haplocount"):
        assert root_delim.find(f".//{tag}").text == root_base.find(f".//{tag}").text

    assert float(root_delim.find(".//loglikelihood[@role='no-ld']").text) == (
        pytest.approx(float(root_base.find(".//loglikelihood[@role='no-ld']").text))
    )
    assert float(root_delim.find(".//haplotypefreq/loglikelihood").text) == (
        pytest.approx(float(root_base.find(".//haplotypefreq/loglikelihood").text))
    )

    # Check haplotype frequencies mapped back to baseline names.
    base_haplos = {
        el.attrib["name"]: float(el.find("frequency").text)
        for el in root_base.findall(".//haplotypefreq/haplotype")
    }
    delim_haplos = {
        el.attrib["name"]: float(el.find("frequency").text)
        for el in root_delim.findall(".//haplotypefreq/haplotype")
    }
    assert len(delim_haplos) == len(base_haplos)
    for base_name, base_freq in base_haplos.items():
        a_allele, b_allele = base_name.split(GENOTYPE_SEPARATOR)
        expected_name = f"{a_map[a_allele]}{GENOTYPE_SEPARATOR}{b_map[b_allele]}"
        assert delim_haplos[expected_name] == pytest.approx(base_freq)

    # Check allelepair LD entries preserve full, untruncated allele names.
    base_pairs = {
        (el.attrib["first"], el.attrib["second"]): (
            float(el.find("observed").text),
            float(el.find("expected").text),
            float(el.find("diseq").text),
            float(el.find("norm_dij").text),
        )
        for el in root_base.findall(".//linkagediseq/loci/allelepair")
    }
    delim_pairs = {
        (el.attrib["first"], el.attrib["second"]): (
            float(el.find("observed").text),
            float(el.find("expected").text),
            float(el.find("diseq").text),
            float(el.find("norm_dij").text),
        )
        for el in root_delim.findall(".//linkagediseq/loci/allelepair")
    }
    assert len(delim_pairs) == len(base_pairs)
    for (a_allele, b_allele), stats in base_pairs.items():
        assert delim_pairs[(a_map[a_allele], b_map[b_allele])] == pytest.approx(stats)

    # Check summary LD statistics match exactly.
    for stat_tag in ("ALD_1_2", "ALD_2_1", "wn", "dprime", "dsummary"):
        assert float(root_delim.find(f".//linkagediseq/summary/{stat_tag}").text) == (
            pytest.approx(
                float(root_base.find(f".//linkagediseq/summary/{stat_tag}").text)
            )
        )


def test_emhaplofreq_three_loci_and_all_pairwise_with_tilde():
    rows = [
        (("01~01", "01~01"), ("07~01", "07~01"), ("15~01", "15~01")),
        (("01~01", "02~01"), ("07~01", "08~01"), ("15~01", "03~01")),
        (("02~01", "02~01"), ("08~01", "08~01"), ("03~01", "03~01")),
        (("01~01", "02~01"), ("07~01", "07~01"), ("15~01", "03~01")),
        (("01~01", "01~01"), ("07~01", "08~01"), ("15~01", "15~01")),
    ]
    matrix = _build_two_locus_matrix(rows, loci=("A", "B", "C"))

    # 3-locus haplotype estimation
    root_3 = _run_emhaplofreq_xml(matrix, "A:B:C")
    assert root_3.find(".//haplotypefreq/condition").attrib["role"] == "converged"
    haplo_names = [
        el.attrib["name"] for el in root_3.findall(".//haplotypefreq/haplotype")
    ]
    assert "01~01~07~01~15~01" in haplo_names
    assert "02~01~08~01~03~01" in haplo_names

    # allPairwise LD across all 3 locus pairs
    buf = StringIO()
    haplo = Emhaplofreq(matrix, stream=XMLOutputStream(buf), testMode=True)
    haplo.serializeStart()
    haplo.allPairwise(
        numInitCond=5,
        numPermutations=0,
        numPermuInitCond=5,
        haploSuppressFlag=0,
        haplosToShow=["A:B", "B:C"],
    )
    haplo.serializeEnd()
    root_pw = ET.fromstring(buf.getvalue())
    groups = root_pw.findall("./group")
    assert len(groups) == 3
    for group in groups:
        assert group.find(".//haplotypefreq/condition").attrib["role"] == "converged"
        for pair_el in group.findall(".//linkagediseq/loci/allelepair"):
            assert "~" in pair_el.attrib["first"]
            assert "~" in pair_el.attrib["second"]


def test_emhaplofreq_max_allele_length_check():
    # Exact NAME_LEN - 2 (20 chars) succeeds; 21 chars triggers max-allele-length-exceeded.
    ok_allele = "A" * 18 + "~1"
    too_long_allele = "A" * 19 + "~1"

    ok_matrix = _build_two_locus_matrix(
        [((ok_allele, ok_allele), ("07~01", "07~01"))] * 3
    )
    ok_root = _run_emhaplofreq_xml(ok_matrix, "A:B")
    assert ok_root.find("./group").attrib.get("role") is None
    assert ok_root.find(".//haplotypefreq/condition").attrib["role"] == "converged"

    long_matrix = _build_two_locus_matrix(
        [((too_long_allele, too_long_allele), ("07~01", "07~01"))] * 3
    )
    long_root = _run_emhaplofreq_xml(long_matrix, "A:B")
    assert long_root.find("./group").attrib["role"] == "max-allele-length-exceeded"


@pytest.mark.parametrize(
    ("a_map", "b_map"),
    [
        (
            {"1": "01~01", "2": "02~01", "3": "03~01"},
            {"10": "07~01", "20": "08~01", "30": "09~01"},
        ),
        (
            {"1": "01:01", "2": "02:01", "3": "03:01"},
            {"10": "07:01", "20": "08:01", "30": "09:01"},
        ),
        (
            {"1": "A~B:C", "2": "D*E/F", "3": "G-H I"},
            {"10": "J~K~1", "20": "L~M~2", "30": "N~O~3"},
        ),
    ],
)
def test_haplostats_arbitrary_allele_delimiters(a_map, b_map):
    base_rows = [
        (("1", "2"), ("10", "20")),
        (("2", "1"), ("20", "10")),
        (("1", "1"), ("10", "10")),
        (("2", "3"), ("20", "30")),
        (("3", "3"), ("30", "30")),
        (("1", "3"), ("10", "30")),
    ]
    delim_rows = [
        ((a_map[a1], a_map[a2]), (b_map[b1], b_map[b2]))
        for (a1, a2), (b1, b2) in base_rows
    ]

    buf_base = StringIO()
    hs_base = Haplostats(
        _build_two_locus_matrix(base_rows), stream=XMLOutputStream(buf_base)
    )
    hs_base.serializeStart()
    res_base = hs_base.estHaplotypes(
        locusKeys="A:B", control=HAPLOSTATS_CONTROL, numInitCond=5, testMode=True
    )
    hs_base.serializeEnd()

    buf_delim = StringIO()
    hs_delim = Haplostats(
        _build_two_locus_matrix(delim_rows), stream=XMLOutputStream(buf_delim)
    )
    hs_delim.serializeStart()
    res_delim = hs_delim.estHaplotypes(
        locusKeys="A:B", control=HAPLOSTATS_CONTROL, numInitCond=5, testMode=True
    )
    hs_delim.serializeEnd()

    # Compare convergence, log-likelihood, counts, frequencies, and LD stats.
    assert res_delim[0] == res_base[0] == 1  # converge
    assert res_delim[1] == pytest.approx(res_base[1])  # lnlike
    assert res_delim[2] == res_base[2]  # n_u_hap
    assert res_delim[3] == res_base[3]  # n_hap_pairs
    np.testing.assert_allclose(res_delim[4], res_base[4])  # hap_prob
    assert res_delim[12] == pytest.approx(res_base[12])  # dprime
    assert res_delim[13] == pytest.approx(res_base[13])  # Wn
    assert res_delim[14] == pytest.approx(res_base[14])  # ALD_1_2
    assert res_delim[15] == pytest.approx(res_base[15])  # ALD_2_1

    # Returned haplotype array keeps intact delimiter-containing allele strings.
    expected_hap = np.array([[a_map[a], b_map[b]] for a, b in res_base[11]], dtype="O")
    np.testing.assert_array_equal(res_delim[11], expected_hap)

    # XML output retains GENOTYPE_SEPARATOR at the serialization boundary.
    root_delim = ET.fromstring(buf_delim.getvalue())
    xml_names = [
        el.attrib["name"] for el in root_delim.findall(".//haplotypefreq/haplotype")
    ]
    assert xml_names == [
        f"{row[0]}{GENOTYPE_SEPARATOR}{row[1]}" for row in expected_hap
    ]


def test_haplostats_three_loci_and_all_pairwise_with_tilde():
    rows = [
        (("01~01", "02~01"), ("07~01", "08~01"), ("15~01", "03~01")),
        (("01~01", "01~01"), ("07~01", "07~01"), ("15~01", "15~01")),
        (("02~01", "02~01"), ("08~01", "08~01"), ("03~01", "03~01")),
        (("01~01", "02~01"), ("07~01", "07~01"), ("15~01", "03~01")),
    ]
    matrix = _build_two_locus_matrix(rows, loci=("A", "B", "C"))
    control_3 = {**HAPLOSTATS_CONTROL, "insert_batch_size": 3}

    buf_3 = StringIO()
    hs_3 = Haplostats(matrix, stream=XMLOutputStream(buf_3), testMode=True)
    hs_3.serializeStart()
    res_3 = hs_3.estHaplotypes(
        locusKeys="A:B:C", control=control_3, numInitCond=1, testMode=True
    )
    hs_3.serializeEnd()
    assert res_3[0] == 1
    assert res_3[11].shape[1] == 3
    assert ["01~01", "07~01", "15~01"] in res_3[11].tolist()

    buf_pw = StringIO()
    hs_pw = Haplostats(matrix, stream=XMLOutputStream(buf_pw), testMode=True)
    hs_pw.serializeStart()
    hs_pw.allPairwise(control=HAPLOSTATS_CONTROL, numInitCond=1)
    hs_pw.serializeEnd()
    root_pw = ET.fromstring(buf_pw.getvalue())
    assert len(root_pw.findall("./group")) == 3


def test_end_to_end_pypop_with_tilde_alleles():
    config = ConfigParser()
    config.read_dict(
        {
            "ParseGenotypeFile": {"validSampleFields": "*A_1\n*A_2\n*B_1\n*B_2"},
            "HardyWeinberg": {"lumpBelow": "1", "chenChisq": "1"},
            "HardyWeinbergGuoThompsonMonteCarlo": {"monteCarloSteps": "1000"},
            "Emhaplofreq": {"lociToEstHaplo": "A:B", "numInitCond": "5"},
            "Haplostats": {"lociToEstHaplo": "A:B", "numInitCond": "1"},
        }
    )

    pop_contents = (
        "A_1\tA_2\tB_1\tB_2\n"
        "01~01\t01~01\t07~01\t07~01\n"
        "01~01\t02~01\t07~01\t08~01\n"
        "02~01\t01~01\t08~01\t07~01\n"
        "02~01\t02~01\t08~01\t08~01\n"
        "01~01\t03~01~02\t07~01\t09~01\n"
        "03~01~02\t02~01\t09~01\t08~01\n"
    )
    with open("tilde_alleles.pop", "w") as f:
        f.write(pop_contents)

    xsl_path = str(Path(hardyweinberg.__file__).parent / "xslt" / "text.xsl")
    app = Main(
        config=config,
        xslFilename=xsl_path,
        fileName="tilde_alleles.pop",
        version="test",
        testMode=True,
    )
    xml_path = app.getXmlOutPath()
    txt_path = app.getTxtOutPath()

    tree = ET.parse(xml_path)
    root = tree.getroot()

    # Hardy-Weinberg genotype table for locus A
    locus_a = root.find(".//locus[@name='A']")
    hw_genotypes = {
        (el.attrib["row"], el.attrib["col"]): int(el.find("observed").text)
        for el in locus_a.findall("./hardyweinberg/genotypetable/genotype")
    }
    assert hw_genotypes[("01~01", "01~01")] == 1
    assert hw_genotypes[("02~01", "01~01")] == 2
    assert hw_genotypes[("02~01", "02~01")] == 1
    assert hw_genotypes[("03~01~02", "01~01")] == 1
    assert hw_genotypes[("03~01~02", "02~01")] == 1
    assert hw_genotypes[("03~01~02", "03~01~02")] == 0

    # Emhaplofreq XML preserves full allele names in allelepair and converges.
    em_group = root.find(".//emhaplofreq/group[@loci='A:B']")
    assert em_group.find(".//haplotypefreq/condition").attrib["role"] == "converged"
    em_allelepairs = {
        (el.attrib["first"], el.attrib["second"])
        for el in em_group.findall(".//linkagediseq/loci/allelepair")
    }
    assert ("01~01", "07~01") in em_allelepairs
    assert ("03~01~02", "09~01") in em_allelepairs

    # Haplostats XML converges and emits haplotype frequencies and LD summary.
    hs_group = root.find(".//haplostats/group[@loci='A:B']")
    assert hs_group.find(".//haplotypefreq/condition").attrib["role"] == "converged"
    assert hs_group.find(".//linkagediseq/summary/dprime") is not None

    # Text output generated via XSLT includes the tilde-containing allele names.
    with open(txt_path) as f:
        txt_output = f.read()
    assert "03~01~02" in txt_output
