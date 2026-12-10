package com.civilquant.offline.domain

import com.google.gson.Gson
import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class BoqEngineTest {

    companion object {
        private val gson = Gson()

        private fun findRepoRoot(): File {
            var dir: File? = File(".").absoluteFile
            while (dir != null) {
                if (File(dir, "fixtures/boq_parity_cases.json").exists()) {
                    return dir
                }
                dir = dir.parentFile
            }
            error("Could not locate fixtures/boq_parity_cases.json from working directory ${File(".").absolutePath}")
        }

        private val repoRoot: File by lazy { findRepoRoot() }

        private val fixtureRoot: JsonObject by lazy {
            val fixtureFile = File(repoRoot, "fixtures/boq_parity_cases.json")
            JsonParser.parseString(fixtureFile.readText(Charsets.UTF_8)).asJsonObject
        }

        private val casesById: Map<String, JsonObject> by lazy {
            val map = linkedMapOf<String, JsonObject>()
            for (elem in fixtureRoot.getAsJsonArray("cases")) {
                val obj = elem.asJsonObject
                map[obj.get("id").asString] = obj
            }
            map
        }
    }

    private fun JsonObject.strOrNull(key: String): String? {
        val el = this.get(key)
        return if (el == null || el.isJsonNull) null else el.asString
    }

    private fun JsonObject.str(key: String, default: String = ""): String = strOrNull(key) ?: default

    private fun JsonObject.dblOrNull(key: String): Double? {
        val el = this.get(key)
        return if (el == null || el.isJsonNull) null else el.asDouble
    }

    private fun JsonObject.dbl(key: String, default: Double = 0.0): Double = dblOrNull(key) ?: default

    private fun JsonObject.intVal(key: String, default: Int = 0): Int {
        val el = this.get(key)
        return if (el == null || el.isJsonNull) default else el.asInt
    }

    private fun JsonObject.boolVal(key: String, default: Boolean = false): Boolean {
        val el = this.get(key)
        return if (el == null || el.isJsonNull) default else el.asBoolean
    }

    private fun JsonObject.anyVal(key: String, default: Any): Any {
        val el = this.get(key)
        if (el == null || el.isJsonNull) return default
        val prim = el.asJsonPrimitive
        return when {
            prim.isBoolean -> prim.asBoolean
            prim.isNumber -> {
                val d = prim.asDouble
                if (d == d.toLong().toDouble() && !prim.asString.contains('.')) prim.asInt else d
            }
            else -> prim.asString
        }
    }

    private fun buildMixConfig(obj: JsonObject): MixConfig = MixConfig(
        mode = obj.str("mode", "nominal_m20"),
        concreteGrade = obj.str("concrete_grade", "M20"),
        steelGrade = obj.str("steel_grade", "Fe415"),
        wastagePercent = obj.dbl("wastage_percent", 0.0),
        cementKgPerM3 = obj.dblOrNull("cement_kg_per_m3"),
        bagsPerM3 = obj.dblOrNull("bags_per_m3"),
        fineAggFraction = obj.dbl("fine_agg_fraction", 0.35),
        fineAggRatio = obj.dbl("fine_agg_ratio", 1.5),
        coarseAggRatio = obj.dbl("coarse_agg_ratio", 3.0),
        agg20mmRatio = obj.dbl("agg_20mm_ratio", 0.36),
        beamCoverMm = obj.dbl("beam_cover_mm", 20.0),
    )

    private fun buildMemberInput(obj: JsonObject): MemberInput = MemberInput(
        id = obj.str("id"),
        memberType = obj.str("member_type"),
        subtype = obj.str("subtype", ""),
        qty = obj.anyVal("qty", 1),
        concreteGrade = obj.strOrNull("concrete_grade"),
        steelGrade = obj.strOrNull("steel_grade"),
        lxM = obj.anyVal("lx_m", 0.0),
        lyM = obj.anyVal("ly_m", 0.0),
        thicknessM = obj.anyVal("thickness_m", 0.0),
        dropDepthM = obj.anyVal("drop_depth_m", 0.0),
        wallThickM = obj.anyVal("wall_thick_m", 0.0),
        chairDiaMm = obj.anyVal("chair_dia_mm", 12),
        chairRatePerM2 = obj.dbl("chair_rate_per_m2", 1.0),
        mainBarDiaMm = obj.anyVal("main_bar_dia_mm", 0),
        mainSpacingM = obj.anyVal("main_spacing_m", 0.0),
        distBarDiaMm = obj.anyVal("dist_bar_dia_mm", 0),
        distSpacingM = obj.anyVal("dist_spacing_m", 0.0),
        cranksPerBar = obj.intVal("cranks_per_bar", 0),
        bends90PerBar = obj.intVal("bends_90_per_bar", 0),
        topExtraSides = obj.intVal("top_extra_sides", 0),
        topExtraDiaMm = obj.anyVal("top_extra_dia_mm", 0),
        topExtraSpacingM = obj.anyVal("top_extra_spacing_m", 0.0),
        widthM = obj.anyVal("width_m", 0.0),
        depthM = obj.anyVal("depth_m", 0.0),
        lengthM = obj.anyVal("length_m", 0.0),
        heightM = obj.anyVal("height_m", 0.0),
        slabThicknessM = obj.anyVal("slab_thickness_m", 0.0),
        topBarCount = obj.intVal("top_bar_count", 0),
        topBarDiaMm = obj.anyVal("top_bar_dia_mm", 0),
        bottomBarCount = obj.intVal("bottom_bar_count", 0),
        bottomBarDiaMm = obj.anyVal("bottom_bar_dia_mm", 0),
        extraBarCount = obj.intVal("extra_bar_count", 0),
        extraBarDiaMm = obj.anyVal("extra_bar_dia_mm", 0),
        stirrupLegs = obj.intVal("stirrup_legs", 2),
        stirrupDiaMm = obj.anyVal("stirrup_dia_mm", 0),
        stirrupSpacingM = obj.anyVal("stirrup_spacing_m", 0.0),
        primaryBarCount = obj.intVal("primary_bar_count", 0),
        primaryBarDiaMm = obj.anyVal("primary_bar_dia_mm", 0),
        secondaryBarCount = obj.intVal("secondary_bar_count", 0),
        secondaryBarDiaMm = obj.anyVal("secondary_bar_dia_mm", 0),
        includeLap = obj.boolVal("include_lap", false),
        tieDiaMm = obj.anyVal("tie_dia_mm", 0),
        tieConfSpacingM = obj.anyVal("tie_conf_spacing_m", 0.0),
        tieUnconfSpacingM = obj.anyVal("tie_unconf_spacing_m", 0.0),
        breadthM = obj.anyVal("breadth_m", 0.0),
        edgeDepthM = obj.anyVal("edge_depth_m", 0.0),
        totalDepthM = obj.anyVal("total_depth_m", 0.0),
        colWidthM = obj.anyVal("col_width_m", 0.0),
        colDepthM = obj.anyVal("col_depth_m", 0.0),
        barXDiaMm = obj.anyVal("bar_x_dia_mm", 0),
        barXSpacingM = obj.anyVal("bar_x_spacing_m", 0.0),
        barYDiaMm = obj.anyVal("bar_y_dia_mm", 0),
        barYSpacingM = obj.anyVal("bar_y_spacing_m", 0.0),
        starterCount = obj.intVal("starter_count", 0),
        starterDiaMm = obj.anyVal("starter_dia_mm", 0),
        starterFootHookM = obj.anyVal("starter_foot_hook_m", 0.3),
        runM = obj.anyVal("run_m", 0.0),
        riseM = obj.anyVal("rise_m", 0.0),
        waistThicknessM = obj.anyVal("waist_thickness_m", 0.0),
        treadM = obj.anyVal("tread_m", 0.0),
        riserM = obj.anyVal("riser_m", 0.0),
        numSteps = obj.intVal("num_steps", 0),
        landingLengthM = obj.anyVal("landing_length_m", 0.0),
        numLandings = obj.intVal("num_landings", 0),
        landingBarDiaMm = obj.anyVal("landing_bar_dia_mm", 0),
        landingSpacingM = obj.anyVal("landing_spacing_m", 0.0),
        vertBarDiaMm = obj.anyVal("vert_bar_dia_mm", 0),
        vertSpacingM = obj.anyVal("vert_spacing_m", 0.0),
        horizBarDiaMm = obj.anyVal("horiz_bar_dia_mm", 0),
        horizSpacingM = obj.anyVal("horiz_spacing_m", 0.0),
        boundaryZoneLengthM = obj.anyVal("boundary_zone_length_m", 0.0),
        boundaryBarCount = obj.intVal("boundary_bar_count", 0),
        boundaryBarDiaMm = obj.anyVal("boundary_bar_dia_mm", 0),
        boundaryTieDiaMm = obj.anyVal("boundary_tie_dia_mm", 0),
        boundaryTieSpacingM = obj.anyVal("boundary_tie_spacing_m", 0.0),
    )

    private fun buildMembers(arr: JsonArray): List<MemberInput> =
        arr.map { buildMemberInput(it.asJsonObject) }

    private fun buildRawRows(arr: JsonArray): List<RawStage3Row> =
        arr.map { elem ->
            val obj = elem.asJsonObject
            RawStage3Row(
                rowId = obj.str("row_id"),
                elementType = obj.str("element_type"),
                mark = obj.str("mark"),
                width = obj.str("width"),
                depthOrThick = obj.str("depth_or_thick"),
                spanOrLength = obj.str("span_or_length"),
                breadth = obj.str("breadth"),
                planCount = obj.anyVal("plan_count", "1"),
                concreteGrade = obj.str("concrete_grade"),
                steelGrade = obj.str("steel_grade"),
                mainRebarSpec = obj.str("main_rebar_spec"),
                distOrSecRebarSpec = obj.str("dist_or_sec_rebar_spec"),
                stirrupOrTieSpec = obj.str("stirrup_or_tie_spec"),
                sourceUnit = obj.str("source_unit"),
                statusFlag = obj.str("status_flag", "OK"),
                manualReviewStatus = obj.str("manual_review_status", "VERIFIED"),
            )
        }

    private fun JsonArray.toStringList(): List<String> = map { it.asString }

    private fun assertBoqMatchesExpected(caseLabel: String, result: BoqResult, expected: JsonObject) {
        val mat = result.materials
        assertEquals("$caseLabel: net_wet_m3", expected.dbl("net_wet_m3"), mat.netWetM3, 0.0)
        assertEquals("$caseLabel: gross_wet_m3", expected.dbl("gross_wet_m3"), mat.grossWetM3, 0.0)
        assertEquals("$caseLabel: dry_vol_m3", expected.dbl("dry_vol_m3"), mat.dryVolM3, 0.0)
        assertEquals("$caseLabel: gross_wet_cuft", expected.dbl("gross_wet_cuft"), mat.grossWetCuft, 0.0)
        assertEquals("$caseLabel: gross_wet_brass", expected.dbl("gross_wet_brass"), mat.grossWetBrass, 0.0)
        assertEquals("$caseLabel: cement_m3", expected.dbl("cement_m3"), mat.cementM3, 0.0)
        assertEquals("$caseLabel: cement_bags", expected.dbl("cement_bags"), mat.cementBags, 0.0)
        assertEquals("$caseLabel: cement_kg", expected.dbl("cement_kg"), mat.cementKg, 0.0)
        assertEquals("$caseLabel: sand_m3", expected.dbl("sand_m3"), mat.sandM3, 0.0)
        assertEquals("$caseLabel: sand_kg", expected.dbl("sand_kg"), mat.sandKg, 0.0)
        assertEquals("$caseLabel: sand_cuft", expected.dbl("sand_cuft"), mat.sandCuft, 0.0)
        assertEquals("$caseLabel: sand_brass", expected.dbl("sand_brass"), mat.sandBrass, 0.0)
        assertEquals("$caseLabel: agg_total_m3", expected.dbl("agg_total_m3"), mat.aggTotalM3, 0.0)
        assertEquals("$caseLabel: agg_20mm_m3", expected.dbl("agg_20mm_m3"), mat.agg20mmM3, 0.0)
        assertEquals("$caseLabel: agg_10mm_m3", expected.dbl("agg_10mm_m3"), mat.agg10mmM3, 0.0)
        assertEquals("$caseLabel: agg_kg", expected.dbl("agg_kg"), mat.aggKg, 0.0)
        assertEquals("$caseLabel: agg_20mm_kg", expected.dbl("agg_20mm_kg"), mat.agg20mmKg, 0.0)
        assertEquals("$caseLabel: agg_10mm_kg", expected.dbl("agg_10mm_kg"), mat.agg10mmKg, 0.0)

        assertEquals("$caseLabel: total_net_steel_kg", expected.dbl("total_net_steel_kg"), result.totalNetSteelKg, 0.0)
        assertEquals("$caseLabel: total_binding_wire_kg", expected.dbl("total_binding_wire_kg"), result.totalBindingWireKg, 0.0)
        assertEquals("$caseLabel: warnings", expected.getAsJsonArray("warnings").toStringList(), result.warnings)

        val expBars = expected.getAsJsonArray("bar_summary")
        assertEquals("$caseLabel: bar_summary size", expBars.size(), result.barSummary.size)
        for (i in 0 until expBars.size()) {
            val expBar = expBars[i].asJsonObject
            val actBar = result.barSummary[i]
            assertEquals("$caseLabel bar[$i].dia_mm", expBar.intVal("dia_mm"), actBar.diaMm)
            assertEquals("$caseLabel bar[$i].total_length_m", expBar.dbl("total_length_m"), actBar.totalLengthM, 0.0)
            assertEquals("$caseLabel bar[$i].weight_kg", expBar.dbl("weight_kg"), actBar.weightKg, 0.0)
            assertEquals("$caseLabel bar[$i].bars_12m", expBar.intVal("bars_12m"), actBar.bars12m)
            assertEquals("$caseLabel bar[$i].bundles", expBar.intVal("bundles"), actBar.bundles)
        }

        val expMembers = expected.getAsJsonArray("members")
        assertEquals("$caseLabel: members size", expMembers.size(), result.members.size)
        for (i in 0 until expMembers.size()) {
            val expMem = expMembers[i].asJsonObject
            val actMem = result.members[i]
            assertEquals("$caseLabel member[$i].id", expMem.str("id"), actMem.id)
            assertEquals("$caseLabel member[$i].net_wet_m3", expMem.dbl("net_wet_m3"), actMem.netWetM3, 0.0)
            assertEquals("$caseLabel member[$i].steel_kg", expMem.dbl("steel_kg"), actMem.steelKg, 0.0)
            assertEquals("$caseLabel member[$i].steel_intensity_kg_m3", expMem.dbl("steel_intensity_kg_m3"), actMem.steelIntensityKgM3, 0.0)
            assertEquals("$caseLabel member[$i].warnings", expMem.getAsJsonArray("warnings").toStringList(), actMem.warnings)

            val expBbs = expMem.getAsJsonArray("bbs_lines")
            assertEquals("$caseLabel member[$i].bbs_lines size", expBbs.size(), actMem.bbsLines.size)
            for (j in 0 until expBbs.size()) {
                val expLine = expBbs[j].asJsonObject
                val actLine = actMem.bbsLines[j]
                assertEquals("$caseLabel member[$i].bbs[$j].mark", expLine.str("mark"), actLine.mark)
                assertEquals("$caseLabel member[$i].bbs[$j].dia_mm", expLine.intVal("dia_mm"), actLine.diaMm)
                assertEquals("$caseLabel member[$i].bbs[$j].count", expLine.intVal("count"), actLine.count)
                assertEquals("$caseLabel member[$i].bbs[$j].cut_length_m", expLine.dbl("cut_length_m"), actLine.cutLengthM, 0.0)
                assertEquals("$caseLabel member[$i].bbs[$j].laps_per_bar", expLine.intVal("laps_per_bar"), actLine.lapsPerBar)
                assertEquals("$caseLabel member[$i].bbs[$j].total_length_m", expLine.dbl("total_length_m"), actLine.totalLengthM, 0.0)
                assertEquals("$caseLabel member[$i].bbs[$j].weight_kg", expLine.dbl("weight_kg"), actLine.weightKg, 0.0)
            }
        }
    }

    private fun runParityCase(caseId: String) {
        val caseObj = casesById.getValue(caseId)
        val result = BoqEngine.calculateProjectBoq(
            buildMembers(caseObj.getAsJsonArray("members")),
            buildMixConfig(caseObj.getAsJsonObject("mix_config")),
        )
        assertBoqMatchesExpected(caseId, result, caseObj.getAsJsonObject("expected"))

        val alts = caseObj.getAsJsonArray("alt_mix_scenarios")
        if (alts != null) {
            for ((idx, altElem) in alts.withIndex()) {
                val alt = altElem.asJsonObject
                val altRes = BoqEngine.calculateProjectBoq(
                    buildMembers(alt.getAsJsonArray("members")),
                    buildMixConfig(alt.getAsJsonObject("mix_config")),
                )
                assertBoqMatchesExpected("$caseId.alt[$idx]", altRes, alt.getAsJsonObject("expected"))
            }
        }
    }

    @Test
    fun testConstantsMatchFixtureSpec() {
        val constants = fixtureRoot.getAsJsonObject("constants")
        assertEquals(constants.dbl("STANDARD_BAR_LENGTH_M"), UnitConversions.STANDARD_BAR_LENGTH_M, 0.0)
        assertEquals(constants.dbl("CEMENT_BAG_WEIGHT_KG"), UnitConversions.CEMENT_BAG_WEIGHT_KG, 0.0)
        assertEquals(constants.dbl("CEMENT_BAG_VOL_M3"), UnitConversions.CEMENT_BAG_VOL_M3, 0.0)
        assertEquals(constants.dbl("DRY_VOLUME_FACTOR"), UnitConversions.DRY_VOLUME_FACTOR, 0.0)
        assertEquals(constants.dbl("M3_TO_CUFT"), UnitConversions.M3_TO_CUFT, 0.0)
        assertEquals(constants.dbl("CUFT_PER_BRASS"), UnitConversions.CUFT_PER_BRASS, 0.0)
        assertEquals(constants.dbl("SAND_DENSITY_KG_M3"), UnitConversions.SAND_DENSITY_KG_M3, 0.0)
        assertEquals(constants.dbl("STONE_DENSITY_KG_M3"), UnitConversions.STONE_DENSITY_KG_M3, 0.0)
        assertEquals(constants.dbl("BINDING_WIRE_KG_PER_MT"), UnitConversions.BINDING_WIRE_KG_PER_MT, 0.0)
        assertEquals(constants.dbl("UNIT_WEIGHT_FACTOR"), UnitConversions.UNIT_WEIGHT_FACTOR, 0.0)

        val expDias = constants.getAsJsonArray("STANDARD_DIAMETERS_MM").map { it.asInt }
        assertEquals(expDias, UnitConversions.STANDARD_DIAMETERS_MM)

        val expBundles = constants.getAsJsonObject("BUNDLE_COUNTS_BY_DIA").entrySet()
            .associate { it.key.toInt() to it.value.asInt }
        assertEquals(expBundles, UnitConversions.BUNDLE_COUNTS_BY_DIA)

        val expLd = mapOf(
            ("M20" to "Fe415") to 47,
            ("M25" to "Fe415") to 40,
            ("M20" to "Fe500") to 57,
            ("M25" to "Fe500") to 49,
            ("M25" to "Fe550") to 54,
            ("M30" to "Fe500") to 45,
        )
        assertEquals(expLd, UnitConversions.LD_FACTORS)
        assertEquals(49, UnitConversions.getLdFactor("M25", "Fe500"))
        assertEquals(47, UnitConversions.getLdFactor(null, null))
    }

    @Test
    fun testAll18CasesBoqParity() {
        for (i in 1..18) {
            val caseId = "case_%02d".format(i)
            runParityCase(caseId)
        }
    }

    @Test
    fun testCase01UnitVectors() {
        val vectors = casesById.getValue("case_01").getAsJsonObject("unit_test_vectors")
        for (elem in vectors.getAsJsonArray("parse_length_to_meters")) {
            val vec = elem.asJsonObject
            assertEquals(
                vec.dbl("expected_m"),
                UnitConversions.parseLengthToMeters(vec.str("input")),
                1e-9,
            )
        }
        for (elem in vectors.getAsJsonArray("snap_diameter_mm")) {
            val vec = elem.asJsonObject
            val inputEl: JsonElement = vec.get("input")
            val actual = if (inputEl.isJsonPrimitive && inputEl.asJsonPrimitive.isNumber) {
                UnitConversions.snapDiameterMm(inputEl.asDouble)
            } else {
                UnitConversions.snapDiameterMm(inputEl.asString)
            }
            assertEquals(vec.intVal("expected_mm"), actual)
        }
        assertEquals(0, UnitConversions.snapDiameterMm("NaN"))
        assertEquals(0, UnitConversions.snapDiameterMm(Double.NaN))
    }

    @Test
    fun testCase11RoundHalfUpMidpoints() {
        val vectors = casesById.getValue("case_11").getAsJsonObject("unit_test_vectors")
        for (elem in vectors.getAsJsonArray("round_half_up")) {
            val vec = elem.asJsonObject
            assertEquals(
                vec.dbl("expected"),
                UnitConversions.roundHalfUp(vec.dbl("value"), vec.intVal("decimals")),
                0.0,
            )
        }
        assertEquals(0.0002, UnitConversions.roundHalfUp(0.00015, 4), 0.0)
        assertEquals(2.68, UnitConversions.roundHalfUp(2.675, 2), 0.0)
        assertEquals(1.01, UnitConversions.roundHalfUp(1.005, 2), 0.0)
    }

    @Test
    fun testM15RccRejectionFlag() {
        val mix = MixConfig(mode = "nominal_m20", concreteGrade = "M15", steelGrade = "Fe415")
        val member = MemberInput(
            id = "COL_M15",
            memberType = "column",
            qty = 1,
            concreteGrade = "M15",
            steelGrade = "Fe415",
            widthM = 0.3,
            depthM = 0.3,
            heightM = 3.0,
            primaryBarCount = 4,
            primaryBarDiaMm = 12,
            tieDiaMm = 8,
            tieConfSpacingM = 0.1,
            tieUnconfSpacingM = 0.2,
        )
        val result = BoqEngine.calculateProjectBoq(listOf(member), mix)
        assertTrue(result.warnings.contains("PCC_ONLY_M15_IN_RCC"))
        assertTrue(result.members[0].warnings.contains("PCC_ONLY_M15_IN_RCC"))
    }

    @Test
    fun testColumnExact2LoBoundaryNoDoubleCount() {
        val mix = MixConfig(mode = "nominal_m20", concreteGrade = "M25", steelGrade = "Fe500")
        val member = MemberInput(
            id = "COL_EXACT_2LO",
            memberType = "column",
            qty = 1,
            concreteGrade = "M25",
            steelGrade = "Fe500",
            widthM = 0.3,
            depthM = 0.45,
            heightM = 0.90,
            primaryBarCount = 4,
            primaryBarDiaMm = 16,
            tieDiaMm = 8,
            tieConfSpacingM = 0.1,
            tieUnconfSpacingM = 0.2,
        )
        val result = BoqEngine.calculateProjectBoq(listOf(member), mix)
        val marks = result.members[0].bbsLines.map { it.mark }
        assertEquals(listOf("primary", "tie"), marks)
        assertEquals(10, result.members[0].bbsLines[1].count)
    }

    @Test
    fun testNonCircularImportsGuard() {
        val checkerFile = File(
            repoRoot,
            "android/app/src/main/java/com/civilquant/offline/domain/BaselineBoundsChecker.kt",
        )
        assertTrue("BaselineBoundsChecker.kt must exist", checkerFile.exists())
        val source = checkerFile.readText(Charsets.UTF_8)

        val forbiddenTokens = listOf(
            "UnitConversions",
            "parseLengthToMeters",
            "snapDiameterMm",
            "getLdFactor",
            "roundHalfUp",
            "STANDARD_BAR_LENGTH_M",
            "CEMENT_BAG_WEIGHT_KG",
            "CEMENT_BAG_VOL_M3",
            "DRY_VOLUME_FACTOR",
            "M3_TO_CUFT",
            "CUFT_PER_BRASS",
            "SAND_DENSITY_KG_M3",
            "STONE_DENSITY_KG_M3",
            "BINDING_WIRE_KG_PER_MT",
            "UNIT_WEIGHT_FACTOR",
            "STANDARD_DIAMETERS_MM",
            "BUNDLE_COUNTS_BY_DIA",
            "LD_FACTORS",
            "DEFAULT_LD_FACTOR",
        )
        for (token in forbiddenTokens) {
            assertFalse(
                "BaselineBoundsChecker.kt must remain non-circular and not reference $token",
                source.contains(token),
            )
        }
    }

    @Test
    fun testUnicodeAndAsciiIndependentDimParsing() {
        val pairs = listOf(
            Triple("9\u2033", "9\"", 0.2286),
            Triple("18\u2033", "18\"", 0.4572),
            Triple("10\u2032", "10'", 3.048),
            Triple("10\u2032-6\u2033", "10'-6\"", 3.2004),
            Triple("1\u2032 6\u2033", "1' 6\"", 0.4572),
            Triple("10 ft 6 in", "10ft-6in", 3.2004),
            Triple("230mm", "230 mm", 0.23),
            Triple("15cm", "15 cm", 0.15),
            Triple("4.0m", "4.0", 4.0),
        )
        for ((uni, asc, expected) in pairs) {
            assertEquals(expected, BaselineBoundsChecker.independentParseDimM(uni), 1e-6)
            assertEquals(expected, BaselineBoundsChecker.independentParseDimM(asc), 1e-6)
            assertEquals(
                BaselineBoundsChecker.independentParseDimM(uni),
                BaselineBoundsChecker.independentParseDimM(asc),
                1e-12,
            )
        }

        val unicodeDims = BaselineBoundsChecker.independentParseDimsM("9\u2033 \u00d7 18\u2033 \u00d7 10\u2032")
        val asciiDims = BaselineBoundsChecker.independentParseDimsM("9\" x 18\" x 10'")
        assertEquals(3, unicodeDims.size)
        assertEquals(3, asciiDims.size)
        for (i in 0..2) {
            assertEquals(asciiDims[i], unicodeDims[i], 1e-12)
        }
        val vol = unicodeDims[0] * unicodeDims[1] * unicodeDims[2]
        assertEquals(0.3186, UnitConversions.roundHalfUp(vol, 4), 0.0)

        for (bad in listOf("", "   ", "NaN", "-5.0", "invalid")) {
            assertEquals(0.0, BaselineBoundsChecker.independentParseDimM(bad), 0.0)
        }
    }

    @Test
    fun testVerifierCases12To18() {
        for (i in 12..18) {
            val caseId = "case_%02d".format(i)
            val caseObj = casesById.getValue(caseId)
            val rawRows = buildRawRows(caseObj.getAsJsonArray("raw_stage3_rows"))
            val members = buildMembers(caseObj.getAsJsonArray("members"))
            val mixConfig = buildMixConfig(caseObj.getAsJsonObject("mix_config"))

            val boq = BoqEngine.calculateProjectBoq(members, mixConfig)
            val report = BaselineBoundsChecker.verifyBaselineBounds(rawRows, members, mixConfig, boq)

            assertTrue("$caseId verifier passed", report.passed)
            assertTrue("$caseId stage5 unlocked", report.stage5Unlocked)
            assertTrue("$caseId conservation passed", report.conservationPassed)
            assertTrue("$caseId violations empty", report.violations.isEmpty())

            if (caseId == "case_12") {
                val expV = caseObj.getAsJsonObject("expected")
                    .getAsJsonObject("verifier")
                    .getAsJsonObject("baseline_volumes_m3")
                    .dbl("C1_BASE")
                assertEquals(expV, report.baselineVolumesM3.getValue("C1_BASE"), 0.001)
            }
            if (caseId == "case_13") {
                assertEquals(0.2048, report.minSteelPct.getValue("Fe415"), 0.001)
                assertEquals(0.17, report.minSteelPct.getValue("Fe500"), 0.001)
                assertEquals(4.0, report.maxSteelPct, 0.0)
            }
            if (caseId in setOf("case_14", "case_16", "case_17", "case_18")) {
                val expBounds = caseObj.getAsJsonObject("expected")
                    .getAsJsonObject("verifier")
                    .getAsJsonArray("intensity_bounds_kg_m3")
                val mType = members[0].memberType.trim().lowercase()
                val actualBounds = report.intensityBoundsKgM3.getValue(mType)
                assertEquals(expBounds[0].asDouble, actualBounds.first, 0.0)
                assertEquals(expBounds[1].asDouble, actualBounds.second, 0.0)
            }
        }
    }

    @Test
    fun testVerifierNegativeBoundsAndTamperDetection() {
        // Case 13: Fe415 under-reinforced beam fails, over-reinforced (>4%) fails
        val c13 = casesById.getValue("case_13")
        val c13Rows = buildRawRows(c13.getAsJsonArray("raw_stage3_rows"))
        val c13Members = buildMembers(c13.getAsJsonArray("members"))
        val c13Mix = buildMixConfig(c13.getAsJsonObject("mix_config"))

        val underBeam = c13Members[0].copy(
            id = "B13_UNDER_FE415",
            steelGrade = "Fe415",
            bottomBarCount = 2,
            bottomBarDiaMm = 10,
        )
        val underRow = c13Rows[0].copy(
            rowId = "R13_UNDER",
            mark = "B13_UNDER_FE415",
            steelGrade = "Fe415",
            mainRebarSpec = "2-12mm top, 2-10mm bot",
        )
        val underReport = BaselineBoundsChecker.verifyBaselineBounds(
            listOf(underRow),
            listOf(underBeam),
            c13Mix,
            BoqEngine.calculateProjectBoq(listOf(underBeam), c13Mix),
        )
        assertFalse(underReport.passed)
        assertFalse(underReport.stage5Unlocked)
        assertTrue(underReport.violations.any { it.code.contains("MIN_STEEL") })

        val overBeam = c13Members[0].copy(
            id = "B13_OVER",
            topBarCount = 6,
            topBarDiaMm = 25,
            bottomBarCount = 6,
            bottomBarDiaMm = 25,
        )
        val overRow = c13Rows[0].copy(
            rowId = "R13_OVER",
            mark = "B13_OVER",
            mainRebarSpec = "6-25mm top, 6-25mm bot",
        )
        val overReport = BaselineBoundsChecker.verifyBaselineBounds(
            listOf(overRow),
            listOf(overBeam),
            c13Mix,
            BoqEngine.calculateProjectBoq(listOf(overBeam), c13Mix),
        )
        assertFalse(overReport.passed)
        assertTrue(overReport.violations.any { it.code.contains("MAX_STEEL") })

        // Case 15: conservation tamper detection
        val c15 = casesById.getValue("case_15")
        val c15Rows = buildRawRows(c15.getAsJsonArray("raw_stage3_rows"))
        val c15Members = buildMembers(c15.getAsJsonArray("members"))
        val c15Mix = buildMixConfig(c15.getAsJsonObject("mix_config"))
        val c15Boq = BoqEngine.calculateProjectBoq(c15Members, c15Mix)

        val badMatBoq = c15Boq.copy(
            materials = c15Boq.materials.copy(agg20mmM3 = c15Boq.materials.agg20mmM3 + 0.5),
        )
        val badMatReport = BaselineBoundsChecker.verifyBaselineBounds(c15Rows, c15Members, c15Mix, badMatBoq)
        assertFalse(badMatReport.passed)
        assertFalse(badMatReport.conservationPassed)
        assertTrue(badMatReport.violations.any { it.code.contains("CONSERVATION") })

        val badSteelBoq = c15Boq.copy(totalNetSteelKg = c15Boq.totalNetSteelKg + 10.0)
        val badSteelReport = BaselineBoundsChecker.verifyBaselineBounds(c15Rows, c15Members, c15Mix, badSteelBoq)
        assertFalse(badSteelReport.passed)
        assertFalse(badSteelReport.conservationPassed)
        assertTrue(badSteelReport.violations.any { it.code.contains("CONSERVATION") })

        // Extended bounds negative cases (Footing < 0.12%, Staircase > 190 kg/m3, Shear wall < 0.25%)
        val c16 = casesById.getValue("case_16")
        val weakFooting = buildMembers(c16.getAsJsonArray("members"))[0].copy(
            barXDiaMm = 8,
            barXSpacingM = 0.45,
            starterCount = 0,
        )
        val c16Mix = buildMixConfig(c16.getAsJsonObject("mix_config"))
        val weakFReport = BaselineBoundsChecker.verifyBaselineBounds(
            buildRawRows(c16.getAsJsonArray("raw_stage3_rows")),
            listOf(weakFooting),
            c16Mix,
            BoqEngine.calculateProjectBoq(listOf(weakFooting), c16Mix),
        )
        assertFalse(weakFReport.passed)
        assertTrue(weakFReport.violations.any { it.code.contains("MIN_STEEL") || it.code.contains("INTENSITY") })

        val c17 = casesById.getValue("case_17")
        val heavyStair = buildMembers(c17.getAsJsonArray("members"))[0].copy(
            mainBarDiaMm = 25,
            mainSpacingM = 0.075,
        )
        val c17Mix = buildMixConfig(c17.getAsJsonObject("mix_config"))
        val heavyStReport = BaselineBoundsChecker.verifyBaselineBounds(
            buildRawRows(c17.getAsJsonArray("raw_stage3_rows")),
            listOf(heavyStair),
            c17Mix,
            BoqEngine.calculateProjectBoq(listOf(heavyStair), c17Mix),
        )
        assertFalse(heavyStReport.passed)
        assertTrue(heavyStReport.violations.any { it.code.contains("INTENSITY") })

        val c18 = casesById.getValue("case_18")
        val thinSw = buildMembers(c18.getAsJsonArray("members"))[0].copy(
            horizBarDiaMm = 6,
            horizSpacingM = 0.35,
        )
        val c18Mix = buildMixConfig(c18.getAsJsonObject("mix_config"))
        val thinSwReport = BaselineBoundsChecker.verifyBaselineBounds(
            buildRawRows(c18.getAsJsonArray("raw_stage3_rows")),
            listOf(thinSw),
            c18Mix,
            BoqEngine.calculateProjectBoq(listOf(thinSw), c18Mix),
        )
        assertFalse(thinSwReport.passed)
        assertTrue(thinSwReport.violations.any { it.code.contains("MIN_STEEL") || it.code.contains("CURTAIN") })
    }

    @Test
    fun testAutopatchAndSignOffInvalidation() {
        // 1. M15 RCC error blocks stage 5 & invalidates sign-off
        val c12 = casesById.getValue("case_12")
        val c12Rows = buildRawRows(c12.getAsJsonArray("raw_stage3_rows"))
        val c12Members = buildMembers(c12.getAsJsonArray("members"))
        val c12Mix = buildMixConfig(c12.getAsJsonObject("mix_config"))

        val m15Res = BaselineBoundsChecker.runVerifiedCalculationLoop(
            listOf(c12Rows[0].copy(concreteGrade = "M15")),
            listOf(c12Members[0].copy(concreteGrade = "M15")),
            c12Mix.copy(concreteGrade = "M15"),
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "abc123"),
        )
        assertFalse(m15Res.report.passed)
        assertFalse(m15Res.report.stage5Unlocked)
        assertTrue(m15Res.report.violations.any { it.code == "PCC_ONLY_M15_IN_RCC" })
        assertFalse(m15Res.signoff.isValid)
        assertNotNull(m15Res.signoff.invalidatedReason)

        // 2. mm_in_stirrup_swap autopatch invalidates prior sign-off & locks stage 5
        val c13 = casesById.getValue("case_13")
        val c13Rows = buildRawRows(c13.getAsJsonArray("raw_stage3_rows"))
        val c13Members = buildMembers(c13.getAsJsonArray("members"))
        val c13Mix = buildMixConfig(c13.getAsJsonObject("mix_config"))

        val stirrupRes = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c13Rows,
            listOf(c13Members[0].copy(stirrupSpacingM = 150.0), c13Members[1]),
            c13Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "sig1"),
            maxRecalcPasses = 2,
        )
        assertTrue(stirrupRes.report.passed)
        assertEquals(1, stirrupRes.report.recalcPasses)
        assertTrue(stirrupRes.report.patchesApplied.any { it.rule == "mm_in_stirrup_swap" })
        assertFalse(stirrupRes.signoff.isValid)
        assertTrue(stirrupRes.signoff.invalidatedReason?.contains("mm_in_stirrup_swap") == true)
        assertFalse(stirrupRes.report.stage5Unlocked)

        // 3. ft_in_unit_mismatch + qty_double_count autopatch
        val mismatchedCol = c12Members[0].copy(widthM = 9.0, depthM = 18.0, heightM = 10.0, qty = 2)
        val unitRes = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c12Rows,
            listOf(mismatchedCol),
            c12Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "sig2"),
            maxRecalcPasses = 2,
        )
        assertTrue(unitRes.report.passed)
        assertTrue(unitRes.report.recalcPasses in 1..2)
        val appliedRules = unitRes.report.patchesApplied.map { it.rule }.toSet()
        assertTrue(appliedRules.contains("ft_in_unit_mismatch"))
        assertTrue(appliedRules.contains("qty_double_count"))
        assertFalse(unitRes.signoff.isValid)
        assertFalse(unitRes.report.stage5Unlocked)
        assertEquals(0.3186, unitRes.boqResult.netWetM3, 0.0)

        // 4. Unresolvable discrepancy halts and locks stage 5
        val unresolvableRes = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c12Rows,
            listOf(c12Members[0].copy(widthM = 2.5)),
            c12Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "sig3"),
            maxRecalcPasses = 2,
        )
        assertFalse(unresolvableRes.report.passed)
        assertFalse(unresolvableRes.report.stage5Unlocked)
        assertFalse(unresolvableRes.signoff.isValid)
    }

    @Test
    fun testBlankGradeFallbackBeamCoverNanAndUnitParsing() {
        val nanMix = MixConfig(
            mode = "nominal_m20",
            concreteGrade = "M25",
            steelGrade = "Fe500",
            beamCoverMm = Double.NaN,
        )
        val blankBeam = MemberInput(
            id = "B_BLANK",
            memberType = "beam",
            qty = 1,
            concreteGrade = "   ",
            steelGrade = "",
            widthM = 0.23,
            depthM = 0.45,
            lengthM = 4.0,
            slabThicknessM = 0.15,
            topBarCount = 2,
            topBarDiaMm = 16,
            bottomBarCount = 3,
            bottomBarDiaMm = 16,
            stirrupLegs = 2,
            stirrupDiaMm = 8,
            stirrupSpacingM = 0.15,
        )
        val explicitMix = MixConfig(
            mode = "nominal_m20",
            concreteGrade = "M25",
            steelGrade = "Fe500",
            beamCoverMm = 20.0,
        )
        val explicitBeam = blankBeam.copy(concreteGrade = "M25", steelGrade = "Fe500")
        assertEquals(
            BoqEngine.calculateProjectBoq(listOf(explicitBeam), explicitMix),
            BoqEngine.calculateProjectBoq(listOf(blankBeam), nanMix),
        )

        val negCoverMix = explicitMix.copy(beamCoverMm = -5.0)
        val zeroCoverMix = explicitMix.copy(beamCoverMm = 0.0)
        assertEquals(
            BoqEngine.calculateProjectBoq(listOf(explicitBeam), zeroCoverMix),
            BoqEngine.calculateProjectBoq(listOf(explicitBeam), negCoverMix),
        )

        assertEquals(0.4572, UnitConversions.parseLengthToMeters("1'6\""), 1e-9)
        assertEquals(3.2004, UnitConversions.parseLengthToMeters("10\u2032\u20136\u2033"), 1e-9)
        assertEquals(3.2004, UnitConversions.parseLengthToMeters("10\u2032\u20146\u2033"), 1e-9)
        assertEquals(3.2004, UnitConversions.parseLengthToMeters("10\u20186\u201c"), 1e-9)
        assertEquals(0.0, UnitConversions.parseLengthToMeters("\u22125.0"), 0.0)
    }

    @Test
    fun testBarCountEpsilonUnitSuffixedSpacingAndColumnEdgeWarnings() {
        val mix = MixConfig(mode = "nominal_m20", concreteGrade = "M25", steelGrade = "Fe500")
        val slab = MemberInput(
            id = "SLAB_EPS",
            memberType = "slab",
            subtype = "two_way",
            qty = 1,
            lxM = 1.2,
            lyM = 1.4,
            thicknessM = 0.15,
            mainBarDiaMm = 10,
            mainSpacingM = 0.2,
            distBarDiaMm = 8,
            distSpacingM = 0.2,
        )
        val beam = MemberInput(
            id = "BEAM_EPS",
            memberType = "beam",
            qty = 1,
            widthM = 0.23,
            depthM = 0.4,
            lengthM = 0.6,
            slabThicknessM = 0.15,
            topBarCount = 2,
            topBarDiaMm = 12,
            bottomBarCount = 2,
            bottomBarDiaMm = 12,
            stirrupLegs = 2,
            stirrupDiaMm = 8,
            stirrupSpacingM = 0.1,
        )
        val beamSuffixed = beam.copy(id = "B_SUF", lengthM = 4.0, stirrupSpacingM = "150mm")
        val beamInch = beam.copy(id = "B_INCH", lengthM = 4.0, stirrupSpacingM = "6\"")
        val sunkNoChair = MemberInput(
            id = "SUNK_0",
            memberType = "slab",
            subtype = "sunk",
            qty = 1,
            lxM = 3.0,
            lyM = 2.0,
            thicknessM = 0.125,
            dropDepthM = 0.3,
            wallThickM = 0.15,
            chairDiaMm = 0,
            chairRatePerM2 = 0.0,
            mainBarDiaMm = 8,
            mainSpacingM = "150mm",
            distBarDiaMm = 8,
            distSpacingM = "200mm",
        )
        val tallColNoUnconf = MemberInput(
            id = "COL_NO_UNCONF",
            memberType = "column",
            qty = 1,
            widthM = 0.3,
            depthM = 0.45,
            heightM = 3.2,
            primaryBarCount = 6,
            primaryBarDiaMm = 16,
            tieDiaMm = 8,
            tieConfSpacingM = 0.1,
            tieUnconfSpacingM = 0.0,
        )

        val res = BoqEngine.calculateProjectBoq(
            listOf(slab, beam, beamSuffixed, beamInch, sunkNoChair, tallColNoUnconf),
            mix,
        )
        val slabLines = res.members[0].bbsLines.associate { it.mark to it.count }
        val beamLines = res.members[1].bbsLines.associate { it.mark to it.count }
        assertEquals(8, slabLines.getValue("main"))
        assertEquals(7, slabLines.getValue("dist"))
        assertEquals(7, beamLines.getValue("stirrup_2L"))
        assertTrue(res.members[2].warnings.isEmpty())
        assertEquals(27, res.members[2].bbsLines[2].count)
        assertTrue(res.members[3].warnings.isEmpty())
        assertEquals(27, res.members[3].bbsLines[2].count)
        assertTrue(res.members[4].warnings.isEmpty())
        assertEquals(listOf("main", "dist"), res.members[4].bbsLines.map { it.mark })
        assertTrue("INVALID_SPACING_OR_DIA" in res.members[5].warnings)
    }

    @Test
    fun testMultiPassCascadeAndRawRebarMismatchDetection() {
        val c12 = casesById.getValue("case_12")
        val c12Rows = buildRawRows(c12.getAsJsonArray("raw_stage3_rows"))
        val c12Members = buildMembers(c12.getAsJsonArray("members"))
        val c12Mix = buildMixConfig(c12.getAsJsonObject("mix_config"))

        val cascadingCol = c12Members[0].copy(
            tieDiaMm = 100.0,
            tieConfSpacingM = 0.008,
            tieUnconfSpacingM = 200.0,
        )

        val res1 = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c12Rows,
            listOf(cascadingCol),
            c12Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "c1"),
            maxRecalcPasses = 1,
        )
        assertFalse(res1.report.passed)
        assertEquals(1, res1.report.recalcPasses)
        assertFalse(res1.report.stage5Unlocked)
        assertFalse(res1.signoff.isValid)

        val res2 = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c12Rows,
            listOf(cascadingCol),
            c12Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "c2"),
            maxRecalcPasses = 2,
        )
        assertTrue(res2.report.passed)
        assertEquals(2, res2.report.recalcPasses)
        assertFalse(res2.report.stage5Unlocked)
        assertFalse(res2.signoff.isValid)
        assertEquals(2, res2.report.patchesApplied.size)
        assertEquals(46.81, res2.boqResult.totalNetSteelKg, 0.0)

        val overCapRes = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c12Rows,
            listOf(cascadingCol.copy(widthM = 2.5)),
            c12Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "c3"),
            maxRecalcPasses = 2,
        )
        assertFalse(overCapRes.report.passed)
        assertEquals(2, overCapRes.report.recalcPasses)
        assertFalse(overCapRes.report.stage5Unlocked)
        assertFalse(overCapRes.signoff.isValid)

        // RawStage3Row rebar spec mismatch & variant checks
        val badColReport = BaselineBoundsChecker.verifyBaselineBounds(
            listOf(c12Rows[0].copy(mainRebarSpec = "8-20mm")),
            c12Members,
            c12Mix,
            BoqEngine.calculateProjectBoq(c12Members, c12Mix),
        )
        assertFalse(badColReport.passed)
        assertTrue(badColReport.violations.any { it.code == "RAW_REBAR_MISMATCH" })

        val c13 = casesById.getValue("case_13")
        val c13Rows = buildRawRows(c13.getAsJsonArray("raw_stage3_rows"))
        val c13Members = buildMembers(c13.getAsJsonArray("members"))
        val c13Mix = buildMixConfig(c13.getAsJsonObject("mix_config"))

        val hyphenRes = BaselineBoundsChecker.verifyBaselineBounds(
            listOf(c13Rows[0].copy(stirrupOrTieSpec = "2L-8mm @ 150mm"), c13Rows[1]),
            c13Members,
            c13Mix,
            BoqEngine.calculateProjectBoq(c13Members, c13Mix),
        )
        assertTrue(hyphenRes.passed)

        val badLegsRes = BaselineBoundsChecker.verifyBaselineBounds(
            listOf(c13Rows[0].copy(stirrupOrTieSpec = "4L-8mm @ 150mm"), c13Rows[1]),
            c13Members,
            c13Mix,
            BoqEngine.calculateProjectBoq(c13Members, c13Mix),
        )
        assertFalse(badLegsRes.passed)
        assertTrue(badLegsRes.violations.any { it.code == "RAW_REBAR_MISMATCH" })

        // Raw-mm dia/spacing swap (dia=150, sp=8) is caught and autopatched
        val swappedBeamRes = BaselineBoundsChecker.runVerifiedCalculationLoop(
            c13Rows,
            listOf(c13Members[0].copy(stirrupDiaMm = 150, stirrupSpacingM = 8), c13Members[1]),
            c13Mix,
            SignOffState(isValid = true, signedBy = "eng@civilquant.local", snapshotSha256 = "s_raw"),
            maxRecalcPasses = 2,
        )
        assertTrue(swappedBeamRes.report.passed)
        assertTrue(swappedBeamRes.report.patchesApplied.any { it.rule == "mm_in_stirrup_swap" })
        assertFalse(swappedBeamRes.signoff.isValid)

        // Unmatched raw row + duplicate member/row detection
        val dupReport = BaselineBoundsChecker.verifyBaselineBounds(
            listOf(c12Rows[0], c12Rows[0].copy(rowId = "R_DUP"), c12Rows[0].copy(rowId = "R_EXTRA", mark = "MISSING_MEM")),
            listOf(c12Members[0], c12Members[0]),
            c12Mix,
            BoqEngine.calculateProjectBoq(c12Members, c12Mix),
        )
        val dupCodes = dupReport.violations.map { it.code }.toSet()
        assertTrue("UNMATCHED_RAW_ROW" in dupCodes)
        assertTrue("DUPLICATE_RAW_ROW_MARK" in dupCodes)
        assertTrue("DUPLICATE_MEMBER_ID" in dupCodes)

        // Verifier ROUND_HALF_UP midpoint check (0.02665 -> 0.0267)
        val c14 = casesById.getValue("case_14")
        val c14Members = buildMembers(c14.getAsJsonArray("members"))
        val c14Mix = buildMixConfig(c14.getAsJsonObject("mix_config"))
        val midSlab = c14Members[0].copy(id = "S_MID_RHU", lxM = 0.5, lyM = 0.533, thicknessM = 0.1)
        val midReport = BaselineBoundsChecker.verifyBaselineBounds(
            emptyList(),
            listOf(midSlab),
            c14Mix,
            BoqEngine.calculateProjectBoq(listOf(midSlab), c14Mix),
        )
        assertEquals(0.0267, midReport.baselineVolumesM3.getValue("S_MID_RHU"), 0.0)
    }
}
