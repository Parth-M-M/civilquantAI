package com.civilquant.offline.domain

import java.math.BigDecimal
import java.math.RoundingMode
import kotlin.math.abs

/**
 * Deterministic IS-456/2502/13920/1200 engineering constants, unit parsers,
 * diameter snapping, and BigDecimal HALF_UP rounding helpers matching Python 1:1.
 */
object UnitConversions {

    const val STANDARD_BAR_LENGTH_M: Double = 12.0
    const val CEMENT_BAG_WEIGHT_KG: Double = 50.0
    const val CEMENT_BAG_VOL_M3: Double = 0.035
    const val DRY_VOLUME_FACTOR: Double = 1.54
    const val M3_TO_CUFT: Double = 35.3147
    const val CUFT_PER_BRASS: Double = 100.0
    const val SAND_DENSITY_KG_M3: Double = 1600.0
    const val STONE_DENSITY_KG_M3: Double = 1500.0
    const val BINDING_WIRE_KG_PER_MT: Double = 11.0
    const val UNIT_WEIGHT_FACTOR: Double = 162.2

    val STANDARD_DIAMETERS_MM: List<Int> = listOf(6, 8, 10, 12, 16, 20, 25, 32)

    val BUNDLE_COUNTS_BY_DIA: Map<Int, Int> = mapOf(
        6 to 16,
        8 to 10,
        10 to 7,
        12 to 5,
        16 to 3,
        20 to 2,
        25 to 1,
        32 to 1,
    )

    val LD_FACTORS: Map<Pair<String, String>, Int> = mapOf(
        ("M20" to "Fe415") to 47,
        ("M25" to "Fe415") to 40,
        ("M20" to "Fe500") to 57,
        ("M25" to "Fe500") to 49,
        ("M25" to "Fe550") to 54,
        ("M30" to "Fe500") to 45,
    )

    const val DEFAULT_LD_FACTOR: Int = 47

    private const val FT_TO_M: Double = 0.3048
    private const val IN_TO_M: Double = 0.0254

    private val IMPERIAL_FT_IN_RE = Regex(
        """^\s*([+-]?\d+(?:\.\d+)?)\s*(?:'|ft|feet|foot)(?:[\s-]*(\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)?)?\s*$""",
        RegexOption.IGNORE_CASE,
    )
    private val IMPERIAL_IN_ONLY_RE = Regex(
        """^\s*([+-]?\d+(?:\.\d+)?)\s*(?:"|in|inch|inches)\s*$""",
        RegexOption.IGNORE_CASE,
    )
    private val METRIC_RE = Regex(
        """^\s*([+-]?\d+(?:\.\d+)?)\s*(mm|cm|m)\s*$""",
        RegexOption.IGNORE_CASE,
    )

    /** Round a finite Double using BigDecimal ROUND_HALF_UP; non-finite clamps to 0.0. */
    fun roundHalfUp(value: Double, decimals: Int): Double {
        if (!value.isFinite()) return 0.0
        val rounded = BigDecimal.valueOf(value)
            .setScale(decimals, RoundingMode.HALF_UP)
            .toDouble()
        return if (rounded == 0.0) 0.0 else rounded
    }

    internal fun toFiniteDouble(raw: Any?): Double? {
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

    /** Snap a bar diameter to the nearest standard Indian diameter (half-way up). */
    fun snapDiameterMm(diaMm: Double): Int = snapDiameterMm(diaMm as Any?)

    fun snapDiameterMm(diaMm: Any?): Int {
        val v = toFiniteDouble(diaMm)
        if (v == null || v <= 0.0) return 0
        return STANDARD_DIAMETERS_MM.minWith(compareBy<Int> { abs(it - v) }.thenBy { -it })
    }

    /** Parse metric or imperial (ASCII/Unicode) length strings into non-negative meters. */
    fun parseLengthToMeters(raw: String): Double = parseLengthToMeters(raw as Any?)

    fun parseLengthToMeters(raw: Any?): Double {
        if (raw == null || raw is Boolean) return 0.0
        if (raw is Number) {
            val v = raw.toDouble()
            return if (v.isFinite() && v > 0.0) v else 0.0
        }
        if (raw !is String) return 0.0

        val text = raw.trim()
        if (text.isEmpty()) return 0.0

        val normalized = text
            .replace("\u2032", "'")
            .replace("\u2019", "'")
            .replace("\u2018", "'")
            .replace("\u2033", "\"")
            .replace("\u201d", "\"")
            .replace("\u201c", "\"")
            .replace("\u2013", "-")
            .replace("\u2014", "-")
            .replace("\u2212", "-")

        IMPERIAL_FT_IN_RE.matchEntire(normalized)?.let { m ->
            val feet = m.groupValues[1].toDouble()
            val inches = m.groupValues[2].takeIf { it.isNotEmpty() }?.toDouble() ?: 0.0
            val meters = feet * FT_TO_M + inches * IN_TO_M
            return if (meters.isFinite() && meters > 0.0) meters else 0.0
        }

        IMPERIAL_IN_ONLY_RE.matchEntire(normalized)?.let { m ->
            val meters = m.groupValues[1].toDouble() * IN_TO_M
            return if (meters.isFinite() && meters > 0.0) meters else 0.0
        }

        METRIC_RE.matchEntire(normalized)?.let { m ->
            val num = m.groupValues[1].toDouble()
            val unit = m.groupValues[2].lowercase()
            val factor = when (unit) {
                "mm" -> 0.001
                "cm" -> 0.01
                else -> 1.0
            }
            val meters = num * factor
            return if (meters.isFinite() && meters > 0.0) meters else 0.0
        }

        val v = toFiniteDouble(normalized)
        return if (v != null && v > 0.0) v else 0.0
    }

    /** Parse spacing in meters (plain numbers stay raw; unit-suffixed strings convert to meters). */
    internal fun parseSpacingMeters(rawSpacing: Any?): Double? {
        val plain = toFiniteDouble(rawSpacing)
        if (plain != null) return plain
        if (rawSpacing !is String) return null
        val text = rawSpacing.trim()
        if (text.isEmpty()) return null
        val normalized = text
            .replace("\u2032", "'")
            .replace("\u2019", "'")
            .replace("\u2018", "'")
            .replace("\u2033", "\"")
            .replace("\u201d", "\"")
            .replace("\u201c", "\"")
            .replace("\u2013", "-")
            .replace("\u2014", "-")
            .replace("\u2212", "-")

        IMPERIAL_FT_IN_RE.matchEntire(normalized)?.let { m ->
            val feet = m.groupValues[1].toDouble()
            val inches = m.groupValues[2].takeIf { it.isNotEmpty() }?.toDouble() ?: 0.0
            val meters = feet * FT_TO_M + inches * IN_TO_M
            return if (meters.isFinite()) meters else null
        }
        IMPERIAL_IN_ONLY_RE.matchEntire(normalized)?.let { m ->
            val meters = m.groupValues[1].toDouble() * IN_TO_M
            return if (meters.isFinite()) meters else null
        }
        METRIC_RE.matchEntire(normalized)?.let { m ->
            val num = m.groupValues[1].toDouble()
            val unit = m.groupValues[2].lowercase()
            val factor = when (unit) {
                "mm" -> 0.001
                "cm" -> 0.01
                else -> 1.0
            }
            val meters = num * factor
            return if (meters.isFinite()) meters else null
        }
        return null
    }

    /** Return IS 456 development length multiplier (in bar diameters). */
    fun getLdFactor(concreteGrade: String?, steelGrade: String?): Int {
        if (concreteGrade.isNullOrBlank() || steelGrade.isNullOrBlank()) return DEFAULT_LD_FACTOR
        val cNorm = concreteGrade.trim().uppercase()
        val sRaw = steelGrade.trim().uppercase().replace(" ", "")
        val sNorm = if (sRaw.startsWith("FE")) "Fe" + sRaw.substring(2) else sRaw
        return LD_FACTORS[cNorm to sNorm] ?: DEFAULT_LD_FACTOR
    }
}
