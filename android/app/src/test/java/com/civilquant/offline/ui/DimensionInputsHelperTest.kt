package com.civilquant.offline.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DimensionInputsHelperTest {

    @Test
    fun parsesImperialFeetAndInchesIncludingUnicodePrimes() {
        val tenSix = DimensionInputParser.parseToMeters("10'-6\"", DimUnit.MM)
        assertNotNull(tenSix)
        assertEquals(10.5 * 0.3048, tenSix!!, 1e-6)

        val nineIn = DimensionInputParser.parseToMeters("9\"", DimUnit.M)
        assertNotNull(nineIn)
        assertEquals(9.0 * 0.0254, nineIn!!, 1e-6)

        val oneSix = DimensionInputParser.parseToMeters("1'-6\"", DimUnit.MM)
        assertNotNull(oneSix)
        assertEquals(1.5 * 0.3048, oneSix!!, 1e-6)

        val unicodeTenSix = DimensionInputParser.parseToMeters("10\u2032\u22126\u2033", DimUnit.MM)
        assertNotNull(unicodeTenSix)
        assertEquals(10.5 * 0.3048, unicodeTenSix!!, 1e-6)

        val unicodeNineIn = DimensionInputParser.parseToMeters("9\u2033", DimUnit.M)
        assertNotNull(unicodeNineIn)
        assertEquals(9.0 * 0.0254, unicodeNineIn!!, 1e-6)
    }

    @Test
    fun parsesExplicitMetricUnits() {
        assertEquals(0.23, DimensionInputParser.parseToMeters("230mm", DimUnit.M)!!, 1e-6)
        assertEquals(0.23, DimensionInputParser.parseToMeters("230 MM", DimUnit.M)!!, 1e-6)
        assertEquals(0.15, DimensionInputParser.parseToMeters("15cm", DimUnit.M)!!, 1e-6)
        assertEquals(4.5, DimensionInputParser.parseToMeters("4.5m", DimUnit.MM)!!, 1e-6)
    }

    @Test
    fun scalesBareNumbersUsingFallbackUnit() {
        assertEquals(0.23, DimensionInputParser.parseToMeters("230", DimUnit.MM)!!, 1e-6)
        assertEquals(0.15, DimensionInputParser.parseToMeters("15", DimUnit.CM)!!, 1e-6)
        assertEquals(4.5, DimensionInputParser.parseToMeters("4.5", DimUnit.M)!!, 1e-6)
        assertEquals(10.0 * 0.3048, DimensionInputParser.parseToMeters("10", DimUnit.FT_IN)!!, 1e-6)
    }

    @Test
    fun rejectsInvalidNegativeZeroAndNanInputs() {
        assertNull(DimensionInputParser.parseToMeters("", DimUnit.MM))
        assertNull(DimensionInputParser.parseToMeters("   ", DimUnit.M))
        assertNull(DimensionInputParser.parseToMeters("-230mm", DimUnit.MM))
        assertNull(DimensionInputParser.parseToMeters("-1.5", DimUnit.M))
        assertNull(DimensionInputParser.parseToMeters("0", DimUnit.MM))
        assertNull(DimensionInputParser.parseToMeters("0m", DimUnit.M))
        assertNull(DimensionInputParser.parseToMeters("NaN", DimUnit.M))
        assertNull(DimensionInputParser.parseToMeters("Infinity", DimUnit.M))
        assertNull(DimensionInputParser.parseToMeters("abc", DimUnit.M))
    }

    @Test
    fun formatsMetersAndRawStringsIntoTargetUnits() {
        assertEquals("230 mm", DimensionInputParser.formatWithUnit(0.23, DimUnit.MM))
        assertEquals("15 cm", DimensionInputParser.formatWithUnit(0.15, DimUnit.CM))
        assertEquals("4.500 m", DimensionInputParser.formatWithUnit(4.5, DimUnit.M))
        assertEquals("10'-6\"", DimensionInputParser.formatWithUnit("10'-6\"", DimUnit.FT_IN))
        assertEquals("0'-9\"", DimensionInputParser.formatWithUnit("9\"", DimUnit.FT_IN))
        assertEquals("229 mm", DimensionInputParser.formatWithUnit("9\"", DimUnit.MM))
    }

    @Test
    fun providesRebarQuickPresetsForAllSixStructuralTypes() {
        val types = listOf("SLAB", "BEAM", "COLUMN", "FOOTING", "STAIRCASE", "SHEAR_WALL")
        for (type in types) {
            val presets = RebarPresets.forElementType(type)
            assertTrue("Expected presets for $type", presets.isNotEmpty())
            val first = presets.first()
            assertTrue(first.label.isNotBlank())
            assertTrue(first.summary.isNotBlank())
        }
        val allPresets = RebarPresets.ALL
        assertEquals(6, allPresets.size)
    }

    @Test
    fun formatsMetersForUnitWithout1000xDriftOnRoundTrip() {
        val mmStr = DimensionInputParser.formatMetersForUnit(0.23, DimUnit.MM)
        assertEquals("230", mmStr)
        assertEquals(0.23, DimensionInputParser.parseToMeters(mmStr, DimUnit.MM)!!, 1e-6)

        val slabMm = DimensionInputParser.formatMetersForUnit(0.15, DimUnit.MM)
        assertEquals("150", slabMm)
        assertEquals(0.15, DimensionInputParser.parseToMeters(slabMm, DimUnit.MM)!!, 1e-6)

        val deductionMm = DimensionInputParser.formatMetersForUnit(0.125, DimUnit.MM)
        assertEquals("125", deductionMm)
        assertEquals(0.125, DimensionInputParser.parseToMeters(deductionMm, DimUnit.MM)!!, 1e-6)

        val cmStr = DimensionInputParser.formatMetersForUnit(0.23, DimUnit.CM)
        assertEquals("23", cmStr)
        assertEquals(0.23, DimensionInputParser.parseToMeters(cmStr, DimUnit.CM)!!, 1e-6)

        val mStr = DimensionInputParser.formatMetersForUnit(0.23, DimUnit.M)
        assertEquals("0.23", mStr)
        assertEquals(0.23, DimensionInputParser.parseToMeters(mStr, DimUnit.M)!!, 1e-6)

        val ftInStr = DimensionInputParser.formatMetersForUnit(10.5 * 0.3048, DimUnit.FT_IN)
        assertEquals("10'-6\"", ftInStr)
        assertEquals(10.5 * 0.3048, DimensionInputParser.parseToMeters(ftInStr, DimUnit.FT_IN)!!, 1e-6)

        val decFtStr = DimensionInputParser.formatMetersForUnit(4.0, DimUnit.FT_IN)
        assertEquals(4.0, DimensionInputParser.parseToMeters(decFtStr, DimUnit.FT_IN)!!, 1e-3)
    }

    @Test
    fun parsesAndFormatsZeroOnlyWhenAllowZeroIsEnabled() {
        assertNull(DimensionInputParser.parseToMeters("0", DimUnit.MM, allowZero = false))
        assertNull(DimensionInputParser.parseToMeters("0mm", DimUnit.M, allowZero = false))
        assertEquals(0.0, DimensionInputParser.parseToMeters("0", DimUnit.MM, allowZero = true)!!, 1e-9)
        assertEquals(0.0, DimensionInputParser.parseToMeters("0.0", DimUnit.M, allowZero = true)!!, 1e-9)
        assertEquals(0.0, DimensionInputParser.parseToMeters("0mm", DimUnit.M, allowZero = true)!!, 1e-9)
        assertEquals(0.0, DimensionInputParser.parseToMeters("0m", DimUnit.MM, allowZero = true)!!, 1e-9)

        assertEquals("", DimensionInputParser.formatMetersForUnit(0.0, DimUnit.MM, allowZero = false))
        assertEquals("0", DimensionInputParser.formatMetersForUnit(0.0, DimUnit.MM, allowZero = true))
        assertEquals("0", DimensionInputParser.formatMetersForUnit(0.0, DimUnit.M, allowZero = true))
    }

    @Test
    fun validatesMemberFormFieldsAcrossAllSixTypes() {
        // 3-dimension types
        for (type in listOf("SLAB", "COLUMN", "SHEAR_WALL")) {
            assertTrue(OfflineMemberFormValidator.isFormValid("M1", "1", type, 0.3, 0.4, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("", "1", type, 0.3, 0.4, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("M1", "0", type, 0.3, 0.4, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("M1", "-2", type, 0.3, 0.4, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("M1", "abc", type, 0.3, 0.4, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("M1", "1", type, null, 0.4, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("M1", "1", type, 0.3, null, 3.0, null))
            assertFalse(OfflineMemberFormValidator.isFormValid("M1", "1", type, 0.3, 0.4, null, null))
        }

        // 4-dimension types (beam allows 0.0 for dim4 slab deduction)
        assertTrue(OfflineMemberFormValidator.isFormValid("B1", "2", "BEAM", 0.23, 0.45, 4.5, 0.0))
        assertFalse(OfflineMemberFormValidator.isFormValid("B1", "2", "BEAM", 0.23, 0.45, 4.5, null))
        for (type in listOf("FOOTING", "STAIRCASE")) {
            assertTrue(OfflineMemberFormValidator.isFormValid("F1", "1", type, 1.8, 1.8, 0.3, 0.55))
            assertFalse(OfflineMemberFormValidator.isFormValid("F1", "1", type, 1.8, 1.8, 0.3, null))
        }
    }
}
