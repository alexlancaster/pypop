# This file is part of PyPop

# Copyright (C) 2003-2006.
# The Regents of the University of California (Regents). All Rights Reserved.

# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2, or (at your option)
# any later version.

# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# General Public License for more details.

# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA
# 02111-1307, USA.

# IN NO EVENT SHALL REGENTS BE LIABLE TO ANY PARTY FOR DIRECT,
# INDIRECT, SPECIAL, INCIDENTAL, OR CONSEQUENTIAL DAMAGES, INCLUDING
# LOST PROFITS, ARISING OUT OF THE USE OF THIS SOFTWARE AND ITS
# DOCUMENTATION, EVEN IF REGENTS HAS BEEN ADVISED OF THE POSSIBILITY
# OF SUCH DAMAGE.

# REGENTS SPECIFICALLY DISCLAIMS ANY WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS
# FOR A PARTICULAR PURPOSE. THE SOFTWARE AND ACCOMPANYING
# DOCUMENTATION, IF ANY, PROVIDED HEREUNDER IS PROVIDED "AS
# IS". REGENTS HAS NO OBLIGATION TO PROVIDE MAINTENANCE, SUPPORT,
# UPDATES, ENHANCEMENTS, OR MODIFICATIONS.

"""Data structures storing genotype and allele count data."""

import re
import string
from collections.abc import Sequence

from PyPop import logger


class Genotype(Sequence):
    """Immutable representation of a diploid genotype with optional phase metadata.

    .. versionadded:: 1.5.0

    Stores a pair of allele identifiers ``(allele1, allele2)`` in their original
    input order without relying on a string delimiter, and records phasing state
    explicitly so callers can represent:

    * **unphased** genotypes (``phased=False``, the default, e.g. VCF ``/``),
    * **phased** genotypes (``phased=True``, e.g. VCF ``|``),
    * **partially resolved phase** via a phase-set identifier
      (``phased=True, phase_set=...``, analogous to the VCF ``PS`` tag), and
    * **unknown phase** (``phased=None``).

    Allele order is always preserved when accessing ``allele1``, ``allele2``,
    ``alleles``, indexing, or unpacking.  Equality and hashing are
    order-independent only for unphased genotypes (``phased is False``);
    phased genotypes (``phased is True``) and genotypes with unknown phase
    (``phased is None``) preserve allele order in equality and hashing, and
    phased genotypes also compare ``phase_set``.  Analyses that ignore phase
    (such as Hardy-Weinberg equilibrium) can explicitly convert any instance to
    a canonical unphased genotype via :meth:`as_unphased`.

    Args:
      allele1 (str): first allele identifier
      allele2 (str): second allele identifier
      phased (bool, optional): phasing state: ``False`` for unphased (default),
        ``True`` for phased, or ``None`` when phase is unknown.
      phase_set (object, optional): optional hashable phase-set identifier
        (such as a VCF ``PS`` block ID) for partially resolved phase. Only
        valid when ``phased is True`` (default: ``None``).

    Raises:
      TypeError: if ``phased`` is not a ``bool`` or ``None``, or if
        ``phase_set`` is not hashable.
      ValueError: if ``phase_set`` is provided when ``phased`` is not ``True``.

    Examples:
      >>> g = Genotype("02~01", "01~01")
      >>> g
      Genotype('02~01', '01~01')
      >>> g.alleles
      ('02~01', '01~01')
      >>> g == Genotype("01~01", "02~01")
      True
      >>> p1 = Genotype("02:01", "01:01", phased=True)
      >>> p2 = Genotype("01:01", "02:01", phased=True)
      >>> p1 == p2
      False
      >>> p1.as_unphased() == p2.as_unphased()
      True
      >>> p1.as_unphased()
      Genotype('01:01', '02:01')
      >>> g.is_homozygote()
      False
      >>> Genotype("01~01", "01~01").is_homozygote()
      True
    """

    __slots__ = ("_alleles", "_phase_set", "_phased")

    def __init__(self, allele1, allele2, phased=False, phase_set=None):
        if phased is not None and not isinstance(phased, bool):
            msg = "phased must be a bool or None"
            raise TypeError(msg)
        if phase_set is not None:
            if phased is not True:
                msg = "phase_set can only be specified when phased is True"
                raise ValueError(msg)
            hash(phase_set)

        object.__setattr__(self, "_alleles", (allele1, allele2))
        object.__setattr__(self, "_phased", phased)
        object.__setattr__(self, "_phase_set", phase_set)

    def __setattr__(self, name, _value):
        """Prevent attribute mutation on immutable genotype instances.

        Args:
          name (str): attribute name
          _value (object): attempted attribute value

        Raises:
          AttributeError: always raised because ``Genotype`` is immutable.
        """
        msg = f"cannot assign to attribute {name!r} of immutable {type(self).__name__}"
        raise AttributeError(msg)

    def __delattr__(self, name):
        """Prevent attribute deletion on immutable genotype instances.

        Args:
          name (str): attribute name

        Raises:
          AttributeError: always raised because ``Genotype`` is immutable.
        """
        msg = f"cannot delete attribute {name!r} of immutable {type(self).__name__}"
        raise AttributeError(msg)

    @property
    def allele1(self):
        """First allele in stored input order."""
        return self._alleles[0]

    @property
    def allele2(self):
        """Second allele in stored input order."""
        return self._alleles[1]

    @property
    def alleles(self):
        """Two-tuple ``(allele1, allele2)`` in stored input order."""
        return self._alleles

    @property
    def phased(self):
        """Phasing state: ``True`` (phased), ``False`` (unphased), or ``None`` (unknown)."""
        return self._phased

    @property
    def phase_set(self):
        """Optional phase-set identifier for partially resolved phase, or ``None``."""
        return self._phase_set

    def is_homozygote(self):
        """Return ``True`` if both alleles are identical."""
        return self._alleles[0] == self._alleles[1]

    def as_unphased(self):
        """Return a canonically ordered unphased genotype.

        Discards any phase or phase-set metadata (setting ``phased=False`` and
        ``phase_set=None``) and orders alleles so ``allele1 <= allele2``.
        Intended for analyses such as Hardy-Weinberg equilibrium where phase is
        ignored and a deterministic allele order is required.

        Returns:
          Genotype: canonical unphased ``Genotype(min, max, phased=False)``
        """
        a1, a2 = self._alleles
        if a2 < a1:
            a1, a2 = a2, a1
        elif self._phased is False and self._phase_set is None:
            return self
        return type(self)(a1, a2, phased=False)

    def _identity_key(self):
        """Return hashable equivalence key respecting phasing state."""
        if self._phased is False:
            a1, a2 = self._alleles
            alleles = (a2, a1) if a2 < a1 else (a1, a2)
            return (alleles, False, None)
        return (self._alleles, self._phased, self._phase_set)

    def __len__(self):
        """Return number of alleles in this diploid genotype (always ``2``)."""
        return 2

    def __getitem__(self, index):
        """Return allele(s) by position or slice in stored input order.

        Args:
          index (int|slice): integer position or slice

        Returns:
          object: allele at ``index``, or tuple of alleles for a slice
        """
        return self._alleles[index]

    def __iter__(self):
        """Iterate over alleles in stored input order."""
        return iter(self._alleles)

    def __eq__(self, other):
        """Compare genotypes taking phasing state and phase set into account.

        Args:
          other (object): object to compare against

        Returns:
          bool: ``True`` if ``other`` is an equivalent :class:`Genotype`
        """
        if not isinstance(other, Genotype):
            return NotImplemented
        return self._identity_key() == other._identity_key()

    def __hash__(self):
        """Return hash consistent with phase-aware equality."""
        return hash(self._identity_key())

    def __reduce__(self):
        """Return state for pickling and ``copy.deepcopy``."""
        return (
            type(self),
            (self._alleles[0], self._alleles[1], self._phased, self._phase_set),
        )

    def __repr__(self):
        """Return unambiguous string representation."""
        args = [repr(self._alleles[0]), repr(self._alleles[1])]
        if self._phased is not False:
            args.append(f"phased={self._phased!r}")
        if self._phase_set is not None:
            args.append(f"phase_set={self._phase_set!r}")
        return f"{type(self).__name__}({', '.join(args)})"


class Genotypes:
    """Stores genotypes and caches basic genotype statistics.

    Args:
        matrix (StringMatrix): The ``StringMatrix`` to be converted into a ``Genotype`` instance
        untypedAllele (str): The placeholder for an untyped allele site
        unsequencedSite (bool): The identifier used for an unsequenced site (only used for sequence data)
        allowSemiTyped (int): Whether or not to allow individuals that are typed at only one allele
    """

    def __init__(
        self,
        matrix=None,
        untypedAllele="****",
        unsequencedSite=None,
        allowSemiTyped=0,
    ):
        self.matrix = matrix
        self.untypedAllele = untypedAllele
        self.unsequencedSite = unsequencedSite
        self.allowSemiTyped = allowSemiTyped

        self._genDataStructures()

    def _checkAllele(self, allele1, allele2, unsequencedSites):
        """Check alleles and update counts.

        Args:
           allele1 (str): allele 1
           allele2 (str): allele 2
           unsequencedSites (str): the value representing unsequenced sites
        """
        for phase in [allele1, allele2]:
            if phase not in {self.untypedAllele, self.unsequencedSite}:
                logger.debug("alleleTable: %s", self.alleleTable)
                logger.debug("alleleTable type: %s", type(self.alleleTable))
                logger.debug("phase: %s", phase)
                logger.debug("phase type: %s", type(phase))
                if phase in self.alleleTable:
                    self.alleleTable[phase] += 1
                else:
                    self.alleleTable[phase] = 1
                self.total += 1
            else:
                if self.unsequencedSite == phase:
                    unsequencedSites += 1
                logger.debug(self.unsequencedSite, phase, unsequencedSites)

    def _genDataStructures(self):
        """Generates allele count and map data structures.

        *For internal use only.*
        """
        self.locusKeys = self.matrix.colList

        # then total number of individuals in data file
        self.totalIndivCount = len(self.matrix)

        # total number of loci contained in original file
        self.totalLocusCount = len(self.locusKeys)

        # total loci that contain usable data
        self.totalLociWithData = 0

        self.freqcount = {}
        self.locusTable = {}

        for locus in self.locusKeys:
            logger.debug("locus name: %s", locus)
            logger.debug("column tuple: %s", self.matrix[locus])

            # initialise blank dictionary
            self.alleleTable = {}

            # initialise blank list
            self.locusTable[locus] = []

            self.total = 0
            untypedIndividuals = 0
            unsequencedSites = 0

            # first pass runs a filter of alleles through the
            # anthonynolan data filter/cleaner

            # re-initialise the row count on each iteration of the locus
            rowCount = 0

            subMatrix = self.matrix.getGenotypes(locus)

            for raw_genotype in subMatrix:
                logger.debug("%d %s", rowCount, raw_genotype)
                allele1, allele2 = (
                    str(raw_genotype.allele1),
                    str(raw_genotype.allele2),
                )
                logger.debug("... %s %s", allele1, allele2)

                # increment row count
                rowCount += 1

                if self.allowSemiTyped:
                    self._checkAllele(allele1, allele2, unsequencedSites)
                    if self.untypedAllele == allele1:
                        untypedIndividuals += 0.5
                    if self.untypedAllele == allele2:
                        untypedIndividuals += 0.5
                # ensure that *both* alleles are typed
                elif self.untypedAllele not in (allele1, allele2):
                    # check to see if the "allele" isn't a missing sequence site
                    if self.unsequencedSite not in (allele1, allele2):
                        self._checkAllele(allele1, allele2, unsequencedSites)
                    else:
                        if self.unsequencedSite == allele1:
                            unsequencedSites += 1
                        if self.unsequencedSite == allele2:
                            unsequencedSites += 1
                        logger.debug(locus, allele1, allele2, unsequencedSites)
                        continue
                # if either allele is untyped it is we throw out the
                # entire individual and go to the next individual
                else:
                    untypedIndividuals += 1
                    continue

                # preserve input allele order and phase metadata in Genotype
                self.locusTable[locus].append(
                    Genotype(
                        allele1,
                        allele2,
                        phased=raw_genotype.phased,
                        phase_set=raw_genotype.phase_set,
                    )
                )

                logger.debug("%s %s, %d", allele1, allele2, self.total)

            # assign frequency, counts
            self.freqcount[locus] = (
                self.alleleTable,
                self.total,
                untypedIndividuals,
                unsequencedSites,
            )

            # if all individuals in a locus aren't untyped
            # then count this locus as having usable data
            if untypedIndividuals < self.totalIndivCount:
                self.totalLociWithData += 1

    def getLocusList(self):
        """Get the list of loci.

        Note:
           The returned list filters out all loci that consist of
           individuals that are all untyped.  The order of returned
           list is now fixed for the lifetime of the object.

        Returns:
            list: The list of loci.
        """
        # returns a clone of the locusKeys list, so that this instance
        # variable can't be modified inadvertently
        return self.locusKeys[:]

    def getAlleleCount(self):
        """Allele count statistics for all loci.

        Returns:
            dict: a map of tuples where the key is the locus name.  Each
            tuple is a triple, consisting of a map keyed by alleles
            containing counts, the total count at that locus and the
            number of untyped individuals.
        """
        return self.freqcount

    def getAlleleCountAt(self, locus, lumpValue=0):
        """Get allele count for given locus.

        Args:
           locus (str): locus
           lumpValue (int): the specified amount of lumping (Default: 0)

        Returns:
           tuple: a tuple consisting of a map keyed by alleles
           containing counts, the total count at that locus, and
           number of untyped individuals.
        """
        # need to recalculate values
        if lumpValue != 0:
            alleles, totalAlleles, untyped, unsequenced = self.freqcount[locus]

            lumpedAlleles = {}
            for allele in alleles:
                count = alleles[allele]
                if count <= lumpValue:
                    if "lump" in lumpedAlleles:
                        lumpedAlleles["lump"] += count
                    else:
                        lumpedAlleles["lump"] = count
                else:
                    lumpedAlleles[allele] = count
            return lumpedAlleles, totalAlleles, untyped, unsequenced
        return self.freqcount[locus]

    def serializeSubclassMetadataTo(self, stream):
        """Serialize subclass-specific metadata.

        Specifically, total number of individuals and loci and
        population name.

        Args:
            stream (TextOutputStream): the stream used for output.
        """
        stream.opentag("summaryinfo")
        stream.writeln()
        stream.tagContents("indivcount", f"{self.totalIndivCount}")
        stream.writeln()
        stream.tagContents("allelecount", f"{self.totalIndivCount * 2}")
        stream.writeln()
        stream.tagContents("locuscount", f"{self.totalLocusCount}")
        stream.writeln()
        stream.tagContents("lociWithDataCount", f"{self.totalLociWithData}")
        stream.writeln()
        stream.closetag("summaryinfo")
        stream.writeln()

    def serializeAlleleCountDataAt(self, stream, locus):
        """Serialize locus count data for a specific locus.

        Specifically, total number of individuals and loci and
        population name.

        Args:
            stream (TextOutputStream): the stream used for output
            locus (str): locus
        """
        self.alleleTable, self.total, untypedIndividuals, unsequencedSites = (
            self.freqcount[locus]
        )
        _serializeAlleleCountDataAt(
            stream, self.alleleTable, self.total, untypedIndividuals, unsequencedSites
        )

    def serializeAlleleCountDataTo(self, stream):
        """Serialize allele count data for a specific locus.

        Args:
            stream (TextOutputStream): the stream used for output

        Returns:
            int: always returns ``1``
        """
        stream.opentag("allelecounts")

        for locus in self.freqcount:
            stream.writeln()
            stream.opentag("locus", name=locus)

        stream.writeln()
        stream.closetag("allelecounts")
        return 1

    def getLocusDataAt(self, locus, lumpValue=0):
        """Get the genotyped data for specified locus.

        Note:
            The returned list has filtered out all individuals that
            are untyped at either chromosome. Alleles are preserved in
            their stored input order.

        Args:
            locus (str): locus to use
            lumpValue (int): the specified amount of lumping (Default: ``0``).

        Returns:
            list: a list of :class:`Genotype` instances containing the
            alleles for each typed individual in input order.
        """
        # need to recalculate values
        if lumpValue != 0:
            alleles, _totalAlleles, _untyped, _unsequenced = self.freqcount[locus]

            lumpedAlleles = {}
            listLumped = []
            for allele in alleles:
                count = alleles[allele]
                if count <= lumpValue:
                    listLumped.append(allele)
                    if "lump" in lumpedAlleles:
                        lumpedAlleles["lump"] += count
                    else:
                        lumpedAlleles["lump"] = count
                else:
                    lumpedAlleles[allele] = count

            copyTable = (self.locusTable[locus])[:]
            newTable = []
            for genotype in copyTable:
                allele1, allele2 = genotype
                newAllele1 = "lump" if allele1 in listLumped else allele1
                newAllele2 = "lump" if allele2 in listLumped else allele2
                newTable.append(
                    Genotype(
                        newAllele1,
                        newAllele2,
                        phased=genotype.phased,
                        phase_set=genotype.phase_set,
                    )
                )

            return newTable
        # returns a clone of the list, so that this instance variable
        # can't be modified inadvertently
        return (self.locusTable[locus])[:]

    def getLocusData(self):
        """Get the genotyped data for all loci.

        Returns:
           dict: keyed by locus name of lists of :class:`Genotype` instances
           as defined by :meth:`getLocusDataAt()`

        """
        return self.locusTable

    def getIndividualsData(self):
        """Get data for all individuals.

        Returns:
           StringMatrix: ``StringMatrix`` for all individuals
        """
        # return self.individualsData
        return self.matrix


def _serializeAlleleCountDataAt(
    stream, alleleTable, total, untypedIndividuals, unsequencedSites
):
    """Function to actually do the output."""
    totalFreq = 0
    alleles = list(alleleTable.keys())
    alleles.sort()

    # if all individuals are untyped then suppress itemized output
    if len(alleles) == 0:
        stream.emptytag("allelecounts", role="no-data")
        stream.writeln()
    else:
        # if monomorphic generate a role to indicate this, but
        # still generate the summary output
        if len(alleles) == 1:
            stream.opentag("allelecounts", role="monomorphic")
        else:
            stream.opentag("allelecounts")

        stream.writeln()
        stream.tagContents("untypedindividuals", f"{untypedIndividuals:.1f}")
        stream.writeln()
        stream.tagContents("unsequencedsites", f"{unsequencedSites}")
        stream.writeln()
        stream.tagContents("indivcount", f"{total / 2.0:.1f}")
        stream.writeln()
        stream.tagContents("allelecount", f"{total}")
        stream.writeln()
        stream.tagContents("distinctalleles", f"{len(alleleTable)}")
        stream.writeln()

        for allele in alleles:
            freq = float(alleleTable[allele]) / float(total)
            totalFreq += freq
            strFreq = f"{freq:0.5f} "
            strCount = f"{alleleTable[allele]}"

            stream.opentag("allele", name=allele)
            stream.writeln()
            stream.tagContents("frequency", strFreq)
            stream.tagContents("count", strCount)
            stream.writeln()
            stream.closetag("allele")

            stream.writeln()

        strTotalFreq = f"{totalFreq:0.5f}"
        strTotal = f"{total}"

        stream.tagContents("totalfrequency", strTotalFreq)
        stream.writeln()
        stream.tagContents("totalcount", strTotal)
        stream.closetag("allelecounts")
        stream.writeln()


# FIXME: regex should be passed as a parameter
def checkIfSequenceData(matrix):
    """Heuristic check to determine whether we are analysing sequence.

    Note:
       The regex matches loci of the form ``A_32`` or ``A_-32``

    Args:
        matrix (StringMatrix): matrix to check

    Returns:
        int: if sequence, return ``1``, otherwise ``0``
    """
    locus = matrix.colList[0]
    return 1 if re.search("[a-zA-Z0-9]+_[-]?[0-9]+", locus) else 0


def getMetaLocus(locus, isSequenceData):
    """Get the overall locus that this sequence belongs to.

    Args:
        locus (str): Locus of interest.
        isSequenceData (bool): whether this locus is sequence data

    Returns:
        str: The locus name, or ``None`` if not sequence data.
    """
    if isSequenceData:
        metaLocus = string.split(string.split(locus, ":")[0], "_")[0]
    else:
        metaLocus = None
    return metaLocus


def getLocusPairs(matrix, sequenceData):
    """Get locus pairs for a given matrix.

    :param matrix: matrix
    :type matrix: StringMatrix
    :param sequenceData: is this sequence data?
    :type sequenceData: bool
    :return: Returns a list of all pairs of loci from a given ``StringMatrix``.
    :rtype: list
    """
    loci = matrix.colList

    li = []
    for i in loci:
        lociCopy = loci[:]
        indexRemoved = loci.index(i)
        del lociCopy[indexRemoved]
        for j in lociCopy:
            if ((i + ":" + j) in li) or ((j + ":" + i) in li):
                pass
            # if we are running sequence data restrict pairs
            # to pairs within *within* the same gene locus
            elif sequenceData:
                genelocus_i = string.split(i, "_")[0]
                genelocus_j = string.split(j, "_")[0]
                # only append if gene is *within* the same locus
                if genelocus_i == genelocus_j:
                    li.append(i + ":" + j)
            else:
                li.append(i + ":" + j)
    return li


def getLumpedDataLevels(genotypeData, locus, lumpLevels):
    """Get lumped data for a specific locus.

    Args:
       genotypeData (Genotypes): genotype data to query
       locus (str): the locus
       lumpLevels (list): a list of integers representing lumping levels

    Returns:
       dict: a dictionary of tuples:
         - locusData: keyed by locus
         - alleleCount:
    """
    lumpData = {}
    for level in lumpLevels:
        lumpData[level] = (
            genotypeData.getLocusDataAt(locus, lumpValue=level),
            genotypeData.getAlleleCountAt(locus, lumpValue=level),
        )
    return lumpData
