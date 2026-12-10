package com.civilquant.offline.domain

import java.math.BigDecimal
import java.math.RoundingMode
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.sqrt

data class RawStage3Row(
    val rowId: String,
    val elementType: String,
    val mark: String,
    val width: String = "",
    val depthOrThick: String = "",
    val spanOrLength: String = "",
    val breadth: String = "",
    val planCount: Any = "1",
    val concreteGrade: String = "",
    val steelGrade: String = "",
    val mainRebarSpec: String = "",
    val distOrSecRebarSpec: String = "",
    val stirrupOrTieSpec: String = "",
    val sourceUnit: String = "",
    val statusFlag: String = "OK",
    val manualReviewStatus: String = "VERIFIED",
)

data class SignOffState(
    var isValid: Boolean = true,
    var invalidatedReason: String? = null,
    val signedBy: String? = null,
    val snapshotSha256: String? = null,
    val acknowledgedWarnings: List<String> = emptyList(),
)

data class BoundsViolation(
    val code: String,
    val memberId: String? = null,
    val severity: String = "error",
    val message: String = "",
    val actual: Any? = null,
    val expected: Any? = null,
    val patchableRule: String? = null,
)

data class AutoPatch(
    val rule: String,
    val memberId: String,
    val fieldName: String,
    val oldValue: Any?,
    val newValue: Any?,
    val reason: String = "",
)

data class BaselineVerificationReport(
    val passed: Boolean,
    val stage5Unlocked: Boolean,
    val baselineVolumesM3: Map<String, Double> = emptyMap(),
    val violations: List<BoundsViolation> = emptyList(),
    val patchesApplied: List<AutoPatch> = emptyList(),
    val recalcPasses: Int = 0,
    val minSteelPct: Map<String, Double> = emptyMap(),
    val maxSteelPct: Double = 4.0,
    val intensityBoundsKgM3: Map<String, Pair<Double, Double>> = DEFAULT_INTENSITY_BOUNDS_KG_M3,
    val checkedMembers: Int = 0,
    val conservationPassed: Boolean = true,
) {
    companion object {
        val DEFAULT_INTENSITY_BOUNDS_KG_M3: Map<String, Pair<Double, Double>> = mapOf(
            "slab" to (20.0 to 180.0),
            "beam" to (45.0 to 350.0),
            "column" to (50.0 to 450.0),
            "footing" to (25.0 to 160.0),
            "staircase" to (35.0 to 190.0),
            "shear_wall" to (55.0 to 320.0),
        )
    }
}

data class VerifiedCalculationResult(
    val boqResult: BoqResult,
    val report: BaselineVerificationReport,
    val signoff: SignOffState,
)

/**
 * Non-circular baseline bounds verifier and max-2 recalculation loop (Stage 4C).
 * Uses its own standalone dimension parser and engineering bounds without sharing parser/constant helpers.
 */
object BaselineBoundsChecker {

    private const val INCH_TO_M: Double = 0.0254
    private const val FOOT_TO_M: Double = 0.3048
    private const val LOCAL_DRY_VOL_FACTOR: Double = 1.54
    private const val UNIT_WEIGHT_DENOM: Double = 162.2

    private val ALLOWED_PATCH_RULES: Set<String> = setOf(
        "mm_in_stirrup_swap",
        "ft_in_unit_mismatch",
        "qty_double_count",
    )

    private val INTENSITY_BOUNDS_KG_M3: Map<String, Pair<Double, Double>> =
        BaselineVerificationReport.DEFAULT_INTENSITY_BOUNDS_KG_M3

    private val FT_IN_RE = Regex(
        """^\s*([+-]?\d+(?:\.\d+)?)\s*(?:'|ft|feet|foot)(?:[\s-]*(\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)?)?\s*$""",
        RegexOption.IGNORE_CASE,
    )
    private val IN_ONLY_RE = Regex(
        """^\s*([+-]?\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)\s*$""",
        RegexOption.IGNORE_CASE,
    )
    private val METRIC_DIM_RE = Regex(
        """^\s*([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m)\s*$""",
        RegexOption.IGNORE_CASE,
    )
    private val PLAIN_NUM_RE = Regex("""^\s*([+-]?\d+(?:\.\d+)?)\s*$""")
    private val MULTI_DIM_SPLIT_RE = Regex("""\s*(?:\u00d7|[xX*])\s*""")

    private val COUNT_DIA_RE = Regex(
        """(\d+)\s*[-xX\u00d7]\s*(\d+(?:\.\d+)?)\s*mm(?:\s+(top|bot|bottom|extra|starters?))?""",
        RegexOption.IGNORE_CASE,
    )
    private val SPACING_SPEC_RE = Regex(
        """(?:(\d+)\s*L\b[\s-]*)?(?:\d+\s*[- ]?curtains?\s*)?(\d+(?:\.\d+)?)\s*mm\s*@\s*(\d+(?:\.\d+)?)\s*(?:/\s*(\d+(?:\.\d+)?)\s*)?(mm|cm|m|"|in)?""",
        RegexOption.IGNORE_CASE,
    )
    private val FY_RE = Regex("""(\d{3,4})""")

    private val UNIT_CONVERSION_RATIOS: List<Double> = listOf(
        1.0 / INCH_TO_M,
        1.0 / FOOT_TO_M,
        1000.0,
        100.0,
        INCH_TO_M,
        FOOT_TO_M,
        0.001,
        0.01,
    )

    private data class CountDiaSpec(
        val count: Int,
        val diaMm: Double,
        val role: String,
    )

    private data class SpacingSpec(
        val legs: Int,
        val hasLegs: Boolean,
        val diaMm: Double,
        val s1M: Double,
        val s2M: Double,
    )

    private fun roundDecimals(value: Double, decimals: Int): Double {
        if (!value.isFinite()) return 0.0
        val rounded = BigDecimal.valueOf(value).setScale(decimals, RoundingMode.HALF_UP).toDouble()
        return if (rounded == 0.0) 0.0 else rounded
    }

    private fun normalizeText(raw: String): String = raw
        .replace("\u2032", "'")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2033", "\"")
        .replace("\u201d", "\"")
        .replace("\u201c", "\"")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
        .trim()

    private fun safeDouble(raw: Any?): Double? {
        if (raw == null || raw is Boolean) return null
        if (raw is Number) {
            val v = raw.toDouble()
            return if (v.isFinite()) v else null
        }
        if (raw is String) {
            val cleaned = raw.trim()
            if (cleaned.isEmpty()) return null
            val v = cleaned.toDoubleOrNull() ?: return null
            return if (v.isFinite()) v else null
        }
        return null
    }

    /** Independently parse an ASCII/Unicode imperial or metric dimension into meters. */
    fun independentParseDimM(raw: String): Double = independentParseDimM(raw as Any?)

    fun independentParseDimM(raw: Any?): Double {
        if (raw == null || raw is Boolean) return 0.0
        if (raw is Number) {
            val v = raw.toDouble()
            return if (v.isFinite() && v > 0.0) v else 0.0
        }
        if (raw !is String) return 0.0

        val text = normalizeText(raw)
        if (text.isEmpty()) return 0.0

        FT_IN_RE.matchEntire(text)?.let { m ->
            val feet = m.groupValues[1].toDouble()
            val inches = m.groupValues[2].takeIf { it.isNotEmpty() }?.toDouble() ?: 0.0
            val meters = feet * FOOT_TO_M + inches * INCH_TO_M
            return if (meters.isFinite() && meters > 0.0) meters else 0.0
        }

        IN_ONLY_RE.matchEntire(text)?.let { m ->
            val meters = m.groupValues[1].toDouble() * INCH_TO_M
            return if (meters.isFinite() && meters > 0.0) meters else 0.0
        }

        METRIC_DIM_RE.matchEntire(text)?.let { m ->
            val num = m.groupValues[1].toDouble()
            val unit = m.groupValues[2].lowercase()
            val scale = when (unit) {
                "mm" -> 0.001
                "cm" -> 0.01
                else -> 1.0
            }
            val meters = num * scale
            return if (meters.isFinite() && meters > 0.0) meters else 0.0
        }

        if (PLAIN_NUM_RE.matches(text)) {
            val v = safeDouble(text)
            return if (v != null && v > 0.0) v else 0.0
        }

        return 0.0
    }

    /** Parse multiplication-delimited dimension strings (e.g. '9" x 18" x 10\'') into meters. */
    fun independentParseDimsM(raw: String): List<Double> {
        val text = normalizeText(raw)
        if (text.isEmpty()) return emptyList()
        val parts = MULTI_DIM_SPLIT_RE.split(text).map { it.trim() }.filter { it.isNotEmpty() }
        if (parts.isEmpty()) return emptyList()
        val parsed = mutableListOf<Double>()
        for (part in parts) {
            val v = independentParseDimM(part)
            if (v <= 0.0) return emptyList()
            parsed.add(v)
        }
        return parsed
    }

    private fun parseSpacingMeters(raw: Any?): Double? {
        val plain = safeDouble(raw)
        if (plain != null) return plain
        if (raw !is String) return null
        val text = normalizeText(raw)
        if (text.isEmpty()) return null
        FT_IN_RE.matchEntire(text)?.let { m ->
            val feet = m.groupValues[1].toDouble()
            val inches = m.groupValues[2].takeIf { it.isNotEmpty() }?.toDouble() ?: 0.0
            val meters = feet * FOOT_TO_M + inches * INCH_TO_M
            return if (meters.isFinite()) meters else null
        }
        IN_ONLY_RE.matchEntire(text)?.let { m ->
            val meters = m.groupValues[1].toDouble() * INCH_TO_M
            return if (meters.isFinite()) meters else null
        }
        METRIC_DIM_RE.matchEntire(text)?.let { m ->
            val num = m.groupValues[1].toDouble()
            val unit = m.groupValues[2].lowercase()
            val scale = when (unit) {
                "mm" -> 0.001
                "cm" -> 0.01
                else -> 1.0
            }
            val meters = num * scale
            return if (meters.isFinite()) meters else null
        }
        return null
    }

    private fun parsePlanCount(raw: Any?): Int {
        if (raw == null || raw is Boolean) return 0
        if (raw is String && raw.trim().isEmpty()) return 1
        val v = safeDouble(raw)
        if (v == null || v <= 0.0) return 0
        val rounded = roundDecimals(v, 0)
        return if (abs(v - rounded) < 1e-6) rounded.toInt() else floor(v).toInt()
    }

    private fun parseFyMpa(steelGrade: String?): Double {
        if (steelGrade.isNullOrEmpty()) return 415.0
        val m = FY_RE.find(steelGrade) ?: return 415.0
        val v = m.groupValues[1].toDouble()
        return if (v > 0.0) v else 415.0
    }

    private fun circleAreaMm2(diaMm: Double): Double =
        if (diaMm > 0.0) PI * (diaMm / 2.0).pow(2) else 0.0

    private fun parseCountDiaSpecs(raw: String): List<CountDiaSpec> {
        if (raw.isEmpty()) return emptyList()
        val text = normalizeText(raw)
        val specs = mutableListOf<CountDiaSpec>()
        for (m in COUNT_DIA_RE.findAll(text)) {
            val cnt = m.groupValues[1].toInt()
            val dia = m.groupValues[2].toDouble()
            val roleRaw = m.groupValues[3].trim().lowercase()
            val role = when {
                roleRaw == "bottom" -> "bot"
                roleRaw.startsWith("starter") -> "starter"
                else -> roleRaw
            }
            specs.add(CountDiaSpec(cnt, dia, role))
        }
        return specs
    }

    private fun parseSpacingSpecs(raw: String): List<SpacingSpec> {
        if (raw.isEmpty()) return emptyList()
        val text = normalizeText(raw)
        val specs = mutableListOf<SpacingSpec>()
        for (m in SPACING_SPEC_RE.findAll(text)) {
            val hasLegs = m.groupValues[1].isNotEmpty()
            val legs = if (hasLegs) m.groupValues[1].toInt() else 2
            val diaMm = m.groupValues[2].toDouble()
            val rawS1 = m.groupValues[3].toDouble()
            val rawS2 = m.groupValues[4].takeIf { it.isNotEmpty() }?.toDouble() ?: 0.0
            val unit = m.groupValues[5].ifEmpty { "mm" }.lowercase()
            val scale = when (unit) {
                "mm" -> 0.001
                "cm" -> 0.01
                "\"", "in" -> INCH_TO_M
                else -> 1.0
            }
            specs.add(SpacingSpec(legs, hasLegs, diaMm, rawS1 * scale, rawS2 * scale))
        }
        return specs
    }

    private fun parseSpacingSpec(raw: String): SpacingSpec? =
        parseSpacingSpecs(raw).firstOrNull()

    private fun parseRawDimTriplet(row: RawStage3Row): Triple<Double, Double, Double> {
        val w = independentParseDimM(row.width)
        val d = independentParseDimM(row.depthOrThick)
        val l = independentParseDimM(row.spanOrLength)
        if (w == 0.0 && row.width.isNotEmpty()) {
            val dims = independentParseDimsM(row.width)
            if (dims.size == 3 && d == 0.0 && l == 0.0) {
                return Triple(dims[0], dims[1], dims[2])
            }
            if (dims.size == 2 && d == 0.0) {
                return Triple(dims[0], dims[1], l)
            }
        }
        return Triple(w, d, l)
    }

    private fun parseFootingDepths(rawDepth: String): Pair<Double, Double> {
        if (rawDepth.isEmpty()) return 0.0 to 0.0
        if ("/" in rawDepth) {
            val parts = rawDepth.split("/", limit = 2).map { it.trim() }
            val dEdge = independentParseDimM(parts[0])
            val parsedTotal = independentParseDimM(parts[1])
            val dTotal = if (parsedTotal > 0.0) parsedTotal else dEdge
            return dEdge to dTotal
        }
        val dSingle = independentParseDimM(rawDepth)
        return dSingle to dSingle
    }

    private fun extractExpectedRawDims(
        member: MemberInput,
        row: RawStage3Row?,
    ): Pair<Map<String, Double>, Double> {
        val mType = member.memberType.trim().lowercase()
        val qty = if (row != null) parsePlanCount(row.planCount) else parsePlanCount(member.qty)
        if (qty <= 0) return emptyMap<String, Double>() to 0.0

        when (mType) {
            "column" -> {
                val (b, d, h) = if (row != null) {
                    parseRawDimTriplet(row)
                } else {
                    Triple(
                        independentParseDimM(member.widthM),
                        independentParseDimM(member.depthM),
                        independentParseDimM(member.heightM),
                    )
                }
                val dimMap = mapOf("width_m" to b, "depth_m" to d, "height_m" to h)
                return dimMap to (b * d * h * qty)
            }
            "beam" -> {
                val b: Double
                val d: Double
                val length: Double
                val tSlab: Double
                if (row != null) {
                    val triplet = parseRawDimTriplet(row)
                    b = triplet.first
                    d = triplet.second
                    length = triplet.third
                    tSlab = independentParseDimM(row.breadth)
                } else {
                    b = independentParseDimM(member.widthM)
                    d = independentParseDimM(member.depthM)
                    length = independentParseDimM(member.lengthM)
                    tSlab = independentParseDimM(member.slabThicknessM)
                }
                val dimMap = mapOf(
                    "width_m" to b,
                    "depth_m" to d,
                    "length_m" to length,
                    "slab_thickness_m" to tSlab,
                )
                val netD = max(0.0, d - tSlab)
                return dimMap to (b * netD * length * qty)
            }
            "slab" -> {
                val lx: Double
                val ly: Double
                val tM: Double
                if (row != null) {
                    val triplet = parseRawDimTriplet(row)
                    tM = triplet.second
                    lx = triplet.third
                    ly = independentParseDimM(row.breadth)
                } else {
                    lx = independentParseDimM(member.lxM)
                    ly = independentParseDimM(member.lyM)
                    tM = independentParseDimM(member.thicknessM)
                }
                val dimMap = mapOf("lx_m" to lx, "ly_m" to ly, "thickness_m" to tM)
                var vol = lx * ly * tM * qty
                if (member.subtype.trim().lowercase() == "sunk") {
                    val dropD = independentParseDimM(member.dropDepthM)
                    val wallT = independentParseDimM(member.wallThickM)
                    vol += 2.0 * (lx + ly) * dropD * wallT * qty
                }
                return dimMap to vol
            }
            "footing" -> {
                val length: Double
                val breadth: Double
                val dEdge: Double
                val dTotal: Double
                if (row != null) {
                    val lenParsed = independentParseDimM(row.spanOrLength)
                    length = if (lenParsed > 0.0) lenParsed else independentParseDimM(row.width)
                    val brParsed = independentParseDimM(row.breadth)
                    breadth = if (brParsed > 0.0) brParsed else independentParseDimM(row.width)
                    val depths = parseFootingDepths(row.depthOrThick)
                    dEdge = depths.first
                    dTotal = depths.second
                } else {
                    length = independentParseDimM(member.lengthM)
                    breadth = independentParseDimM(member.breadthM)
                    dEdge = independentParseDimM(member.edgeDepthM)
                    val parsedTotal = independentParseDimM(member.totalDepthM)
                    dTotal = if (parsedTotal > 0.0) parsedTotal else dEdge
                }
                val dimMap = mapOf(
                    "length_m" to length,
                    "breadth_m" to breadth,
                    "edge_depth_m" to dEdge,
                    "total_depth_m" to dTotal,
                )
                val vPad = length * breadth * dEdge
                val colW = independentParseDimM(member.colWidthM)
                val colD = independentParseDimM(member.colDepthM)
                var vSlope = 0.0
                if (dTotal > dEdge && colW > 0.0 && colD > 0.0) {
                    val aTop = colW * colD
                    val aBot = length * breadth
                    vSlope = ((dTotal - dEdge) / 3.0) * (aTop + aBot + sqrt(aTop * aBot))
                }
                return dimMap to ((vPad + vSlope) * qty)
            }
            "staircase" -> {
                val width: Double
                val tWaist: Double
                val run: Double
                val rise: Double
                if (row != null) {
                    width = independentParseDimM(row.width)
                    tWaist = independentParseDimM(row.depthOrThick)
                    run = independentParseDimM(row.spanOrLength)
                    rise = independentParseDimM(row.breadth)
                } else {
                    width = independentParseDimM(member.widthM)
                    tWaist = independentParseDimM(member.waistThicknessM)
                    run = independentParseDimM(member.runM)
                    rise = independentParseDimM(member.riseM)
                }
                val dimMap = mapOf(
                    "width_m" to width,
                    "waist_thickness_m" to tWaist,
                    "run_m" to run,
                    "rise_m" to rise,
                )
                val slopeLen = hypot(run, rise)
                val tread = independentParseDimM(member.treadM)
                val riser = independentParseDimM(member.riserM)
                val nSteps = max(0, member.numSteps)
                val landingLen = independentParseDimM(member.landingLengthM)
                val nLandings = max(0, member.numLandings)
                val vWaist = slopeLen * width * tWaist
                val vSteps = 0.5 * tread * riser * width * nSteps
                val vLand = landingLen * width * tWaist * nLandings
                return dimMap to ((vWaist + vSteps + vLand) * qty)
            }
            "shear_wall" -> {
                val thick: Double
                val height: Double
                val length: Double
                if (row != null) {
                    thick = independentParseDimM(row.width)
                    height = independentParseDimM(row.depthOrThick)
                    length = independentParseDimM(row.spanOrLength)
                } else {
                    thick = independentParseDimM(member.thicknessM)
                    height = independentParseDimM(member.heightM)
                    length = independentParseDimM(member.lengthM)
                }
                val dimMap = mapOf("thickness_m" to thick, "height_m" to height, "length_m" to length)
                return dimMap to (length * height * thick * qty)
            }
            else -> return emptyMap<String, Double>() to 0.0
        }
    }

    private fun checkBbsLinesSanity(
        memberId: String,
        memberResult: MemberResult,
        violations: MutableList<BoundsViolation>,
    ) {
        for (line in memberResult.bbsLines) {
            if (line.count <= 0) continue
            if (line.cutLengthM <= 0.0) {
                violations.add(
                    BoundsViolation(
                        code = "INVALID_CUT_LENGTH",
                        memberId = memberId,
                        message = "BBS line ${line.mark} has non-positive cut length ${line.cutLengthM}.",
                        actual = line.cutLengthM,
                        expected = "> 0.0",
                    ),
                )
                continue
            }
            val minExpectedLen = line.count * line.cutLengthM - 0.15
            if (line.totalLengthM < minExpectedLen) {
                violations.add(
                    BoundsViolation(
                        code = "BBS_LENGTH_MISMATCH",
                        memberId = memberId,
                        message = "BBS line ${line.mark} total length ${line.totalLengthM} < count * cut_len.",
                        actual = line.totalLengthM,
                        expected = ">= ${"%.2f".format(minExpectedLen)}",
                    ),
                )
            }
            val expectedWt = line.totalLengthM * line.diaMm.toDouble().pow(2) / UNIT_WEIGHT_DENOM
            val wtTol = max(0.15, 0.01 * expectedWt)
            if (abs(line.weightKg - expectedWt) > wtTol) {
                violations.add(
                    BoundsViolation(
                        code = "BBS_WEIGHT_MISMATCH",
                        memberId = memberId,
                        message = "BBS line ${line.mark} weight ${line.weightKg} differs from d^2/162.2*L (${"%.2f".format(expectedWt)}).",
                        actual = line.weightKg,
                        expected = "${"%.2f".format(expectedWt)} +/- ${"%.2f".format(wtTol)}",
                    ),
                )
            }
        }
    }

    private fun isDiaSpacingSwapped(dia: Double?, sp: Double?): Boolean {
        if (dia == null || sp == null || dia < 50.0) return false
        return (sp > 0.0 && sp <= 0.032) || (sp in 6.0..32.0)
    }

    private fun formatCompact(v: Double): String =
        if (v == v.toLong().toDouble()) v.toLong().toString() else v.toString()

    private fun checkStirrupOrTieSpacingSanity(
        member: MemberInput,
        row: RawStage3Row?,
        violations: MutableList<BoundsViolation>,
    ) {
        val mType = member.memberType.trim().lowercase()
        when (mType) {
            "beam" -> {
                val sp = parseSpacingMeters(member.stirrupSpacingM)
                val dia = safeDouble(member.stirrupDiaMm)
                if (isDiaSpacingSwapped(dia, sp)) {
                    violations.add(
                        BoundsViolation(
                            code = "STIRRUP_DIA_SPACING_SWAPPED",
                            memberId = member.id,
                            message = "Beam stirrup dia ($dia) and spacing ($sp) appear swapped.",
                            actual = "dia=$dia, sp=$sp",
                            expected = "dia in mm <= 32, spacing in m",
                            patchableRule = "mm_in_stirrup_swap",
                        ),
                    )
                } else if (sp != null && sp >= 10.0) {
                    violations.add(
                        BoundsViolation(
                            code = "STIRRUP_SPACING_UNIT_ERROR",
                            memberId = member.id,
                            message = "Beam stirrup spacing $sp m appears to be in mm.",
                            actual = sp,
                            expected = "< 1.0 m",
                            patchableRule = "mm_in_stirrup_swap",
                        ),
                    )
                }
            }
            "column" -> {
                val sConf = parseSpacingMeters(member.tieConfSpacingM)
                val sUnconf = parseSpacingMeters(member.tieUnconfSpacingM)
                val dia = safeDouble(member.tieDiaMm)
                if (isDiaSpacingSwapped(dia, sConf)) {
                    violations.add(
                        BoundsViolation(
                            code = "TIE_DIA_SPACING_SWAPPED",
                            memberId = member.id,
                            message = "Column tie dia ($dia) and spacing ($sConf) appear swapped.",
                            actual = "dia=$dia, sp=$sConf",
                            expected = "dia in mm <= 32, spacing in m",
                            patchableRule = "mm_in_stirrup_swap",
                        ),
                    )
                }
                if ((sConf != null && sConf >= 10.0) || (sUnconf != null && sUnconf >= 10.0)) {
                    violations.add(
                        BoundsViolation(
                            code = "TIE_SPACING_UNIT_ERROR",
                            memberId = member.id,
                            message = "Column tie spacing >= 10 m appears to be in mm.",
                            actual = "conf=$sConf, unconf=$sUnconf",
                            expected = "< 1.0 m",
                            patchableRule = "mm_in_stirrup_swap",
                        ),
                    )
                }
            }
            "shear_wall" -> {
                val btSp = parseSpacingMeters(member.boundaryTieSpacingM)
                val btDia = safeDouble(member.boundaryTieDiaMm)
                if (isDiaSpacingSwapped(btDia, btSp)) {
                    violations.add(
                        BoundsViolation(
                            code = "BOUNDARY_TIE_DIA_SPACING_SWAPPED",
                            memberId = member.id,
                            message = "Shear wall boundary tie dia ($btDia) and spacing ($btSp) appear swapped.",
                            actual = "dia=$btDia, sp=$btSp",
                            expected = "dia in mm <= 32, spacing in m",
                            patchableRule = "mm_in_stirrup_swap",
                        ),
                    )
                } else if (btSp != null && btSp >= 10.0) {
                    violations.add(
                        BoundsViolation(
                            code = "BOUNDARY_TIE_SPACING_UNIT_ERROR",
                            memberId = member.id,
                            message = "Shear wall boundary tie spacing $btSp m appears to be in mm.",
                            actual = btSp,
                            expected = "< 1.0 m",
                            patchableRule = "mm_in_stirrup_swap",
                        ),
                    )
                }
            }
        }

        if (row != null && row.stirrupOrTieSpec.isNotEmpty()) {
            val parsedSpec = parseSpacingSpec(row.stirrupOrTieSpec)
            if (parsedSpec != null && parsedSpec.s1M > 0.0) {
                val rawS1M = parsedSpec.s1M
                when (mType) {
                    "beam" -> {
                        val sp = parseSpacingMeters(member.stirrupSpacingM) ?: 0.0
                        if (sp > 0.0 && abs(sp / rawS1M - 1000.0) < 10.0) {
                            if (violations.none { it.memberId == member.id && it.patchableRule == "mm_in_stirrup_swap" }) {
                                violations.add(
                                    BoundsViolation(
                                        code = "STIRRUP_SPACING_UNIT_ERROR",
                                        memberId = member.id,
                                        message = "Stirrup spacing ${sp}m is 1000x raw spec ${rawS1M}m.",
                                        actual = sp,
                                        expected = rawS1M,
                                        patchableRule = "mm_in_stirrup_swap",
                                    ),
                                )
                            }
                        }
                    }
                    "column" -> {
                        val sConf = parseSpacingMeters(member.tieConfSpacingM) ?: 0.0
                        if (sConf > 0.0 && abs(sConf / rawS1M - 1000.0) < 10.0) {
                            if (violations.none { it.memberId == member.id && it.patchableRule == "mm_in_stirrup_swap" }) {
                                violations.add(
                                    BoundsViolation(
                                        code = "TIE_SPACING_UNIT_ERROR",
                                        memberId = member.id,
                                        message = "Column tie spacing ${sConf}m is 1000x raw spec ${rawS1M}m.",
                                        actual = sConf,
                                        expected = rawS1M,
                                        patchableRule = "mm_in_stirrup_swap",
                                    ),
                                )
                            }
                        }
                    }
                    "shear_wall" -> {
                        val btSp = parseSpacingMeters(member.boundaryTieSpacingM) ?: 0.0
                        if (btSp > 0.0 && abs(btSp / rawS1M - 1000.0) < 10.0) {
                            if (violations.none { it.memberId == member.id && it.patchableRule == "mm_in_stirrup_swap" }) {
                                violations.add(
                                    BoundsViolation(
                                        code = "BOUNDARY_TIE_SPACING_UNIT_ERROR",
                                        memberId = member.id,
                                        message = "Boundary tie spacing ${btSp}m is 1000x raw spec ${rawS1M}m.",
                                        actual = btSp,
                                        expected = rawS1M,
                                        patchableRule = "mm_in_stirrup_swap",
                                    ),
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    private fun checkCountDiaMatch(
        memberId: String,
        label: String,
        expectedCnt: Int,
        expectedDia: Double,
        actualCnt: Int,
        actualDia: Double,
        violations: MutableList<BoundsViolation>,
    ) {
        if (actualCnt != expectedCnt || abs(actualDia - expectedDia) > 1e-6) {
            violations.add(
                BoundsViolation(
                    code = "RAW_REBAR_MISMATCH",
                    memberId = memberId,
                    message = "$label rebar ($actualCnt-${formatCompact(actualDia)}mm) disagrees with Stage 3 spec ($expectedCnt-${formatCompact(expectedDia)}mm).",
                    actual = "$actualCnt-${formatCompact(actualDia)}mm",
                    expected = "$expectedCnt-${formatCompact(expectedDia)}mm",
                ),
            )
        }
    }

    private fun checkSpacingSpecMatch(
        memberId: String,
        label: String,
        rawSpec: SpacingSpec,
        actualDia: Double,
        actualS1M: Double,
        violations: MutableList<BoundsViolation>,
        actualLegs: Int? = null,
        actualS2M: Double? = null,
        skipDiaSpacingOnSwap: Boolean = false,
    ) {
        if (rawSpec.hasLegs && actualLegs != null && actualLegs != rawSpec.legs) {
            violations.add(
                BoundsViolation(
                    code = "RAW_REBAR_MISMATCH",
                    memberId = memberId,
                    message = "$label legs (${actualLegs}L) disagrees with Stage 3 spec (${rawSpec.legs}L).",
                    actual = "${actualLegs}L",
                    expected = "${rawSpec.legs}L",
                ),
            )
        }
        if (skipDiaSpacingOnSwap) return
        val diaDiff = abs(actualDia - rawSpec.diaMm) > 1e-6
        val s1Diff = rawSpec.s1M > 0.0 && abs(actualS1M - rawSpec.s1M) > 1e-4
        val s2Diff = rawSpec.s2M > 0.0 && actualS2M != null && abs(actualS2M - rawSpec.s2M) > 1e-4
        if (diaDiff || s1Diff || s2Diff) {
            val expStr = "${formatCompact(rawSpec.diaMm)}mm @ ${formatCompact(rawSpec.s1M)}m" +
                if (rawSpec.s2M > 0.0) "/${formatCompact(rawSpec.s2M)}m" else ""
            val actStr = "${formatCompact(actualDia)}mm @ ${formatCompact(actualS1M)}m" +
                if (rawSpec.s2M > 0.0 && actualS2M != null) "/${formatCompact(actualS2M)}m" else ""
            violations.add(
                BoundsViolation(
                    code = "RAW_REBAR_MISMATCH",
                    memberId = memberId,
                    message = "$label ($actStr) disagrees with Stage 3 spec ($expStr).",
                    actual = actStr,
                    expected = expStr,
                ),
            )
        }
    }

    private fun checkRawRebarSpecs(
        member: MemberInput,
        row: RawStage3Row?,
        violations: MutableList<BoundsViolation>,
    ) {
        if (row == null) return
        val mType = member.memberType.trim().lowercase()
        val hasSwapRule = violations.any { it.memberId == member.id && it.patchableRule == "mm_in_stirrup_swap" }

        val mainRaw = row.mainRebarSpec.trim()
        val distRaw = row.distOrSecRebarSpec.trim()
        val stirrupRaw = row.stirrupOrTieSpec.trim()

        when (mType) {
            "beam" -> {
                if (mainRaw.isNotEmpty()) {
                    val tokens = parseCountDiaSpecs(mainRaw)
                    val tagged = tokens.filter { it.role in setOf("top", "bot", "extra") }
                    if (tagged.isNotEmpty()) {
                        val groups = listOf(
                            Triple("top", member.topBarCount, member.topBarDiaMm),
                            Triple("bot", member.bottomBarCount, member.bottomBarDiaMm),
                            Triple("extra", member.extraBarCount, member.extraBarDiaMm),
                        )
                        for ((role, actCnt, rawDia) in groups) {
                            val roleTokens = tagged.filter { it.role == role }
                            if (roleTokens.size == 1) {
                                checkCountDiaMatch(
                                    member.id,
                                    "beam.$role",
                                    roleTokens[0].count,
                                    roleTokens[0].diaMm,
                                    actCnt,
                                    safeDouble(rawDia) ?: 0.0,
                                    violations,
                                )
                            }
                        }
                    } else if (tokens.size == 1) {
                        val totCnt = member.topBarCount + member.bottomBarCount + member.extraBarCount
                        val firstDia = safeDouble(member.bottomBarDiaMm)
                            ?: safeDouble(member.topBarDiaMm)
                            ?: safeDouble(member.extraBarDiaMm)
                            ?: 0.0
                        checkCountDiaMatch(
                            member.id,
                            "beam.main",
                            tokens[0].count,
                            tokens[0].diaMm,
                            totCnt,
                            firstDia,
                            violations,
                        )
                    }
                }
                if (distRaw.isNotEmpty()) {
                    val distTokens = parseCountDiaSpecs(distRaw)
                    if (distTokens.size == 1) {
                        checkCountDiaMatch(
                            member.id,
                            "beam.extra",
                            distTokens[0].count,
                            distTokens[0].diaMm,
                            member.extraBarCount,
                            safeDouble(member.extraBarDiaMm) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (stirrupRaw.isNotEmpty()) {
                    parseSpacingSpec(stirrupRaw)?.let { spSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "beam.stirrup",
                            spSpec,
                            safeDouble(member.stirrupDiaMm) ?: 0.0,
                            parseSpacingMeters(member.stirrupSpacingM) ?: 0.0,
                            violations,
                            actualLegs = member.stirrupLegs,
                            skipDiaSpacingOnSwap = hasSwapRule,
                        )
                    }
                }
            }
            "column" -> {
                if (mainRaw.isNotEmpty()) {
                    val tokens = parseCountDiaSpecs(mainRaw)
                    if (tokens.size == 1) {
                        checkCountDiaMatch(
                            member.id,
                            "column.primary",
                            tokens[0].count,
                            tokens[0].diaMm,
                            member.primaryBarCount,
                            safeDouble(member.primaryBarDiaMm) ?: 0.0,
                            violations,
                        )
                    } else if (tokens.size >= 2) {
                        checkCountDiaMatch(
                            member.id,
                            "column.primary",
                            tokens[0].count,
                            tokens[0].diaMm,
                            member.primaryBarCount,
                            safeDouble(member.primaryBarDiaMm) ?: 0.0,
                            violations,
                        )
                        checkCountDiaMatch(
                            member.id,
                            "column.secondary",
                            tokens[1].count,
                            tokens[1].diaMm,
                            member.secondaryBarCount,
                            safeDouble(member.secondaryBarDiaMm) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (distRaw.isNotEmpty()) {
                    val distTokens = parseCountDiaSpecs(distRaw)
                    if (distTokens.size == 1) {
                        checkCountDiaMatch(
                            member.id,
                            "column.secondary",
                            distTokens[0].count,
                            distTokens[0].diaMm,
                            member.secondaryBarCount,
                            safeDouble(member.secondaryBarDiaMm) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (stirrupRaw.isNotEmpty()) {
                    parseSpacingSpec(stirrupRaw)?.let { spSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "column.tie",
                            spSpec,
                            safeDouble(member.tieDiaMm) ?: 0.0,
                            parseSpacingMeters(member.tieConfSpacingM) ?: 0.0,
                            violations,
                            actualS2M = parseSpacingMeters(member.tieUnconfSpacingM) ?: 0.0,
                            skipDiaSpacingOnSwap = hasSwapRule,
                        )
                    }
                }
            }
            "slab" -> {
                val bothWays = "both ways" in mainRaw.lowercase()
                if (mainRaw.isNotEmpty()) {
                    parseSpacingSpec(mainRaw)?.let { spSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "slab.main",
                            spSpec,
                            safeDouble(member.mainBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.mainSpacingM) ?: 0.0,
                            violations,
                        )
                        if (bothWays && distRaw.isEmpty()) {
                            checkSpacingSpecMatch(
                                member.id,
                                "slab.dist",
                                spSpec,
                                safeDouble(member.distBarDiaMm) ?: 0.0,
                                parseSpacingMeters(member.distSpacingM) ?: 0.0,
                                violations,
                            )
                        }
                    }
                }
                if (distRaw.isNotEmpty()) {
                    parseSpacingSpec(distRaw)?.let { distSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "slab.dist",
                            distSpec,
                            safeDouble(member.distBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.distSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
            }
            "footing" -> {
                val bothWays = "both ways" in mainRaw.lowercase()
                if (mainRaw.isNotEmpty()) {
                    val specs = parseSpacingSpecs(mainRaw)
                    if (specs.size == 1) {
                        checkSpacingSpecMatch(
                            member.id,
                            "footing.bar_x",
                            specs[0],
                            safeDouble(member.barXDiaMm) ?: 0.0,
                            parseSpacingMeters(member.barXSpacingM) ?: 0.0,
                            violations,
                        )
                        if (bothWays) {
                            checkSpacingSpecMatch(
                                member.id,
                                "footing.bar_y",
                                specs[0],
                                safeDouble(member.barYDiaMm) ?: 0.0,
                                parseSpacingMeters(member.barYSpacingM) ?: 0.0,
                                violations,
                            )
                        }
                    } else if (specs.size >= 2) {
                        checkSpacingSpecMatch(
                            member.id,
                            "footing.bar_x",
                            specs[0],
                            safeDouble(member.barXDiaMm) ?: 0.0,
                            parseSpacingMeters(member.barXSpacingM) ?: 0.0,
                            violations,
                        )
                        checkSpacingSpecMatch(
                            member.id,
                            "footing.bar_y",
                            specs[1],
                            safeDouble(member.barYDiaMm) ?: 0.0,
                            parseSpacingMeters(member.barYSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (distRaw.isNotEmpty()) {
                    val starterTokens = parseCountDiaSpecs(distRaw)
                    if (starterTokens.size == 1) {
                        checkCountDiaMatch(
                            member.id,
                            "footing.starters",
                            starterTokens[0].count,
                            starterTokens[0].diaMm,
                            member.starterCount,
                            safeDouble(member.starterDiaMm) ?: 0.0,
                            violations,
                        )
                    } else {
                        parseSpacingSpec(distRaw)?.let { ySpec ->
                            checkSpacingSpecMatch(
                                member.id,
                                "footing.bar_y",
                                ySpec,
                                safeDouble(member.barYDiaMm) ?: 0.0,
                                parseSpacingMeters(member.barYSpacingM) ?: 0.0,
                                violations,
                            )
                        }
                    }
                }
            }
            "staircase" -> {
                if (mainRaw.isNotEmpty()) {
                    parseSpacingSpec(mainRaw)?.let { spSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "staircase.main",
                            spSpec,
                            safeDouble(member.mainBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.mainSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (distRaw.isNotEmpty()) {
                    parseSpacingSpec(distRaw)?.let { distSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "staircase.dist",
                            distSpec,
                            safeDouble(member.distBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.distSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (stirrupRaw.isNotEmpty()) {
                    parseSpacingSpec(stirrupRaw)?.let { landSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "staircase.landing",
                            landSpec,
                            safeDouble(member.landingBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.landingSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
            }
            "shear_wall" -> {
                if (mainRaw.isNotEmpty()) {
                    parseSpacingSpec(mainRaw)?.let { vSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "shear_wall.vert",
                            vSpec,
                            safeDouble(member.vertBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.vertSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (distRaw.isNotEmpty()) {
                    parseSpacingSpec(distRaw)?.let { hSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "shear_wall.horiz",
                            hSpec,
                            safeDouble(member.horizBarDiaMm) ?: 0.0,
                            parseSpacingMeters(member.horizSpacingM) ?: 0.0,
                            violations,
                        )
                    }
                }
                if (stirrupRaw.isNotEmpty()) {
                    val beTokens = parseCountDiaSpecs(stirrupRaw)
                    if (beTokens.size == 1) {
                        checkCountDiaMatch(
                            member.id,
                            "shear_wall.boundary_vert",
                            beTokens[0].count,
                            beTokens[0].diaMm,
                            member.boundaryBarCount,
                            safeDouble(member.boundaryBarDiaMm) ?: 0.0,
                            violations,
                        )
                    }
                    parseSpacingSpec(stirrupRaw)?.let { btSpec ->
                        checkSpacingSpecMatch(
                            member.id,
                            "shear_wall.boundary_tie",
                            btSpec,
                            safeDouble(member.boundaryTieDiaMm) ?: 0.0,
                            parseSpacingMeters(member.boundaryTieSpacingM) ?: 0.0,
                            violations,
                            skipDiaSpacingOnSwap = hasSwapRule,
                        )
                    }
                }
            }
        }
    }

    private fun checkMemberSteelBounds(
        member: MemberInput,
        row: RawStage3Row?,
        memberResult: MemberResult,
        dimMap: Map<String, Double>,
        vBase: Double,
        mixConfig: MixConfig,
        violations: MutableList<BoundsViolation>,
        minSteelPctOut: MutableMap<String, Double>,
    ) {
        val mType = member.memberType.trim().lowercase()
        val sGrade = member.steelGrade?.trim()?.ifEmpty { null } ?: mixConfig.steelGrade.trim().ifEmpty { null } ?: "Fe415"
        val fy = parseFyMpa(sGrade)

        val bounds = INTENSITY_BOUNDS_KG_M3[mType]
        if (bounds != null && memberResult.netWetM3 > 0.0) {
            val (loKg, hiKg) = bounds
            val intensity = memberResult.steelIntensityKgM3
            if (intensity < loKg || intensity > hiKg) {
                violations.add(
                    BoundsViolation(
                        code = "STEEL_INTENSITY_OUT_OF_BOUNDS",
                        memberId = member.id,
                        message = "$mType steel intensity $intensity kg/m3 outside [$loKg, $hiKg] kg/m3.",
                        actual = intensity,
                        expected = "[$loKg, $hiKg]",
                    ),
                )
            }
        }

        when (mType) {
            "beam" -> {
                val bMm = (dimMap["width_m"] ?: 0.0) * 1000.0
                val dMm = (dimMap["depth_m"] ?: 0.0) * 1000.0
                val grossArea = bMm * dMm
                if (grossArea > 0.0) {
                    val minPct = (0.85 / fy) * 100.0
                    minSteelPctOut["Fe${fy.toInt()}"] = roundDecimals(minPct, 4)

                    val botDia = safeDouble(member.bottomBarDiaMm) ?: 0.0
                    val topDia = safeDouble(member.topBarDiaMm) ?: 0.0
                    val extDia = safeDouble(member.extraBarDiaMm) ?: 0.0
                    val asBot = max(0, member.bottomBarCount) * circleAreaMm2(botDia)
                    val asTop = max(0, member.topBarCount) * circleAreaMm2(topDia)
                    val asExt = max(0, member.extraBarCount) * circleAreaMm2(extDia)

                    val botPct = (asBot / grossArea) * 100.0
                    val totalPct = ((asBot + asTop + asExt) / grossArea) * 100.0

                    if (botPct < minPct - 1e-6) {
                        violations.add(
                            BoundsViolation(
                                code = "BEAM_MIN_STEEL_VIOLATION",
                                memberId = member.id,
                                message = "Beam tension steel ${"%.4f".format(botPct)}% below IS-456 0.85/fy minimum ${"%.4f".format(minPct)}%.",
                                actual = roundDecimals(botPct, 4),
                                expected = ">= ${"%.4f".format(minPct)}%",
                            ),
                        )
                    }
                    if (totalPct > 4.0 + 1e-6) {
                        violations.add(
                            BoundsViolation(
                                code = "BEAM_MAX_STEEL_VIOLATION",
                                memberId = member.id,
                                message = "Beam total steel ${"%.4f".format(totalPct)}% exceeds 4.0% b*D cap.",
                                actual = roundDecimals(totalPct, 4),
                                expected = "<= 4.0%",
                            ),
                        )
                    }
                }

                val lengthM = dimMap["length_m"] ?: 0.0
                val rawStSpec = if (row != null && row.stirrupOrTieSpec.isNotEmpty()) parseSpacingSpec(row.stirrupOrTieSpec) else null
                val stSp = if (rawStSpec != null && rawStSpec.s1M > 0.0) rawStSpec.s1M else (parseSpacingMeters(member.stirrupSpacingM) ?: 0.0)
                val qty = max(1, (safeDouble(member.qty) ?: 1.0).toInt())
                if (lengthM > 0.0 && stSp > 0.0 && stSp < 10.0) {
                    val expStCnt = (floor(lengthM / stSp + 1e-9).toInt() + 1) * qty
                    for (line in memberResult.bbsLines) {
                        if (line.mark.startsWith("stirrup_") && abs(line.count - expStCnt) > qty) {
                            violations.add(
                                BoundsViolation(
                                    code = "STIRRUP_COUNT_MISMATCH",
                                    memberId = member.id,
                                    message = "Beam stirrup count ${line.count} differs from expected $expStCnt.",
                                    actual = line.count,
                                    expected = expStCnt,
                                ),
                            )
                        }
                    }
                }
            }
            "column" -> {
                val bM = dimMap["width_m"] ?: 0.0
                val dM = dimMap["depth_m"] ?: 0.0
                val hM = dimMap["height_m"] ?: 0.0
                val grossArea = (bM * 1000.0) * (dM * 1000.0)
                if (grossArea > 0.0) {
                    val pDia = safeDouble(member.primaryBarDiaMm) ?: 0.0
                    val sDia = safeDouble(member.secondaryBarDiaMm) ?: 0.0
                    val asLong = max(0, member.primaryBarCount) * circleAreaMm2(pDia) +
                        max(0, member.secondaryBarCount) * circleAreaMm2(sDia)
                    val colPct = (asLong / grossArea) * 100.0
                    if (colPct < 0.8 - 1e-6) {
                        violations.add(
                            BoundsViolation(
                                code = "COLUMN_MIN_STEEL_VIOLATION",
                                memberId = member.id,
                                message = "Column steel ${"%.4f".format(colPct)}% below 0.8% minimum.",
                                actual = roundDecimals(colPct, 4),
                                expected = ">= 0.8%",
                            ),
                        )
                    }
                    if (colPct > 6.0 + 1e-6) {
                        violations.add(
                            BoundsViolation(
                                code = "COLUMN_MAX_STEEL_VIOLATION",
                                memberId = member.id,
                                message = "Column steel ${"%.4f".format(colPct)}% exceeds 6.0% maximum.",
                                actual = roundDecimals(colPct, 4),
                                expected = "<= 6.0%",
                            ),
                        )
                    }
                }

                val rawTieSpec = if (row != null && row.stirrupOrTieSpec.isNotEmpty()) parseSpacingSpec(row.stirrupOrTieSpec) else null
                val sConf = if (rawTieSpec != null && rawTieSpec.s1M > 0.0) rawTieSpec.s1M else (parseSpacingMeters(member.tieConfSpacingM) ?: 0.0)
                val sUnconf = if (rawTieSpec != null && rawTieSpec.s2M > 0.0) rawTieSpec.s2M else (parseSpacingMeters(member.tieUnconfSpacingM) ?: 0.0)
                val qty = max(1, (safeDouble(member.qty) ?: 1.0).toInt())
                if (hM > 0.0 && sConf > 0.0 && sConf < 10.0) {
                    val lo = maxOf(bM, dM, hM / 6.0, 0.45)
                    val expTies = if (hM <= 2.0 * lo) {
                        (floor(hM / sConf + 1e-9).toInt() + 1) * qty
                    } else {
                        val hUnconf = hM - 2.0 * lo
                        val confT = 2 * (floor(lo / sConf + 1e-9).toInt() + 1)
                        val unconfT = if (sUnconf > 0.0 && sUnconf < 10.0) {
                            max(0, ceil(hUnconf / sUnconf).toInt() - 1)
                        } else {
                            0
                        }
                        (confT + unconfT) * qty
                    }
                    for (line in memberResult.bbsLines) {
                        if (line.mark == "tie" && abs(line.count - expTies) > qty) {
                            violations.add(
                                BoundsViolation(
                                    code = "TIE_COUNT_MISMATCH",
                                    memberId = member.id,
                                    message = "Column tie count ${line.count} differs from expected $expTies.",
                                    actual = line.count,
                                    expected = expTies,
                                ),
                            )
                        }
                    }
                }
            }
            "footing" -> {
                val lM = dimMap["length_m"] ?: 0.0
                val bM = dimMap["breadth_m"] ?: 0.0
                val dEdgeM = dimMap["edge_depth_m"] ?: 0.0
                val qty = max(1, (safeDouble(member.qty) ?: 1.0).toInt())
                if (lM > 0.0 && bM > 0.0 && dEdgeM > 0.0) {
                    val meanDMm = if (vBase > 0.0) ((vBase / qty) / (lM * bM)) * 1000.0 else dEdgeM * 1000.0
                    val bxDia = safeDouble(member.barXDiaMm) ?: 0.0
                    val bxSp = parseSpacingMeters(member.barXSpacingM) ?: 0.0
                    if (bxDia > 0.0 && bxSp > 0.0) {
                        val cntX = floor(bM / bxSp + 1e-9).toInt() + 1
                        val pctX = (cntX * circleAreaMm2(bxDia) / (bM * 1000.0 * meanDMm)) * 100.0
                        if (pctX < 0.12 - 1e-6) {
                            violations.add(
                                BoundsViolation(
                                    code = "FOOTING_MIN_STEEL_X_VIOLATION",
                                    memberId = member.id,
                                    message = "Footing X-dir steel ${"%.4f".format(pctX)}% below 0.12% minimum.",
                                    actual = roundDecimals(pctX, 4),
                                    expected = ">= 0.12%",
                                ),
                            )
                        }
                    }
                    val byDia = safeDouble(member.barYDiaMm) ?: 0.0
                    val bySp = parseSpacingMeters(member.barYSpacingM) ?: 0.0
                    if (byDia > 0.0 && bySp > 0.0) {
                        val cntY = floor(lM / bySp + 1e-9).toInt() + 1
                        val pctY = (cntY * circleAreaMm2(byDia) / (lM * 1000.0 * meanDMm)) * 100.0
                        if (pctY < 0.12 - 1e-6) {
                            violations.add(
                                BoundsViolation(
                                    code = "FOOTING_MIN_STEEL_Y_VIOLATION",
                                    memberId = member.id,
                                    message = "Footing Y-dir steel ${"%.4f".format(pctY)}% below 0.12% minimum.",
                                    actual = roundDecimals(pctY, 4),
                                    expected = ">= 0.12%",
                                ),
                            )
                        }
                    }
                }
            }
            "shear_wall" -> {
                val tMm = (dimMap["thickness_m"] ?: 0.0) * 1000.0
                if (tMm > 0.0) {
                    val vDia = safeDouble(member.vertBarDiaMm) ?: 0.0
                    val vSpMm = (parseSpacingMeters(member.vertSpacingM) ?: 0.0) * 1000.0
                    if (vDia > 0.0 && vSpMm > 0.0) {
                        val vPct = (2.0 * circleAreaMm2(vDia) / (vSpMm * tMm)) * 100.0
                        if (vPct < 0.25 - 1e-6) {
                            violations.add(
                                BoundsViolation(
                                    code = "SHEAR_WALL_MIN_CURTAIN_VERT_VIOLATION",
                                    memberId = member.id,
                                    message = "Shear wall vertical curtain steel ${"%.4f".format(vPct)}% below 0.25% IS-13920 minimum.",
                                    actual = roundDecimals(vPct, 4),
                                    expected = ">= 0.25%",
                                ),
                            )
                        }
                    }
                    val hDia = safeDouble(member.horizBarDiaMm) ?: 0.0
                    val hSpMm = (parseSpacingMeters(member.horizSpacingM) ?: 0.0) * 1000.0
                    if (hDia > 0.0 && hSpMm > 0.0) {
                        val hPct = (2.0 * circleAreaMm2(hDia) / (hSpMm * tMm)) * 100.0
                        if (hPct < 0.25 - 1e-6) {
                            violations.add(
                                BoundsViolation(
                                    code = "SHEAR_WALL_MIN_CURTAIN_HORIZ_VIOLATION",
                                    memberId = member.id,
                                    message = "Shear wall horizontal curtain steel ${"%.4f".format(hPct)}% below 0.25% IS-13920 minimum.",
                                    actual = roundDecimals(hPct, 4),
                                    expected = ">= 0.25%",
                                ),
                            )
                        }
                    }
                }
            }
        }
    }

    private fun isUnitConversionRatio(actual: Double, expected: Double): Boolean {
        if (actual <= 0.0 || expected <= 0.0) return false
        val ratio = actual / expected
        return UNIT_CONVERSION_RATIOS.any { target -> abs(ratio - target) / target <= 0.02 }
    }

    private fun checkConservation(
        boqResult: BoqResult,
        mixConfig: MixConfig,
        violations: MutableList<BoundsViolation>,
    ): Boolean {
        var ok = true
        val mat = boqResult.materials

        val memberVolSum = boqResult.members.sumOf { it.netWetM3 }
        val volTol = max(0.001, 0.005 * max(mat.netWetM3, 0.0))
        if (abs(memberVolSum - mat.netWetM3) > volTol) {
            ok = false
            violations.add(
                BoundsViolation(
                    code = "CONSERVATION_NET_VOLUME_MISMATCH",
                    message = "Sum of member net volumes (${"%.4f".format(memberVolSum)}) != project net_wet_m3 (${"%.4f".format(mat.netWetM3)}).",
                    actual = memberVolSum,
                    expected = mat.netWetM3,
                ),
            )
        }

        val wastage = max(0.0, safeDouble(mixConfig.wastagePercent) ?: 0.0)
        val expGross = mat.netWetM3 * (1.0 + wastage / 100.0)
        val grossTol = max(0.001, 0.005 * max(expGross, 0.0))
        if (mat.grossWetM3 < mat.netWetM3 - 1e-4 || abs(mat.grossWetM3 - expGross) > grossTol) {
            ok = false
            violations.add(
                BoundsViolation(
                    code = "CONSERVATION_GROSS_WET_MISMATCH",
                    message = "gross_wet_m3 (${"%.4f".format(mat.grossWetM3)}) inconsistent with net_wet_m3 * (1 + wastage).",
                    actual = mat.grossWetM3,
                    expected = roundDecimals(expGross, 4),
                ),
            )
        }

        val expDry = mat.grossWetM3 * LOCAL_DRY_VOL_FACTOR
        val dryTol = max(0.002, 0.005 * max(expDry, 0.0))
        if (abs(mat.dryVolM3 - expDry) > dryTol) {
            ok = false
            violations.add(
                BoundsViolation(
                    code = "CONSERVATION_DRY_VOL_MISMATCH",
                    message = "dry_vol_m3 (${"%.4f".format(mat.dryVolM3)}) != gross_wet_m3 * 1.54 (${"%.4f".format(expDry)}).",
                    actual = mat.dryVolM3,
                    expected = roundDecimals(expDry, 4),
                ),
            )
        }

        val aggSum = mat.agg20mmM3 + mat.agg10mmM3
        val aggTol = max(0.001, 0.005 * max(mat.aggTotalM3, 0.0))
        if (abs(aggSum - mat.aggTotalM3) > aggTol) {
            ok = false
            violations.add(
                BoundsViolation(
                    code = "CONSERVATION_AGGREGATE_SPLIT_MISMATCH",
                    message = "agg_20mm + agg_10mm (${"%.4f".format(aggSum)}) != agg_total_m3 (${"%.4f".format(mat.aggTotalM3)}).",
                    actual = aggSum,
                    expected = mat.aggTotalM3,
                ),
            )
        }

        val bbsSteelSum = boqResult.members.sumOf { m -> m.bbsLines.sumOf { it.weightKg } }
        val steelTol = max(0.1, 0.002 * max(boqResult.totalNetSteelKg, 0.0))
        if (abs(bbsSteelSum - boqResult.totalNetSteelKg) > steelTol) {
            ok = false
            violations.add(
                BoundsViolation(
                    code = "CONSERVATION_BBS_STEEL_MISMATCH",
                    message = "BBS line steel sum (${"%.2f".format(bbsSteelSum)} kg) differs from total_net_steel_kg (${"%.2f".format(boqResult.totalNetSteelKg)} kg).",
                    actual = roundDecimals(bbsSteelSum, 2),
                    expected = boqResult.totalNetSteelKg,
                ),
            )
        }

        val summarySteelSum = boqResult.barSummary.sumOf { it.weightKg }
        if (abs(summarySteelSum - boqResult.totalNetSteelKg) > steelTol) {
            ok = false
            violations.add(
                BoundsViolation(
                    code = "CONSERVATION_BAR_SUMMARY_STEEL_MISMATCH",
                    message = "Bar summary steel sum (${"%.2f".format(summarySteelSum)} kg) differs from total_net_steel_kg (${"%.2f".format(boqResult.totalNetSteelKg)} kg).",
                    actual = roundDecimals(summarySteelSum, 2),
                    expected = boqResult.totalNetSteelKg,
                ),
            )
        }

        return ok
    }

    private fun getMemberField(member: MemberInput, fieldName: String): Any? = when (fieldName) {
        "width_m" -> member.widthM
        "depth_m" -> member.depthM
        "height_m" -> member.heightM
        "length_m" -> member.lengthM
        "slab_thickness_m" -> member.slabThicknessM
        "lx_m" -> member.lxM
        "ly_m" -> member.lyM
        "thickness_m" -> member.thicknessM
        "breadth_m" -> member.breadthM
        "edge_depth_m" -> member.edgeDepthM
        "total_depth_m" -> member.totalDepthM
        "waist_thickness_m" -> member.waistThicknessM
        "run_m" -> member.runM
        "rise_m" -> member.riseM
        else -> null
    }

    private fun withMemberField(member: MemberInput, fieldName: String, value: Any): MemberInput = when (fieldName) {
        "width_m" -> member.copy(widthM = value)
        "depth_m" -> member.copy(depthM = value)
        "height_m" -> member.copy(heightM = value)
        "length_m" -> member.copy(lengthM = value)
        "slab_thickness_m" -> member.copy(slabThicknessM = value)
        "lx_m" -> member.copy(lxM = value)
        "ly_m" -> member.copy(lyM = value)
        "thickness_m" -> member.copy(thicknessM = value)
        "breadth_m" -> member.copy(breadthM = value)
        "edge_depth_m" -> member.copy(edgeDepthM = value)
        "total_depth_m" -> member.copy(totalDepthM = value)
        "waist_thickness_m" -> member.copy(waistThicknessM = value)
        "run_m" -> member.copy(runM = value)
        "rise_m" -> member.copy(riseM = value)
        else -> member
    }

    /** Independently verify BOQ outputs against Stage 3 raw strings and IS bounds. */
    fun verifyBaselineBounds(
        rawRows: List<RawStage3Row>,
        members: List<MemberInput>,
        mixConfig: MixConfig,
        boqResult: BoqResult,
        signoff: SignOffState? = null,
    ): BaselineVerificationReport {
        val violations = mutableListOf<BoundsViolation>()
        val baselineVolumes = linkedMapOf<String, Double>()
        val minSteelPctOut = linkedMapOf<String, Double>()

        val rowsByMark = linkedMapOf<String, RawStage3Row>()
        for (row in rawRows) {
            if (row.mark in rowsByMark) {
                violations.add(
                    BoundsViolation(
                        code = "DUPLICATE_RAW_ROW_MARK",
                        memberId = row.mark,
                        message = "Duplicate Stage 3 raw row mark '${row.mark}'.",
                    ),
                )
            } else {
                rowsByMark[row.mark] = row
            }
        }

        val memberIds = members.map { it.id }.toSet()
        for (row in rawRows) {
            if (row.mark !in memberIds) {
                violations.add(
                    BoundsViolation(
                        code = "UNMATCHED_RAW_ROW",
                        memberId = row.mark,
                        message = "Stage 3 raw row '${row.mark}' (${row.rowId}) has no matching member in BoQ input.",
                    ),
                )
            }
        }

        val resultsById = boqResult.members.associateBy { it.id }

        val mixGrade = mixConfig.concreteGrade.trim().uppercase()
        if (mixGrade == "M15" || "PCC_ONLY_M15_IN_RCC" in boqResult.warnings) {
            violations.add(
                BoundsViolation(
                    code = "PCC_ONLY_M15_IN_RCC",
                    memberId = null,
                    message = "Concrete grade M15 is permitted for PCC only, not RCC structural members.",
                    actual = mixGrade.ifEmpty { "M15" },
                    expected = ">= M20",
                ),
            )
        }

        val seenMemberIds = hashSetOf<String>()
        for (member in members) {
            if (!seenMemberIds.add(member.id)) {
                violations.add(
                    BoundsViolation(
                        code = "DUPLICATE_MEMBER_ID",
                        memberId = member.id,
                        message = "Duplicate member id '${member.id}' in members.",
                    ),
                )
            }

            val row = rowsByMark[member.id]
            val mRes = resultsById[member.id]
            if (mRes == null) {
                violations.add(
                    BoundsViolation(
                        code = "MISSING_MEMBER_RESULT",
                        memberId = member.id,
                        message = "Member ${member.id} missing from BoqResult.",
                    ),
                )
                continue
            }

            val mGrade = (member.concreteGrade?.trim()?.ifEmpty { null } ?: mixGrade).uppercase()
            val rGrade = row?.concreteGrade?.trim()?.uppercase() ?: ""
            if (mGrade == "M15" || rGrade == "M15" || "PCC_ONLY_M15_IN_RCC" in mRes.warnings) {
                if (violations.none { it.code == "PCC_ONLY_M15_IN_RCC" && it.memberId == member.id }) {
                    violations.add(
                        BoundsViolation(
                            code = "PCC_ONLY_M15_IN_RCC",
                            memberId = member.id,
                            message = "Member ${member.id} uses M15 concrete, which is PCC-only under IS 456.",
                            actual = "M15",
                            expected = ">= M20",
                        ),
                    )
                }
            }

            val (dimMap, vBase) = extractExpectedRawDims(member, row)
            baselineVolumes[member.id] = roundDecimals(vBase, 4)

            if (row != null) {
                val rawQty = parsePlanCount(row.planCount)
                val memQty = (safeDouble(member.qty) ?: 0.0).toInt()
                if (rawQty > 0 && memQty != rawQty) {
                    val patchRule = if (memQty > rawQty && memQty % rawQty == 0) "qty_double_count" else null
                    violations.add(
                        BoundsViolation(
                            code = "QTY_MISMATCH",
                            memberId = member.id,
                            message = "Member qty ($memQty) != Stage 3 plan_count ($rawQty).",
                            actual = memQty,
                            expected = rawQty,
                            patchableRule = patchRule,
                        ),
                    )
                }
            }

            val volTol = max(0.001, 0.005 * vBase)
            if (abs(mRes.netWetM3 - vBase) > volTol) {
                var patchRule: String? = null
                if (row != null) {
                    for ((fieldName, expectedM) in dimMap) {
                        val actualM = independentParseDimM(getMemberField(member, fieldName))
                        if (expectedM > 0.0 && isUnitConversionRatio(actualM, expectedM)) {
                            patchRule = "ft_in_unit_mismatch"
                            break
                        }
                    }
                }
                violations.add(
                    BoundsViolation(
                        code = "VOLUME_MISMATCH",
                        memberId = member.id,
                        message = "Computed volume ${"%.4f".format(mRes.netWetM3)} m3 differs from baseline ${"%.4f".format(vBase)} m3 beyond +/-${"%.4f".format(volTol)}.",
                        actual = mRes.netWetM3,
                        expected = roundDecimals(vBase, 4),
                        patchableRule = patchRule,
                    ),
                )
            }

            checkStirrupOrTieSpacingSanity(member, row, violations)
            checkRawRebarSpecs(member, row, violations)
            checkMemberSteelBounds(member, row, mRes, dimMap, vBase, mixConfig, violations, minSteelPctOut)
            checkBbsLinesSanity(member.id, mRes, violations)
        }

        val conservationOk = checkConservation(boqResult, mixConfig, violations)

        val hasErrors = violations.any { it.severity == "error" }
        val passed = !hasErrors
        val signoffOk = signoff?.isValid ?: true
        val stage5Unlocked = passed && signoffOk

        return BaselineVerificationReport(
            passed = passed,
            stage5Unlocked = stage5Unlocked,
            baselineVolumesM3 = baselineVolumes,
            violations = violations,
            minSteelPct = minSteelPctOut,
            checkedMembers = members.size,
            conservationPassed = conservationOk,
        )
    }

    private fun applyWhitelistedPatches(
        rawRows: List<RawStage3Row>,
        members: List<MemberInput>,
        report: BaselineVerificationReport,
    ): Pair<List<MemberInput>, List<AutoPatch>> {
        val rowsByMark = rawRows.associateBy { it.mark }
        val patchRulesByMember = mutableMapOf<String, MutableSet<String>>()
        for (v in report.violations) {
            if (v.memberId != null && v.patchableRule in ALLOWED_PATCH_RULES) {
                patchRulesByMember.getOrPut(v.memberId) { linkedSetOf() }.add(v.patchableRule!!)
            }
        }

        val patchedMembers = mutableListOf<MemberInput>()
        val applied = mutableListOf<AutoPatch>()

        for (member in members) {
            val rules = patchRulesByMember[member.id]
            if (rules.isNullOrEmpty()) {
                patchedMembers.add(member)
                continue
            }

            var updated = member.copy()
            val row = rowsByMark[member.id]
            val mType = updated.memberType.trim().lowercase()

            if ("qty_double_count" in rules && row != null) {
                val rawQty = parsePlanCount(row.planCount)
                val oldQty = (safeDouble(updated.qty) ?: 0.0).toInt()
                if (rawQty > 0 && oldQty > rawQty && oldQty % rawQty == 0) {
                    updated = updated.copy(qty = rawQty)
                    applied.add(
                        AutoPatch(
                            rule = "qty_double_count",
                            memberId = updated.id,
                            fieldName = "qty",
                            oldValue = oldQty,
                            newValue = rawQty,
                            reason = "Reset double-counted qty $oldQty to Stage 3 plan_count $rawQty.",
                        ),
                    )
                }
            }

            if ("ft_in_unit_mismatch" in rules && row != null) {
                val (dimMap, _) = extractExpectedRawDims(updated, row)
                for ((fieldName, rawM) in dimMap) {
                    val oldVal = getMemberField(updated, fieldName)
                    val oldM = independentParseDimM(oldVal)
                    if (rawM > 0.0 && isUnitConversionRatio(oldM, rawM)) {
                        val newVal = roundDecimals(rawM, 6)
                        updated = withMemberField(updated, fieldName, newVal)
                        applied.add(
                            AutoPatch(
                                rule = "ft_in_unit_mismatch",
                                memberId = updated.id,
                                fieldName = fieldName,
                                oldValue = oldVal,
                                newValue = newVal,
                                reason = "Converted $fieldName from unconverted unit $oldVal to $newVal m.",
                            ),
                        )
                    }
                }
            }

            if ("mm_in_stirrup_swap" in rules) {
                when (mType) {
                    "beam" -> {
                        val dia = safeDouble(updated.stirrupDiaMm) ?: 0.0
                        val sp = parseSpacingMeters(updated.stirrupSpacingM) ?: 0.0
                        if (isDiaSpacingSwapped(dia, sp)) {
                            val newDia = roundDecimals(if (sp <= 0.032) sp * 1000.0 else sp, 0).toInt()
                            val newSp = roundDecimals(dia / 1000.0, 4)
                            updated = updated.copy(stirrupDiaMm = newDia, stirrupSpacingM = newSp)
                            applied.add(
                                AutoPatch(
                                    rule = "mm_in_stirrup_swap",
                                    memberId = updated.id,
                                    fieldName = "stirrup_dia_mm/stirrup_spacing_m",
                                    oldValue = dia to sp,
                                    newValue = newDia to newSp,
                                    reason = "Swapped and normalized beam stirrup diameter and spacing.",
                                ),
                            )
                        } else if (sp >= 10.0) {
                            val newSp = roundDecimals(sp / 1000.0, 4)
                            updated = updated.copy(stirrupSpacingM = newSp)
                            applied.add(
                                AutoPatch(
                                    rule = "mm_in_stirrup_swap",
                                    memberId = updated.id,
                                    fieldName = "stirrup_spacing_m",
                                    oldValue = sp,
                                    newValue = newSp,
                                    reason = "Converted beam stirrup spacing from $sp mm to $newSp m.",
                                ),
                            )
                        }
                    }
                    "column" -> {
                        val dia = safeDouble(updated.tieDiaMm) ?: 0.0
                        val sConf = parseSpacingMeters(updated.tieConfSpacingM) ?: 0.0
                        val sUnconf = parseSpacingMeters(updated.tieUnconfSpacingM) ?: 0.0
                        if (isDiaSpacingSwapped(dia, sConf)) {
                            val newDia = roundDecimals(if (sConf <= 0.032) sConf * 1000.0 else sConf, 0).toInt()
                            val newSp = roundDecimals(dia / 1000.0, 4)
                            updated = updated.copy(tieDiaMm = newDia, tieConfSpacingM = newSp)
                            applied.add(
                                AutoPatch(
                                    rule = "mm_in_stirrup_swap",
                                    memberId = updated.id,
                                    fieldName = "tie_dia_mm/tie_conf_spacing_m",
                                    oldValue = dia to sConf,
                                    newValue = newDia to newSp,
                                    reason = "Swapped and normalized column tie diameter and spacing.",
                                ),
                            )
                        } else {
                            if (sConf >= 10.0) {
                                val newConf = roundDecimals(sConf / 1000.0, 4)
                                updated = updated.copy(tieConfSpacingM = newConf)
                                applied.add(
                                    AutoPatch(
                                        rule = "mm_in_stirrup_swap",
                                        memberId = updated.id,
                                        fieldName = "tie_conf_spacing_m",
                                        oldValue = sConf,
                                        newValue = newConf,
                                        reason = "Converted column confined tie spacing from $sConf mm to $newConf m.",
                                    ),
                                )
                            }
                            if (sUnconf >= 10.0) {
                                val newUnconf = roundDecimals(sUnconf / 1000.0, 4)
                                updated = updated.copy(tieUnconfSpacingM = newUnconf)
                                applied.add(
                                    AutoPatch(
                                        rule = "mm_in_stirrup_swap",
                                        memberId = updated.id,
                                        fieldName = "tie_unconf_spacing_m",
                                        oldValue = sUnconf,
                                        newValue = newUnconf,
                                        reason = "Converted column unconfined tie spacing from $sUnconf mm to $newUnconf m.",
                                    ),
                                )
                            }
                        }
                    }
                    "shear_wall" -> {
                        val btDia = safeDouble(updated.boundaryTieDiaMm) ?: 0.0
                        val btSp = parseSpacingMeters(updated.boundaryTieSpacingM) ?: 0.0
                        if (isDiaSpacingSwapped(btDia, btSp)) {
                            val newDia = roundDecimals(if (btSp <= 0.032) btSp * 1000.0 else btSp, 0).toInt()
                            val newSp = roundDecimals(btDia / 1000.0, 4)
                            updated = updated.copy(boundaryTieDiaMm = newDia, boundaryTieSpacingM = newSp)
                            applied.add(
                                AutoPatch(
                                    rule = "mm_in_stirrup_swap",
                                    memberId = updated.id,
                                    fieldName = "boundary_tie_dia_mm/boundary_tie_spacing_m",
                                    oldValue = btDia to btSp,
                                    newValue = newDia to newSp,
                                    reason = "Swapped and normalized boundary tie diameter and spacing.",
                                ),
                            )
                        } else if (btSp >= 10.0) {
                            val newBt = roundDecimals(btSp / 1000.0, 4)
                            updated = updated.copy(boundaryTieSpacingM = newBt)
                            applied.add(
                                AutoPatch(
                                    rule = "mm_in_stirrup_swap",
                                    memberId = updated.id,
                                    fieldName = "boundary_tie_spacing_m",
                                    oldValue = btSp,
                                    newValue = newBt,
                                    reason = "Converted boundary tie spacing from $btSp mm to $newBt m.",
                                ),
                            )
                        }
                    }
                }
            }

            patchedMembers.add(updated)
        }

        return patchedMembers to applied
    }

    /** Run deterministic 4B -> 4C verification with max-2 whitelisted recalc passes and sign-off invalidation. */
    fun runVerifiedCalculationLoop(
        rawRows: List<RawStage3Row>,
        members: List<MemberInput>,
        mixConfig: MixConfig,
        signoff: SignOffState,
        maxRecalcPasses: Int = 2,
    ): VerifiedCalculationResult {
        var currentMembers = members.map { it.copy() }
        val allPatches = mutableListOf<AutoPatch>()
        var passesRun = 0

        var boqResult = BoqEngine.calculateProjectBoq(currentMembers, mixConfig)
        var report = verifyBaselineBounds(rawRows, currentMembers, mixConfig, boqResult, signoff)

        if (!report.passed) {
            for (passNum in 1..max(0, maxRecalcPasses)) {
                val (nextMembers, stepPatches) = applyWhitelistedPatches(rawRows, currentMembers, report)
                if (stepPatches.isEmpty()) break

                passesRun = passNum
                currentMembers = nextMembers
                allPatches.addAll(stepPatches)

                signoff.isValid = false
                val patchNames = allPatches.map { it.rule }.distinct().joinToString(", ")
                signoff.invalidatedReason = "AUTO_PATCH_APPLIED: $patchNames"

                boqResult = BoqEngine.calculateProjectBoq(currentMembers, mixConfig)
                report = verifyBaselineBounds(rawRows, currentMembers, mixConfig, boqResult, signoff)
                    .copy(
                        patchesApplied = allPatches.toList(),
                        recalcPasses = passesRun,
                        stage5Unlocked = false,
                    )

                if (report.passed) break
            }
        }

        if (allPatches.isNotEmpty()) {
            signoff.isValid = false
            val patchNames = allPatches.map { it.rule }.distinct().joinToString(", ")
            signoff.invalidatedReason = "AUTO_PATCH_APPLIED: $patchNames"
            report = report.copy(
                patchesApplied = allPatches.toList(),
                recalcPasses = passesRun,
                stage5Unlocked = false,
            )
        }

        if (!report.passed) {
            signoff.isValid = false
            val violationCodes = report.violations.map { it.code }.distinct().joinToString(", ")
            signoff.invalidatedReason = if (!signoff.invalidatedReason.isNullOrEmpty()) {
                "${signoff.invalidatedReason}; VERIFICATION_FAILED ($passesRun passes): $violationCodes"
            } else {
                "VERIFICATION_FAILED ($passesRun passes): $violationCodes"
            }
            report = report.copy(stage5Unlocked = false)
        }

        return VerifiedCalculationResult(boqResult, report, signoff)
    }
}
