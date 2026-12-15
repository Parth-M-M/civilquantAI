package com.civilquant.offline.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.civilquant.offline.domain.MemberInput
import com.civilquant.offline.domain.UnitConversions
import java.math.BigDecimal
import java.math.RoundingMode
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

enum class DimUnit(val label: String) {
    MM("mm"),
    CM("cm"),
    M("m"),
    FT_IN("ft-in"),
}

/**
 * Pure-JVM unit-preserving dimension parser & formatter backed by [UnitConversions].
 * Supports explicit imperial (`10'-6"`, `9"`, Unicode primes), explicit metric (`230mm`, `15cm`, `4.5m`),
 * and bare numbers scaled by [DimUnit]. Rejects blank, non-finite, zero (unless `allowZero = true`),
 * and negative values.
 */
object DimensionInputParser {

    private const val FT_TO_M: Double = 0.3048
    private const val IN_TO_M: Double = 0.0254

    private val EXPLICIT_UNIT_RE = Regex(
        """^\s*[+-]?\d+(?:\.\d+)?\s*(?:'|ft|feet|foot|"|in|inch|inches|mm|cm|m)\b.*$""",
        RegexOption.IGNORE_CASE,
    )
    private val ZERO_EXPLICIT_RE = Regex(
        """^\s*0+(?:\.0+)?\s*(?:'|ft|feet|foot|"|in|inch|inches|mm|cm|m)?(?:\s*-\s*0+(?:\.0+)?\s*(?:"|in|inch|inches)?)?\s*$""",
        RegexOption.IGNORE_CASE,
    )

    fun parseToMeters(
        raw: String,
        fallbackUnit: DimUnit = DimUnit.M,
        allowZero: Boolean = false,
    ): Double? {
        val text = raw.trim()
        if (text.isEmpty()) return null

        val normalized = normalizeInput(text)
        if (normalized.startsWith("-")) return null

        val plain = normalized.toDoubleOrNull()
        if (plain != null) {
            if (!plain.isFinite() || plain < 0.0) return null
            if (plain == 0.0) return if (allowZero) 0.0 else null
            val scale = when (fallbackUnit) {
                DimUnit.MM -> 0.001
                DimUnit.CM -> 0.01
                DimUnit.M -> 1.0
                DimUnit.FT_IN -> FT_TO_M
            }
            val meters = plain * scale
            return if (meters.isFinite() && meters > 0.0) meters else null
        }

        if (allowZero && ZERO_EXPLICIT_RE.matches(normalized)) {
            return 0.0
        }

        if (!EXPLICIT_UNIT_RE.matches(normalized) && !normalized.contains('\'') && !normalized.contains('"')) {
            return null
        }

        val meters = UnitConversions.parseLengthToMeters(normalized)
        return if (meters.isFinite() && meters > 0.0) meters else null
    }

    /** Format a meter value into an editable bare-unit string for [DimensionInputField] initialization. */
    fun formatMetersForUnit(
        meters: Double,
        unit: DimUnit,
        allowZero: Boolean = false,
    ): String {
        if (!meters.isFinite() || meters < 0.0) return ""
        if (meters == 0.0) return if (allowZero) "0" else ""
        return when (unit) {
            DimUnit.MM -> formatCleanDecimal(meters * 1000.0, scale = 2)
            DimUnit.CM -> formatCleanDecimal(meters * 100.0, scale = 2)
            DimUnit.M -> formatCleanDecimal(meters, scale = 4)
            DimUnit.FT_IN -> {
                val exactInches = meters / IN_TO_M
                val totalInches = exactInches.roundToInt()
                if (totalInches > 0 && abs(exactInches - totalInches) < 1e-2) {
                    val feet = totalInches / 12
                    val inches = totalInches % 12
                    "${feet}'-${inches}\""
                } else {
                    formatCleanDecimal(meters / FT_TO_M, scale = 4)
                }
            }
        }
    }

    private fun formatCleanDecimal(value: Double, scale: Int): String {
        if (!value.isFinite()) return ""
        val bd = BigDecimal.valueOf(value).setScale(scale, RoundingMode.HALF_UP)
        return if (bd.compareTo(BigDecimal.ZERO) == 0) {
            "0"
        } else {
            bd.stripTrailingZeros().toPlainString()
        }
    }

    fun formatWithUnit(rawOrMeters: Any?, unit: DimUnit): String {
        val meters = when (rawOrMeters) {
            is Number -> rawOrMeters.toDouble().takeIf { it.isFinite() && it > 0.0 } ?: 0.0
            is String -> parseToMeters(rawOrMeters, DimUnit.M) ?: 0.0
            else -> 0.0
        }
        if (meters <= 0.0) return ""
        return when (unit) {
            DimUnit.MM -> "${(meters * 1000.0).roundToInt()} mm"
            DimUnit.CM -> {
                val cm = meters * 100.0
                val rounded = cm.roundToInt()
                if (abs(cm - rounded) < 1e-4) "$rounded cm" else String.format(Locale.US, "%.1f cm", cm)
            }
            DimUnit.M -> String.format(Locale.US, "%.3f m", meters)
            DimUnit.FT_IN -> {
                val totalInches = (meters / IN_TO_M).roundToInt()
                val feet = totalInches / 12
                val inches = totalInches % 12
                "${feet}'-${inches}\""
            }
        }
    }

    private fun normalizeInput(text: String): String = text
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
}

data class RebarPreset(
    val elementType: String,
    val label: String,
    val summary: String,
    val applyTo: (MemberInput) -> MemberInput,
)

object RebarPresets {
    val ALL: List<RebarPreset> = listOf(
        RebarPreset(
            elementType = "COLUMN",
            label = "Column: 4-16mm + 8mm @ 100/200mm",
            summary = "Primary 4-16mm, Ties 8mm @ 100mm confined / 200mm unconfined",
            applyTo = { m ->
                m.copy(
                    primaryBarCount = 4,
                    primaryBarDiaMm = 16,
                    secondaryBarCount = 0,
                    secondaryBarDiaMm = 0,
                    tieDiaMm = 8,
                    tieConfSpacingM = 0.10,
                    tieUnconfSpacingM = 0.20,
                )
            },
        ),
        RebarPreset(
            elementType = "BEAM",
            label = "Beam: 2-16mm top, 3-16mm bot / 2L 8mm @ 150mm",
            summary = "Top 2-16mm, Bot 3-16mm, 2L 8mm stirrups @ 150mm",
            applyTo = { m ->
                m.copy(
                    topBarCount = 2,
                    topBarDiaMm = 16,
                    bottomBarCount = 3,
                    bottomBarDiaMm = 16,
                    stirrupLegs = 2,
                    stirrupDiaMm = 8,
                    stirrupSpacingM = 0.15,
                )
            },
        ),
        RebarPreset(
            elementType = "SLAB",
            label = "Slab: 10mm @ 150mm / 8mm @ 200mm",
            summary = "Main 10mm @ 150mm c/c, Distribution 8mm @ 200mm c/c",
            applyTo = { m ->
                m.copy(
                    mainBarDiaMm = 10,
                    mainSpacingM = 0.15,
                    distBarDiaMm = 8,
                    distSpacingM = 0.20,
                )
            },
        ),
        RebarPreset(
            elementType = "FOOTING",
            label = "Footing: 12mm @ 150mm both ways",
            summary = "X & Y mesh 12mm @ 150mm c/c + 4-16mm starters",
            applyTo = { m ->
                m.copy(
                    barXDiaMm = 12,
                    barXSpacingM = 0.15,
                    barYDiaMm = 12,
                    barYSpacingM = 0.15,
                    starterCount = 4,
                    starterDiaMm = 16,
                )
            },
        ),
        RebarPreset(
            elementType = "STAIRCASE",
            label = "Staircase: 12mm @ 150mm",
            summary = "Main 12mm @ 150mm, Dist 8mm @ 200mm, Landing 10mm @ 150mm",
            applyTo = { m ->
                m.copy(
                    mainBarDiaMm = 12,
                    mainSpacingM = 0.15,
                    distBarDiaMm = 8,
                    distSpacingM = 0.20,
                    landingBarDiaMm = 10,
                    landingSpacingM = 0.15,
                )
            },
        ),
        RebarPreset(
            elementType = "SHEAR_WALL",
            label = "Shear Wall: 2-curtain 12mm @ 150mm",
            summary = "Vert 12mm @ 150mm, Horiz 10mm @ 150mm, Boundary 8-16mm + 8mm @ 100mm",
            applyTo = { m ->
                m.copy(
                    vertBarDiaMm = 12,
                    vertSpacingM = 0.15,
                    horizBarDiaMm = 10,
                    horizSpacingM = 0.15,
                    boundaryZoneLengthM = 0.45,
                    boundaryBarCount = 8,
                    boundaryBarDiaMm = 16,
                    boundaryTieDiaMm = 8,
                    boundaryTieSpacingM = 0.10,
                )
            },
        ),
    )

    fun forElementType(elementType: String): List<RebarPreset> {
        val norm = elementType.trim().uppercase()
        return ALL.filter { it.elementType == norm }
    }
}

/**
 * Pure-JVM form validation helper for the offline structural member editor dialog.
 */
object OfflineMemberFormValidator {
    fun parsePositiveQty(raw: String): Double? =
        raw.trim().toDoubleOrNull()?.takeIf { it.isFinite() && it > 0.0 }

    fun areRequiredDimsValid(
        memberType: String,
        dim1Meters: Double?,
        dim2Meters: Double?,
        dim3Meters: Double?,
        dim4Meters: Double?,
    ): Boolean = when (memberType.trim().lowercase()) {
        "slab", "column", "shear_wall" ->
            dim1Meters != null && dim2Meters != null && dim3Meters != null
        "beam", "footing", "staircase" ->
            dim1Meters != null && dim2Meters != null && dim3Meters != null && dim4Meters != null
        else -> false
    }

    fun isFormValid(
        idText: String,
        qtyRaw: String,
        memberType: String,
        dim1Meters: Double?,
        dim2Meters: Double?,
        dim3Meters: Double?,
        dim4Meters: Double?,
    ): Boolean = idText.isNotBlank() &&
        parsePositiveQty(qtyRaw) != null &&
        areRequiredDimsValid(memberType, dim1Meters, dim2Meters, dim3Meters, dim4Meters)
}

@Composable
fun DimensionInputField(
    label: String,
    rawValue: String,
    onRawValueChange: (String) -> Unit,
    onMetersChange: (Double?) -> Unit,
    modifier: Modifier = Modifier,
    initialUnit: DimUnit = DimUnit.M,
    allowZero: Boolean = false,
) {
    var selectedUnit by remember(label, initialUnit) { mutableStateOf(initialUnit) }
    val trimmed = rawValue.trim()
    val parsedMeters = DimensionInputParser.parseToMeters(trimmed, selectedUnit, allowZero = allowZero)
    val isInvalid = trimmed.isNotEmpty() && parsedMeters == null

    Column(modifier = modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            DimUnit.entries.forEach { unit ->
                FilterChip(
                    selected = selectedUnit == unit,
                    onClick = {
                        selectedUnit = unit
                        val updated = DimensionInputParser.parseToMeters(trimmed, unit, allowZero = allowZero)
                        onMetersChange(updated)
                    },
                    label = { Text(unit.label, style = MaterialTheme.typography.labelSmall) },
                )
            }
        }
        OutlinedTextField(
            value = rawValue,
            onValueChange = { next ->
                onRawValueChange(next)
                val meters = DimensionInputParser.parseToMeters(next, selectedUnit, allowZero = allowZero)
                onMetersChange(meters)
            },
            label = { Text(label) },
            placeholder = {
                Text(
                    when (selectedUnit) {
                        DimUnit.MM -> "e.g. 230 or 230mm"
                        DimUnit.CM -> "e.g. 15 or 15cm"
                        DimUnit.M -> "e.g. 4.5 or 4.5m"
                        DimUnit.FT_IN -> "e.g. 10'-6\" or 9\""
                    },
                )
            },
            isError = isInvalid,
            singleLine = true,
            keyboardOptions = KeyboardOptions(
                keyboardType = if (selectedUnit == DimUnit.FT_IN) KeyboardType.Text else KeyboardType.Decimal,
            ),
            supportingText = {
                when {
                    isInvalid -> Text(
                        "Invalid dimension. Enter positive number, metric (mm/cm/m), or imperial (10'-6\", 9\").",
                        color = MaterialTheme.colorScheme.error,
                    )
                    parsedMeters != null -> Text(
                        String.format(Locale.US, "= %.3f m", parsedMeters),
                        color = LocalCivilQuantColors.current.ok,
                    )
                    else -> Text("Supports mm, cm, m, or imperial (10'-6\", 9\")")
                }
            },
            modifier = Modifier
                .fillMaxWidth()
                .padding(bottom = 4.dp),
        )
    }
}
