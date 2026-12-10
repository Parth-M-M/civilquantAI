package com.civilquant.offline.domain

import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sqrt

data class MixConfig(
    val mode: String = "nominal_m20",
    val concreteGrade: String = "M20",
    val steelGrade: String = "Fe415",
    val wastagePercent: Double = 0.0,
    val cementKgPerM3: Double? = null,
    val bagsPerM3: Double? = null,
    val fineAggFraction: Double = 0.35,
    val fineAggRatio: Double = 1.5,
    val coarseAggRatio: Double = 3.0,
    val agg20mmRatio: Double = 0.36,
    val beamCoverMm: Double = 20.0,
)

data class MemberInput(
    val id: String,
    val memberType: String,
    val subtype: String = "",
    val qty: Any = 1,
    val concreteGrade: String? = null,
    val steelGrade: String? = null,
    // Slab fields
    val lxM: Any = 0.0,
    val lyM: Any = 0.0,
    val thicknessM: Any = 0.0,
    val dropDepthM: Any = 0.0,
    val wallThickM: Any = 0.0,
    val chairDiaMm: Any = 12,
    val chairRatePerM2: Double = 1.0,
    val mainBarDiaMm: Any = 0,
    val mainSpacingM: Any = 0.0,
    val distBarDiaMm: Any = 0,
    val distSpacingM: Any = 0.0,
    val cranksPerBar: Int = 0,
    val bends90PerBar: Int = 0,
    val topExtraSides: Int = 0,
    val topExtraDiaMm: Any = 0,
    val topExtraSpacingM: Any = 0.0,
    // Shared & Beam/Column fields
    val widthM: Any = 0.0,
    val depthM: Any = 0.0,
    val lengthM: Any = 0.0,
    val heightM: Any = 0.0,
    val slabThicknessM: Any = 0.0,
    val topBarCount: Int = 0,
    val topBarDiaMm: Any = 0,
    val bottomBarCount: Int = 0,
    val bottomBarDiaMm: Any = 0,
    val extraBarCount: Int = 0,
    val extraBarDiaMm: Any = 0,
    val stirrupLegs: Int = 2,
    val stirrupDiaMm: Any = 0,
    val stirrupSpacingM: Any = 0.0,
    // Column-specific fields
    val primaryBarCount: Int = 0,
    val primaryBarDiaMm: Any = 0,
    val secondaryBarCount: Int = 0,
    val secondaryBarDiaMm: Any = 0,
    val includeLap: Boolean = false,
    val tieDiaMm: Any = 0,
    val tieConfSpacingM: Any = 0.0,
    val tieUnconfSpacingM: Any = 0.0,
    // Footing fields
    val breadthM: Any = 0.0,
    val edgeDepthM: Any = 0.0,
    val totalDepthM: Any = 0.0,
    val colWidthM: Any = 0.0,
    val colDepthM: Any = 0.0,
    val barXDiaMm: Any = 0,
    val barXSpacingM: Any = 0.0,
    val barYDiaMm: Any = 0,
    val barYSpacingM: Any = 0.0,
    val starterCount: Int = 0,
    val starterDiaMm: Any = 0,
    val starterFootHookM: Any = 0.3,
    // Staircase fields
    val runM: Any = 0.0,
    val riseM: Any = 0.0,
    val waistThicknessM: Any = 0.0,
    val treadM: Any = 0.0,
    val riserM: Any = 0.0,
    val numSteps: Int = 0,
    val landingLengthM: Any = 0.0,
    val numLandings: Int = 0,
    val landingBarDiaMm: Any = 0,
    val landingSpacingM: Any = 0.0,
    // Shear wall fields
    val vertBarDiaMm: Any = 0,
    val vertSpacingM: Any = 0.0,
    val horizBarDiaMm: Any = 0,
    val horizSpacingM: Any = 0.0,
    val boundaryZoneLengthM: Any = 0.0,
    val boundaryBarCount: Int = 0,
    val boundaryBarDiaMm: Any = 0,
    val boundaryTieDiaMm: Any = 0,
    val boundaryTieSpacingM: Any = 0.0,
)

data class BbsLineItem(
    val mark: String,
    val diaMm: Int,
    val count: Int,
    val cutLengthM: Double,
    val lapsPerBar: Int,
    val totalLengthM: Double,
    val weightKg: Double,
)

data class BarSummary(
    val diaMm: Int,
    val totalLengthM: Double,
    val weightKg: Double,
    val bars12m: Int,
    val bundles: Int,
)

data class MemberResult(
    val id: String,
    val netWetM3: Double,
    val steelKg: Double,
    val steelIntensityKgM3: Double,
    val warnings: List<String> = emptyList(),
    val bbsLines: List<BbsLineItem> = emptyList(),
)

data class MaterialBreakdown(
    val netWetM3: Double,
    val grossWetM3: Double,
    val dryVolM3: Double,
    val grossWetCuft: Double,
    val grossWetBrass: Double,
    val cementM3: Double,
    val cementBags: Double,
    val cementKg: Double,
    val sandM3: Double,
    val sandKg: Double,
    val sandCuft: Double,
    val sandBrass: Double,
    val aggTotalM3: Double,
    val agg20mmM3: Double,
    val agg10mmM3: Double,
    val aggKg: Double,
    val agg20mmKg: Double,
    val agg10mmKg: Double,
)

data class BoqResult(
    val materials: MaterialBreakdown,
    val totalNetSteelKg: Double,
    val totalBindingWireKg: Double,
    val barSummary: List<BarSummary>,
    val members: List<MemberResult>,
    val warnings: List<String>,
) {
    val netWetM3: Double get() = materials.netWetM3
    val grossWetM3: Double get() = materials.grossWetM3
    val dryVolM3: Double get() = materials.dryVolM3
    val aggTotalM3: Double get() = materials.aggTotalM3
    val agg20mmM3: Double get() = materials.agg20mmM3
    val agg10mmM3: Double get() = materials.agg10mmM3
}

/** Deterministic IS-456/2502/13920/1200 BOQ and BBS calculation engine. */
object BoqEngine {

    private data class RawBbsEntry(
        val item: BbsLineItem,
        val totalLengthRawM: Double,
        val weightRawKg: Double,
    )

    private fun addWarning(warnings: MutableList<String>, code: String) {
        if (code !in warnings) {
            warnings.add(code)
        }
    }

    private fun formatDiaRaw(v: Double): String =
        if (v == v.toLong().toDouble()) v.toLong().toString() else v.toString()

    private fun resolveBarDia(rawDia: Any?, warnings: MutableList<String>): Pair<Int, Boolean> {
        val v = UnitConversions.toFiniteDouble(rawDia)
        if (v == null || v < 0.0) return 0 to false
        if (v == 0.0) return 0 to true
        val snapped = UnitConversions.snapDiameterMm(v)
        if (abs(v - snapped) > 1e-9) {
            addWarning(warnings, "SNAPPED_DIA_${formatDiaRaw(v)}_TO_$snapped")
        }
        return snapped to true
    }

    private fun resolveBarSpec(
        rawDia: Any?,
        rawSpacing: Any?,
        warnings: MutableList<String>,
    ): Pair<Int, Double>? {
        val (dia, diaOk) = resolveBarDia(rawDia, warnings)
        val spacing = UnitConversions.parseSpacingMeters(rawSpacing)
        val spacingOk = spacing != null && spacing >= 0.0

        if (!diaOk || !spacingOk) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
            return null
        }
        if (dia == 0 && spacing == 0.0) return null
        if (dia > 0 && spacing!! <= 0.0) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
            return null
        }
        if (dia == 0 && spacing!! > 0.0) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
            return null
        }
        return dia to spacing!!
    }

    private fun resolveBarCountSpec(
        count: Int,
        rawDia: Any?,
        warnings: MutableList<String>,
    ): Int? {
        if (count < 0) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
            return null
        }
        if (count == 0) return null
        val (dia, diaOk) = resolveBarDia(rawDia, warnings)
        if (!diaOk || dia <= 0) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
            return null
        }
        return dia
    }

    private fun makeBbsEntry(
        mark: String,
        diaMm: Int,
        count: Int,
        cutLenM: Double,
        ldFactor: Int,
    ): RawBbsEntry {
        if (count <= 0 || diaMm <= 0 || cutLenM <= 0.0) {
            return RawBbsEntry(
                item = BbsLineItem(
                    mark = mark,
                    diaMm = diaMm,
                    count = 0,
                    cutLengthM = 0.0,
                    lapsPerBar = 0,
                    totalLengthM = 0.0,
                    weightKg = 0.0,
                ),
                totalLengthRawM = 0.0,
                weightRawKg = 0.0,
            )
        }
        val lapsPerBar = if (cutLenM > UnitConversions.STANDARD_BAR_LENGTH_M) {
            floor((cutLenM - 0.001) / UnitConversions.STANDARD_BAR_LENGTH_M).toInt()
        } else {
            0
        }
        val effCutM = cutLenM + lapsPerBar * ldFactor * (diaMm / 1000.0)
        val totalLenM = count * effCutM
        val weightKg = totalLenM * diaMm.toDouble().pow(2) / UnitConversions.UNIT_WEIGHT_FACTOR
        return RawBbsEntry(
            item = BbsLineItem(
                mark = mark,
                diaMm = diaMm,
                count = count,
                cutLengthM = UnitConversions.roundHalfUp(cutLenM, 2),
                lapsPerBar = lapsPerBar,
                totalLengthM = UnitConversions.roundHalfUp(totalLenM, 2),
                weightKg = UnitConversions.roundHalfUp(weightKg, 2),
            ),
            totalLengthRawM = totalLenM,
            weightRawKg = weightKg,
        )
    }

    private fun calcSlab(
        member: MemberInput,
        qty: Int,
        ldFactor: Int,
        warnings: MutableList<String>,
    ): Pair<Double, List<RawBbsEntry>> {
        val lx = UnitConversions.parseLengthToMeters(member.lxM)
        val ly = UnitConversions.parseLengthToMeters(member.lyM)
        val tM = UnitConversions.parseLengthToMeters(member.thicknessM)
        if (lx <= 0.0 || ly <= 0.0 || tM <= 0.0) {
            addWarning(warnings, "INVALID_DIMENSION")
            return 0.0 to emptyList()
        }
        if (qty <= 0) return 0.0 to emptyList()

        val subtype = member.subtype.ifEmpty { "two_way" }.trim().lowercase()
        val coverM = 0.020
        var netWetM3 = lx * ly * tM * qty
        if (subtype == "sunk") {
            val dropDepth = UnitConversions.parseLengthToMeters(member.dropDepthM)
            val wallThick = UnitConversions.parseLengthToMeters(member.wallThickM)
            netWetM3 += 2.0 * (lx + ly) * dropDepth * wallThick * qty
        }

        val entries = mutableListOf<RawBbsEntry>()
        val mainSpec = resolveBarSpec(member.mainBarDiaMm, member.mainSpacingM, warnings)
        val distSpec = resolveBarSpec(member.distBarDiaMm, member.distSpacingM, warnings)

        if (subtype == "cantilever") {
            if (mainSpec != null) {
                val (mainDia, mainSp) = mainSpec
                val dMain = mainDia / 1000.0
                val mainCnt = (floor(ly / mainSp + 1e-9).toInt() + 1) * qty
                val mainCut = max(0.0, lx - coverM) + ldFactor * dMain
                entries.add(makeBbsEntry("main", mainDia, mainCnt, mainCut, ldFactor))
            }
            if (distSpec != null) {
                val (distDia, distSp) = distSpec
                val distCnt = (floor(lx / distSp + 1e-9).toInt() + 1) * qty
                val distCut = max(0.0, ly - 2.0 * coverM)
                entries.add(makeBbsEntry("dist", distDia, distCnt, distCut, ldFactor))
            }
            return netWetM3 to entries
        }

        val shortSpan = min(lx, ly)
        val longSpan = max(lx, ly)
        val bends = max(0, member.bends90PerBar)
        val cranks = max(0, member.cranksPerBar)
        val hookAdd = bends * max(0.0, tM - 2.0 * coverM)

        if (mainSpec != null) {
            val (mainDia, mainSp) = mainSpec
            val dMain = mainDia / 1000.0
            val hCrank = max(0.0, tM - 2.0 * coverM - dMain)
            val mainCnt = (floor(longSpan / mainSp + 1e-9).toInt() + 1) * qty
            val mainCut = (
                max(0.0, shortSpan - 2.0 * coverM)
                    + hookAdd
                    + cranks * 0.42 * hCrank
                    - bends * 2.0 * dMain
                )
            entries.add(makeBbsEntry("main", mainDia, mainCnt, mainCut, ldFactor))
        }

        val topSides = max(0, member.topExtraSides)
        if (topSides > 0) {
            val topSpec = resolveBarSpec(member.topExtraDiaMm, member.topExtraSpacingM, warnings)
            if (topSpec != null) {
                val (topDia, topSp) = topSpec
                val topMainCnt = topSides * (floor(longSpan / topSp + 1e-9).toInt() + 1) * qty
                entries.add(makeBbsEntry("top_extra_main", topDia, topMainCnt, shortSpan / 4.0, ldFactor))
                if (subtype == "two_way") {
                    val topDistCnt = topSides * (floor(shortSpan / topSp + 1e-9).toInt() + 1) * qty
                    entries.add(makeBbsEntry("top_extra_dist", topDia, topDistCnt, longSpan / 4.0, ldFactor))
                }
            }
        }

        if (distSpec != null) {
            val (distDia, distSp) = distSpec
            val dDist = distDia / 1000.0
            val distCnt = (floor(shortSpan / distSp + 1e-9).toInt() + 1) * qty
            val distCut = if (subtype == "two_way") {
                val hCrankD = max(0.0, tM - 2.0 * coverM - dDist)
                max(0.0, longSpan - 2.0 * coverM) +
                    hookAdd +
                    cranks * 0.42 * hCrankD -
                    bends * 2.0 * dDist
            } else {
                max(0.0, longSpan - 2.0 * coverM)
            }
            entries.add(makeBbsEntry("dist", distDia, distCnt, distCut, ldFactor))
        }

        if (subtype == "sunk") {
            val chairRate = UnitConversions.toFiniteDouble(member.chairRatePerM2) ?: 0.0
            if (chairRate > 0.0) {
                val chairDia = resolveBarCountSpec(1, member.chairDiaMm, warnings)
                if (chairDia != null) {
                    val chairCnt = ceil(lx * ly * qty * chairRate).toInt()
                    val chairCut = 2.0 * max(0.05, tM - 2.0 * coverM) + 0.35
                    entries.add(makeBbsEntry("spacer_chair", chairDia, chairCnt, chairCut, ldFactor))
                }
            }
        }

        return netWetM3 to entries
    }

    private fun calcBeam(
        member: MemberInput,
        qty: Int,
        ldFactor: Int,
        beamCoverMm: Double,
        warnings: MutableList<String>,
    ): Pair<Double, List<RawBbsEntry>> {
        val w = UnitConversions.parseLengthToMeters(member.widthM)
        val depth = UnitConversions.parseLengthToMeters(member.depthM)
        val length = UnitConversions.parseLengthToMeters(member.lengthM)
        if (w <= 0.0 || depth <= 0.0 || length <= 0.0) {
            addWarning(warnings, "INVALID_DIMENSION")
            return 0.0 to emptyList()
        }
        if (qty <= 0) return 0.0 to emptyList()

        val tSlab = UnitConversions.parseLengthToMeters(member.slabThicknessM)
        val netDepth = max(0.0, depth - tSlab)
        if (netDepth <= 0.0) {
            addWarning(warnings, "ZERO_NET_RIB_DEPTH")
        }
        val netWetM3 = w * netDepth * length * qty

        val coverVal = UnitConversions.toFiniteDouble(beamCoverMm)
        val safeCoverMm = if (coverVal != null) max(0.0, coverVal) else 20.0
        val coverM = safeCoverMm / 1000.0
        val entries = mutableListOf<RawBbsEntry>()

        val longitudinalGroups = listOf(
            Triple("top", member.topBarCount, member.topBarDiaMm),
            Triple("bottom", member.bottomBarCount, member.bottomBarDiaMm),
            Triple("extra", member.extraBarCount, member.extraBarDiaMm),
        )
        for ((mark, barCnt, rawDia) in longitudinalGroups) {
            val dia = resolveBarCountSpec(barCnt, rawDia, warnings)
            if (dia != null) {
                val dM = dia / 1000.0
                val cutLen = length + 2.0 * ldFactor * dM - 4.0 * dM
                entries.add(makeBbsEntry(mark, dia, barCnt * qty, cutLen, ldFactor))
            }
        }

        val stirrupSpec = resolveBarSpec(member.stirrupDiaMm, member.stirrupSpacingM, warnings)
        if (stirrupSpec != null) {
            val (stDia, stSp) = stirrupSpec
            val legs = if (member.stirrupLegs == 2 || member.stirrupLegs == 4) member.stirrupLegs else 2
            val bEff = max(0.0, w - 2.0 * coverM)
            val dEff = max(0.0, depth - 2.0 * coverM)
            val dSt = stDia / 1000.0
            var stCut = 2.0 * (bEff + dEff) + 20.0 * dSt
            if (legs == 4) {
                stCut += 2.0 * dEff + 20.0 * dSt
            }
            val stCnt = (floor(length / stSp + 1e-9).toInt() + 1) * qty
            entries.add(makeBbsEntry("stirrup_${legs}L", stDia, stCnt, stCut, ldFactor))
        }

        return netWetM3 to entries
    }

    private fun calcColumn(
        member: MemberInput,
        qty: Int,
        ldFactor: Int,
        warnings: MutableList<String>,
    ): Pair<Double, List<RawBbsEntry>> {
        val b = UnitConversions.parseLengthToMeters(member.widthM)
        val depth = UnitConversions.parseLengthToMeters(member.depthM)
        val height = UnitConversions.parseLengthToMeters(member.heightM)
        if (b <= 0.0 || depth <= 0.0 || height <= 0.0) {
            addWarning(warnings, "INVALID_DIMENSION")
            return 0.0 to emptyList()
        }
        if (qty <= 0) return 0.0 to emptyList()

        val netWetM3 = b * depth * height * qty
        val entries = mutableListOf<RawBbsEntry>()

        val primaryDia = resolveBarCountSpec(member.primaryBarCount, member.primaryBarDiaMm, warnings)
        if (primaryDia != null) {
            val dM = primaryDia / 1000.0
            val lap = if (member.includeLap) ldFactor * dM else 0.0
            val cutLen = height + ldFactor * dM + lap
            entries.add(makeBbsEntry("primary", primaryDia, member.primaryBarCount * qty, cutLen, ldFactor))
        }

        val secDia = resolveBarCountSpec(member.secondaryBarCount, member.secondaryBarDiaMm, warnings)
        if (secDia != null) {
            val dM = secDia / 1000.0
            val lap = if (member.includeLap) ldFactor * dM else 0.0
            val cutLen = height + ldFactor * dM + lap
            entries.add(makeBbsEntry("secondary", secDia, member.secondaryBarCount * qty, cutLen, ldFactor))
        }

        val (tieDia, tieDiaOk) = resolveBarDia(member.tieDiaMm, warnings)
        val sConf = UnitConversions.parseSpacingMeters(member.tieConfSpacingM)
        val sUnconf = UnitConversions.parseSpacingMeters(member.tieUnconfSpacingM)
        if (!tieDiaOk || sConf == null || sConf < 0.0 || (sUnconf != null && sUnconf < 0.0)) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
        } else if (tieDia > 0 && sConf <= 0.0) {
            addWarning(warnings, "INVALID_SPACING_OR_DIA")
        } else if (tieDia > 0 && sConf > 0.0) {
            val coverM = max(0.040, (primaryDia ?: 0) / 1000.0)
            val bEff = max(0.0, b - 2.0 * coverM)
            val dEff = max(0.0, depth - 2.0 * coverM)
            val dTie = tieDia / 1000.0
            val tieCut = 2.0 * (bEff + dEff) + 20.0 * dTie

            val lo = maxOf(b, depth, height / 6.0, 0.45)
            val tieCount = if (height <= 2.0 * lo) {
                floor(height / sConf + 1e-9).toInt() + 1
            } else {
                val hUnconf = height - 2.0 * lo
                val confTies = 2 * (floor(lo / sConf + 1e-9).toInt() + 1)
                val unconfTies = if (sUnconf != null && sUnconf > 0.0) {
                    max(0, ceil(hUnconf / sUnconf).toInt() - 1)
                } else {
                    addWarning(warnings, "INVALID_SPACING_OR_DIA")
                    0
                }
                confTies + unconfTies
            }
            entries.add(makeBbsEntry("tie", tieDia, tieCount * qty, tieCut, ldFactor))
        }

        return netWetM3 to entries
    }

    private fun calcFooting(
        member: MemberInput,
        qty: Int,
        ldFactor: Int,
        warnings: MutableList<String>,
    ): Pair<Double, List<RawBbsEntry>> {
        val length = UnitConversions.parseLengthToMeters(member.lengthM)
        val breadth = UnitConversions.parseLengthToMeters(member.breadthM)
        val dEdge = UnitConversions.parseLengthToMeters(member.edgeDepthM)
        val parsedTotal = UnitConversions.parseLengthToMeters(member.totalDepthM)
        val dTotal = if (parsedTotal > 0.0) parsedTotal else dEdge
        if (length <= 0.0 || breadth <= 0.0 || dEdge <= 0.0) {
            addWarning(warnings, "INVALID_DIMENSION")
            return 0.0 to emptyList()
        }
        if (qty <= 0) return 0.0 to emptyList()

        val colW = UnitConversions.parseLengthToMeters(member.colWidthM)
        val colD = UnitConversions.parseLengthToMeters(member.colDepthM)
        val vPad = length * breadth * dEdge
        var vSlope = 0.0
        if (dTotal > dEdge && colW > 0.0 && colD > 0.0) {
            val aTop = colW * colD
            val aBot = length * breadth
            vSlope = ((dTotal - dEdge) / 3.0) * (aTop + aBot + sqrt(aTop * aBot))
        }
        val netWetM3 = (vPad + vSlope) * qty

        val coverM = 0.050
        val entries = mutableListOf<RawBbsEntry>()

        resolveBarSpec(member.barXDiaMm, member.barXSpacingM, warnings)?.let { (diaX, spX) ->
            val dX = diaX / 1000.0
            val cntX = (floor(breadth / spX + 1e-9).toInt() + 1) * qty
            val cutX = max(0.0, length - 2.0 * coverM) + 2.0 * max(0.0, dEdge - 2.0 * coverM) - 4.0 * dX
            entries.add(makeBbsEntry("bottom_mesh_x", diaX, cntX, cutX, ldFactor))
        }

        resolveBarSpec(member.barYDiaMm, member.barYSpacingM, warnings)?.let { (diaY, spY) ->
            val dY = diaY / 1000.0
            val cntY = (floor(length / spY + 1e-9).toInt() + 1) * qty
            val cutY = max(0.0, breadth - 2.0 * coverM) + 2.0 * max(0.0, dEdge - 2.0 * coverM) - 4.0 * dY
            entries.add(makeBbsEntry("bottom_mesh_y", diaY, cntY, cutY, ldFactor))
        }

        resolveBarCountSpec(member.starterCount, member.starterDiaMm, warnings)?.let { starterDia ->
            val dS = starterDia / 1000.0
            val hook = UnitConversions.parseLengthToMeters(member.starterFootHookM)
            val cutS = max(0.0, dTotal - coverM) + hook + ldFactor * dS - 2.0 * dS
            entries.add(makeBbsEntry("pedestal_starter", starterDia, member.starterCount * qty, cutS, ldFactor))
        }

        return netWetM3 to entries
    }

    private fun calcStaircase(
        member: MemberInput,
        qty: Int,
        ldFactor: Int,
        warnings: MutableList<String>,
    ): Pair<Double, List<RawBbsEntry>> {
        val run = UnitConversions.parseLengthToMeters(member.runM)
        val rise = UnitConversions.parseLengthToMeters(member.riseM)
        val width = UnitConversions.parseLengthToMeters(member.widthM)
        val tWaist = UnitConversions.parseLengthToMeters(member.waistThicknessM)
        if (run <= 0.0 || rise <= 0.0 || width <= 0.0 || tWaist <= 0.0) {
            addWarning(warnings, "INVALID_DIMENSION")
            return 0.0 to emptyList()
        }
        if (qty <= 0) return 0.0 to emptyList()

        val slopeLen = hypot(run, rise)
        val tread = UnitConversions.parseLengthToMeters(member.treadM)
        val riser = UnitConversions.parseLengthToMeters(member.riserM)
        val nSteps = max(0, member.numSteps)
        val landingLen = UnitConversions.parseLengthToMeters(member.landingLengthM)
        val nLandings = max(0, member.numLandings)

        val vWaist = slopeLen * width * tWaist
        val vSteps = 0.5 * tread * riser * width * nSteps
        val vLanding = landingLen * width * tWaist * nLandings
        val netWetM3 = (vWaist + vSteps + vLanding) * qty

        val coverM = 0.020
        val entries = mutableListOf<RawBbsEntry>()

        resolveBarSpec(member.mainBarDiaMm, member.mainSpacingM, warnings)?.let { (mainDia, mainSp) ->
            val cntM = (floor(width / mainSp + 1e-9).toInt() + 1) * qty
            val cutM = slopeLen + 2.0 * ldFactor * (mainDia / 1000.0)
            entries.add(makeBbsEntry("waist_main", mainDia, cntM, cutM, ldFactor))
        }

        val distSpec = resolveBarSpec(member.distBarDiaMm, member.distSpacingM, warnings)
        if (distSpec != null) {
            val (distDia, distSp) = distSpec
            val cntD = (floor(slopeLen / distSp + 1e-9).toInt() + 1) * qty
            val cutD = max(0.0, width - 2.0 * coverM)
            entries.add(makeBbsEntry("waist_dist", distDia, cntD, cutD, ldFactor))
        }

        if (nLandings > 0 && landingLen > 0.0) {
            resolveBarSpec(member.landingBarDiaMm, member.landingSpacingM, warnings)?.let { (landDia, landSp) ->
                val cntLm = (floor(width / landSp + 1e-9).toInt() + 1) * nLandings * qty
                val cutLm = max(0.0, landingLen - 2.0 * coverM) + ldFactor * (landDia / 1000.0)
                entries.add(makeBbsEntry("landing_main", landDia, cntLm, cutLm, ldFactor))
            }
            if (distSpec != null) {
                val (distDia, distSp) = distSpec
                val effLand = max(0.0, landingLen - 2.0 * coverM)
                val cntLd = (floor(effLand / distSp + 1e-9).toInt() + 1) * nLandings * qty
                val cutLd = max(0.0, width - 2.0 * coverM)
                entries.add(makeBbsEntry("landing_dist", distDia, cntLd, cutLd, ldFactor))
            }
        }

        return netWetM3 to entries
    }

    private fun calcShearWall(
        member: MemberInput,
        qty: Int,
        ldFactor: Int,
        warnings: MutableList<String>,
    ): Pair<Double, List<RawBbsEntry>> {
        val length = UnitConversions.parseLengthToMeters(member.lengthM)
        val height = UnitConversions.parseLengthToMeters(member.heightM)
        val thick = UnitConversions.parseLengthToMeters(member.thicknessM)
        if (length <= 0.0 || height <= 0.0 || thick <= 0.0) {
            addWarning(warnings, "INVALID_DIMENSION")
            return 0.0 to emptyList()
        }
        if (qty <= 0) return 0.0 to emptyList()

        val netWetM3 = length * height * thick * qty
        val coverM = 0.025
        val entries = mutableListOf<RawBbsEntry>()

        resolveBarSpec(member.vertBarDiaMm, member.vertSpacingM, warnings)?.let { (vDia, vSp) ->
            val cntV = 2 * (floor(length / vSp + 1e-9).toInt() + 1) * qty
            val cutV = height + ldFactor * (vDia / 1000.0)
            entries.add(makeBbsEntry("curtain_vert", vDia, cntV, cutV, ldFactor))
        }

        resolveBarSpec(member.horizBarDiaMm, member.horizSpacingM, warnings)?.let { (hDia, hSp) ->
            val dH = hDia / 1000.0
            val cntH = 2 * (floor(height / hSp + 1e-9).toInt() + 1) * qty
            val cutH = max(0.0, length - 2.0 * coverM) + 2.0 * max(0.0, thick - 2.0 * coverM) - 4.0 * dH
            entries.add(makeBbsEntry("curtain_horiz", hDia, cntH, cutH, ldFactor))
        }

        val lBe = UnitConversions.parseLengthToMeters(member.boundaryZoneLengthM)
        if (lBe > 0.0) {
            resolveBarCountSpec(member.boundaryBarCount, member.boundaryBarDiaMm, warnings)?.let { beDia ->
                val cntBe = 2 * member.boundaryBarCount * qty
                val cutBe = height + ldFactor * (beDia / 1000.0)
                entries.add(makeBbsEntry("boundary_vert", beDia, cntBe, cutBe, ldFactor))
            }

            resolveBarSpec(member.boundaryTieDiaMm, member.boundaryTieSpacingM, warnings)?.let { (btDia, btSp) ->
                val cntBt = 2 * (floor(height / btSp + 1e-9).toInt() + 1) * qty
                val beWEff = max(0.0, lBe - 2.0 * coverM)
                val beTEff = max(0.0, thick - 2.0 * coverM)
                val cutBt = 2.0 * (beWEff + beTEff) + 20.0 * (btDia / 1000.0)
                entries.add(makeBbsEntry("boundary_tie", btDia, cntBt, cutBt, ldFactor))
            }
        }

        return netWetM3 to entries
    }

    private fun calcMixMaterials(netWetM3: Double, mixConfig: MixConfig): MaterialBreakdown {
        val wastageVal = UnitConversions.toFiniteDouble(mixConfig.wastagePercent)
        val wastage = if (wastageVal != null && wastageVal > 0.0) wastageVal else 0.0
        val grossWetM3 = netWetM3 * (1.0 + wastage / 100.0)
        val dryVolM3 = grossWetM3 * UnitConversions.DRY_VOLUME_FACTOR
        val grossWetCuft = grossWetM3 * UnitConversions.M3_TO_CUFT
        val grossWetBrass = grossWetCuft / UnitConversions.CUFT_PER_BRASS

        val faRatio = max(0.0, UnitConversions.toFiniteDouble(mixConfig.fineAggRatio) ?: 0.0)
        val caRatio = max(0.0, UnitConversions.toFiniteDouble(mixConfig.coarseAggRatio) ?: 0.0)
        val mode = mixConfig.mode.ifEmpty { "nominal_m20" }.trim().lowercase()

        val cementM3: Double
        val cementBags: Double
        val cementKg: Double
        val sandM3: Double
        val aggTotalM3: Double

        when (mode) {
            "design" -> {
                val dosage = max(0.0, UnitConversions.toFiniteDouble(mixConfig.cementKgPerM3) ?: 0.0)
                cementKg = grossWetM3 * dosage
                cementBags = cementKg / UnitConversions.CEMENT_BAG_WEIGHT_KG
                cementM3 = cementBags * UnitConversions.CEMENT_BAG_VOL_M3
                val remM3 = max(0.0, dryVolM3 - cementM3)
                val faFracRaw = UnitConversions.toFiniteDouble(mixConfig.fineAggFraction)
                val faFrac = min(1.0, max(0.0, faFracRaw ?: 0.35))
                sandM3 = remM3 * faFrac
                aggTotalM3 = remM3 * (1.0 - faFrac)
            }
            "custom" -> {
                val bagsPerM3 = max(0.0, UnitConversions.toFiniteDouble(mixConfig.bagsPerM3) ?: 0.0)
                cementBags = grossWetM3 * bagsPerM3
                cementKg = cementBags * UnitConversions.CEMENT_BAG_WEIGHT_KG
                cementM3 = cementBags * UnitConversions.CEMENT_BAG_VOL_M3
                val remM3 = max(0.0, dryVolM3 - cementM3)
                val ratioSum = faRatio + caRatio
                if (ratioSum > 0.0) {
                    sandM3 = remM3 * (faRatio / ratioSum)
                    aggTotalM3 = remM3 * (caRatio / ratioSum)
                } else {
                    sandM3 = 0.0
                    aggTotalM3 = 0.0
                }
            }
            else -> {
                val sumParts = 1.0 + faRatio + caRatio
                cementM3 = if (sumParts > 0.0) dryVolM3 / sumParts else 0.0
                cementBags = cementM3 / UnitConversions.CEMENT_BAG_VOL_M3
                cementKg = cementBags * UnitConversions.CEMENT_BAG_WEIGHT_KG
                sandM3 = faRatio * cementM3
                aggTotalM3 = caRatio * cementM3
            }
        }

        val agg20Raw = UnitConversions.toFiniteDouble(mixConfig.agg20mmRatio)
        val agg20Ratio = min(1.0, max(0.0, agg20Raw ?: 0.36))
        val agg20mmM3 = aggTotalM3 * agg20Ratio
        val agg10mmM3 = aggTotalM3 * (1.0 - agg20Ratio)

        val sandKg = sandM3 * UnitConversions.SAND_DENSITY_KG_M3
        val sandCuft = sandM3 * UnitConversions.M3_TO_CUFT
        val sandBrass = sandCuft / UnitConversions.CUFT_PER_BRASS

        val aggKg = aggTotalM3 * UnitConversions.STONE_DENSITY_KG_M3
        val agg20mmKg = agg20mmM3 * UnitConversions.STONE_DENSITY_KG_M3
        val agg10mmKg = agg10mmM3 * UnitConversions.STONE_DENSITY_KG_M3

        return MaterialBreakdown(
            netWetM3 = UnitConversions.roundHalfUp(netWetM3, 4),
            grossWetM3 = UnitConversions.roundHalfUp(grossWetM3, 4),
            dryVolM3 = UnitConversions.roundHalfUp(dryVolM3, 4),
            grossWetCuft = UnitConversions.roundHalfUp(grossWetCuft, 4),
            grossWetBrass = UnitConversions.roundHalfUp(grossWetBrass, 4),
            cementM3 = UnitConversions.roundHalfUp(cementM3, 4),
            cementBags = UnitConversions.roundHalfUp(cementBags, 2),
            cementKg = UnitConversions.roundHalfUp(cementKg, 2),
            sandM3 = UnitConversions.roundHalfUp(sandM3, 4),
            sandKg = UnitConversions.roundHalfUp(sandKg, 2),
            sandCuft = UnitConversions.roundHalfUp(sandCuft, 4),
            sandBrass = UnitConversions.roundHalfUp(sandBrass, 4),
            aggTotalM3 = UnitConversions.roundHalfUp(aggTotalM3, 4),
            agg20mmM3 = UnitConversions.roundHalfUp(agg20mmM3, 4),
            agg10mmM3 = UnitConversions.roundHalfUp(agg10mmM3, 4),
            aggKg = UnitConversions.roundHalfUp(aggKg, 2),
            agg20mmKg = UnitConversions.roundHalfUp(agg20mmKg, 2),
            agg10mmKg = UnitConversions.roundHalfUp(agg10mmKg, 2),
        )
    }

    /** Calculate deterministic concrete, aggregate, steel BBS, and commercial bundle BOQ. */
    fun calculateProjectBoq(members: List<MemberInput>, mixConfig: MixConfig): BoqResult {
        val projectWarnings = mutableListOf<String>()
        val memberResults = mutableListOf<MemberResult>()
        var totalNetWetM3 = 0.0
        var totalSteelKgRaw = 0.0
        val diaTotals = mutableMapOf<Int, Pair<Double, Double>>()

        for (member in members) {
            val mWarnings = mutableListOf<String>()
            val cGrade = (member.concreteGrade?.trim()?.ifEmpty { null } ?: mixConfig.concreteGrade.trim()).uppercase()
            val sGrade = member.steelGrade?.trim()?.ifEmpty { null } ?: mixConfig.steelGrade.trim().ifEmpty { null }
            if (cGrade == "M15") {
                addWarning(mWarnings, "PCC_ONLY_M15_IN_RCC")
            }

            val qtyRaw = UnitConversions.toFiniteDouble(member.qty)
            val qtyValid = qtyRaw != null && qtyRaw > 0.0
            if (!qtyValid) {
                addWarning(mWarnings, "NON_POSITIVE_QTY")
            }
            val qty = if (qtyValid) floor(qtyRaw!!).toInt() else 0

            val ldFactor = UnitConversions.getLdFactor(cGrade.ifEmpty { null }, sGrade)
            val mType = member.memberType.trim().lowercase()

            val (mVol, entries) = when (mType) {
                "slab" -> calcSlab(member, qty, ldFactor, mWarnings)
                "beam" -> calcBeam(member, qty, ldFactor, mixConfig.beamCoverMm, mWarnings)
                "column" -> calcColumn(member, qty, ldFactor, mWarnings)
                "footing" -> calcFooting(member, qty, ldFactor, mWarnings)
                "staircase" -> calcStaircase(member, qty, ldFactor, mWarnings)
                "shear_wall" -> calcShearWall(member, qty, ldFactor, mWarnings)
                else -> {
                    addWarning(mWarnings, "UNSUPPORTED_MEMBER_TYPE_${mType.uppercase()}")
                    0.0 to emptyList()
                }
            }

            totalNetWetM3 += mVol
            var mSteelRaw = 0.0
            val bbsLines = mutableListOf<BbsLineItem>()
            for ((item, lenRaw, wtRaw) in entries) {
                if (item.count <= 0) continue
                bbsLines.add(item)
                mSteelRaw += wtRaw
                val (prevLen, prevWt) = diaTotals[item.diaMm] ?: (0.0 to 0.0)
                diaTotals[item.diaMm] = (prevLen + lenRaw) to (prevWt + wtRaw)
            }

            totalSteelKgRaw += mSteelRaw
            val intensityRaw = if (mVol > 0.0) mSteelRaw / mVol else 0.0
            memberResults.add(
                MemberResult(
                    id = member.id,
                    netWetM3 = UnitConversions.roundHalfUp(mVol, 4),
                    steelKg = UnitConversions.roundHalfUp(mSteelRaw, 2),
                    steelIntensityKgM3 = UnitConversions.roundHalfUp(intensityRaw, 2),
                    warnings = mWarnings,
                    bbsLines = bbsLines,
                ),
            )
            for (wCode in mWarnings) {
                addWarning(projectWarnings, wCode)
            }
        }

        if (mixConfig.concreteGrade.trim().uppercase() == "M15") {
            addWarning(projectWarnings, "PCC_ONLY_M15_IN_RCC")
        }

        val barSummary = diaTotals.keys.sorted().map { diaMm ->
            val (lenRaw, wtRaw) = diaTotals.getValue(diaMm)
            val bars12m = if (lenRaw > 0.0) ceil((lenRaw - 1e-9) / UnitConversions.STANDARD_BAR_LENGTH_M).toInt() else 0
            val perBundle = UnitConversions.BUNDLE_COUNTS_BY_DIA[diaMm] ?: 1
            val bundles = if (bars12m > 0) ceil(bars12m.toDouble() / perBundle).toInt() else 0
            BarSummary(
                diaMm = diaMm,
                totalLengthM = UnitConversions.roundHalfUp(lenRaw, 2),
                weightKg = UnitConversions.roundHalfUp(wtRaw, 2),
                bars12m = bars12m,
                bundles = bundles,
            )
        }

        val materials = calcMixMaterials(totalNetWetM3, mixConfig)
        val bindingWireRaw = (totalSteelKgRaw / 1000.0) * UnitConversions.BINDING_WIRE_KG_PER_MT

        return BoqResult(
            materials = materials,
            totalNetSteelKg = UnitConversions.roundHalfUp(totalSteelKgRaw, 2),
            totalBindingWireKg = UnitConversions.roundHalfUp(bindingWireRaw, 2),
            barSummary = barSummary,
            members = memberResults,
            warnings = projectWarnings,
        )
    }
}
