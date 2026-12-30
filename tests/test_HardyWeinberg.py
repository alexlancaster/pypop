import copy
import pickle
import xml.etree.ElementTree as ET
from configparser import ConfigParser
from io import StringIO

import pytest
from base import in_temp_dir  # noqa: F401

from PyPop.datatypes import Genotypes
from PyPop.hardyweinberg import (
    Genotype,
    HardyWeinberg,
    HardyWeinbergGuoThompson,
    _chen_statistic,
)
from PyPop.popanalysis import Main
from PyPop.utils import StringMatrix, XMLOutputStream


def _build_allele_count(locus_data):
    counts = {}
    for a1, a2 in locus_data:
        counts[a1] = counts.get(a1, 0) + 1
        counts[a2] = counts.get(a2, 0) + 1
    return (counts, 2 * len(locus_data), 0, 0)


def test_genotype_canonical_ordering_and_properties():
    g1 = Genotype("02:01", "01:01")
    g2 = Genotype("01:01", "02:01")

    assert g1 == g2
    assert g1 == ("01:01", "02:01")
    assert hash(g1) == hash(g2) == hash(("01:01", "02:01"))
    assert g1.allele1 == "01:01"
    assert g1.allele2 == "02:01"
    assert tuple(g1) == ("01:01", "02:01")
    a1, a2 = g1
    assert (a1, a2) == ("01:01", "02:01")
    assert not g1.is_homozygote()

    hom = Genotype("01~01", "01~01")
    assert hom.is_homozygote()
    assert repr(hom) == "Genotype('01~01', '01~01')"


def test_genotype_pickle_and_deepcopy():
    g = Genotype("B~2", "A~1")
    unpickled = pickle.loads(pickle.dumps(g))
    copied = copy.deepcopy(g)

    assert isinstance(unpickled, Genotype)
    assert isinstance(copied, Genotype)
    assert unpickled == g
    assert copied == g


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
    # Unsorted input pairs (such as produced by alleleLump) should merge into
    # one canonical genotype count rather than splitting across permutations.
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

    # Confirm lumpValue=1 yields both ("lump", "02~01") and ("02~01", "lump").
    assert ("lump", "02~01") in locus_data
    assert ("02~01", "lump") in locus_data

    hw = HardyWeinberg(locusData=locus_data, alleleCount=allele_count, lumpBelow=1)
    assert hw.observedGenotypeCounts[Genotype("02~01", "lump")] == 2
    assert hw.observedGenotypeCounts[Genotype("02~01", "02~01")] == 4
    assert sum(hw.observedGenotypeCounts.values()) == 6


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
    stat_tuple = _chen_statistic(("01~01", "02~01"), allele_freqs, counts, 20)
    assert stat_geno == pytest.approx(stat_tuple)


def test_end_to_end_pypop_hardyweinberg_with_tilde_alleles():
    config = ConfigParser()
    config.read_dict(
        {
            "ParseGenotypeFile": {"validSampleFields": "*A_1\n*A_2"},
            "HardyWeinberg": {"lumpBelow": "1", "chenChisq": "1"},
            "HardyWeinbergGuoThompsonMonteCarlo": {"monteCarloSteps": "1000"},
        }
    )

    pop_contents = (
        "A_1\tA_2\n"
        "01~01\t01~01\n"
        "01~01\t02~01\n"
        "02~01\t01~01\n"
        "02~01\t02~01\n"
        "01~01\t03~01~02\n"
        "03~01~02\t02~01\n"
    )
    with open("tilde_alleles.pop", "w") as f:
        f.write(pop_contents)

    app = Main(config=config, fileName="tilde_alleles.pop", version="test")
    xml_path = app.getXmlOutPath()

    tree = ET.parse(xml_path)
    root = tree.getroot()
    hw_genotypes = {
        (el.attrib["row"], el.attrib["col"]): int(el.find("observed").text)
        for el in root.findall(".//hardyweinberg/genotypetable/genotype")
    }
    assert hw_genotypes[("01~01", "01~01")] == 1
    assert hw_genotypes[("02~01", "01~01")] == 2
    assert hw_genotypes[("02~01", "02~01")] == 1
    assert hw_genotypes[("03~01~02", "01~01")] == 1
    assert hw_genotypes[("03~01~02", "02~01")] == 1
    assert hw_genotypes[("03~01~02", "03~01~02")] == 0
