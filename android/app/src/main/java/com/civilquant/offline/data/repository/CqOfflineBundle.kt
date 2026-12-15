package com.civilquant.offline.data.repository

import com.civilquant.offline.domain.BarSummary
import com.civilquant.offline.domain.BbsLineItem
import com.civilquant.offline.domain.BoqResult
import com.civilquant.offline.domain.MaterialBreakdown
import com.civilquant.offline.domain.MemberInput
import com.civilquant.offline.domain.MemberResult
import com.civilquant.offline.domain.MixConfig
import com.civilquant.offline.domain.UnitConversions
import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.JsonSyntaxException
import com.google.gson.annotations.SerializedName
import com.google.gson.reflect.TypeToken
import kotlin.math.roundToInt

const val CQOFFLINE_SCHEMA_VERSION: String = "1.0"

data class CqOfflineMixConfig(
    @SerializedName("mode") val mode: String = "nominal_m20",
    @SerializedName("concrete_grade") val concreteGrade: String = "M20",
    @SerializedName("steel_grade") val steelGrade: String = "Fe415",
    @SerializedName("wastage_percent") val wastagePercent: Double = 0.0,
    @SerializedName("cement_kg_per_m3") val cementKgPerM3: Double? = null,
    @SerializedName("bags_per_m3") val bagsPerM3: Double? = null,
    @SerializedName("fine_agg_fraction") val fineAggFraction: Double = 0.35,
    @SerializedName("fine_agg_ratio") val fineAggRatio: Double = 1.5,
    @SerializedName("coarse_agg_ratio") val coarseAggRatio: Double = 3.0,
    @SerializedName("agg_20mm_ratio") val agg20mmRatio: Double = 0.36,
    @SerializedName("beam_cover_mm") val beamCoverMm: Double = 20.0,
) {
    fun normalized(): CqOfflineMixConfig = copy(
        mode = safeStr(mode, "nominal_m20"),
        concreteGrade = safeStr(concreteGrade, "M20"),
        steelGrade = safeStr(steelGrade, "Fe415"),
    )

    fun toDomain(): MixConfig {
        val norm = normalized()
        return MixConfig(
            mode = norm.mode,
            concreteGrade = norm.concreteGrade,
            steelGrade = norm.steelGrade,
            wastagePercent = norm.wastagePercent,
            cementKgPerM3 = norm.cementKgPerM3,
            bagsPerM3 = norm.bagsPerM3,
            fineAggFraction = norm.fineAggFraction,
            fineAggRatio = norm.fineAggRatio,
            coarseAggRatio = norm.coarseAggRatio,
            agg20mmRatio = norm.agg20mmRatio,
            beamCoverMm = norm.beamCoverMm,
        )
    }

    companion object {
        fun fromDomain(mix: MixConfig): CqOfflineMixConfig = CqOfflineMixConfig(
            mode = mix.mode,
            concreteGrade = mix.concreteGrade,
            steelGrade = mix.steelGrade,
            wastagePercent = mix.wastagePercent,
            cementKgPerM3 = mix.cementKgPerM3,
            bagsPerM3 = mix.bagsPerM3,
            fineAggFraction = mix.fineAggFraction,
            fineAggRatio = mix.fineAggRatio,
            coarseAggRatio = mix.coarseAggRatio,
            agg20mmRatio = mix.agg20mmRatio,
            beamCoverMm = mix.beamCoverMm,
        )
    }
}

data class CqOfflineMember(
    @SerializedName("id") val id: String = "",
    @SerializedName("member_type") val memberType: String = "",
    @SerializedName("subtype") val subtype: String = "",
    @SerializedName("qty") val qty: Double = 1.0,
    @SerializedName("concrete_grade") val concreteGrade: String? = null,
    @SerializedName("steel_grade") val steelGrade: String? = null,
    @SerializedName("chair_rate_per_m2") val chairRatePerM2: Double = 1.0,
    @SerializedName("include_lap") val includeLap: Boolean = false,
    // Dimension / spacing fields in meters (_DIM_M_FIELDS)
    @SerializedName("lx_m") val lxM: Double = 0.0,
    @SerializedName("ly_m") val lyM: Double = 0.0,
    @SerializedName("thickness_m") val thicknessM: Double = 0.0,
    @SerializedName("drop_depth_m") val dropDepthM: Double = 0.0,
    @SerializedName("wall_thick_m") val wallThickM: Double = 0.0,
    @SerializedName("main_spacing_m") val mainSpacingM: Double = 0.0,
    @SerializedName("dist_spacing_m") val distSpacingM: Double = 0.0,
    @SerializedName("top_extra_spacing_m") val topExtraSpacingM: Double = 0.0,
    @SerializedName("width_m") val widthM: Double = 0.0,
    @SerializedName("depth_m") val depthM: Double = 0.0,
    @SerializedName("length_m") val lengthM: Double = 0.0,
    @SerializedName("height_m") val heightM: Double = 0.0,
    @SerializedName("slab_thickness_m") val slabThicknessM: Double = 0.0,
    @SerializedName("stirrup_spacing_m") val stirrupSpacingM: Double = 0.0,
    @SerializedName("tie_conf_spacing_m") val tieConfSpacingM: Double = 0.0,
    @SerializedName("tie_unconf_spacing_m") val tieUnconfSpacingM: Double = 0.0,
    @SerializedName("breadth_m") val breadthM: Double = 0.0,
    @SerializedName("edge_depth_m") val edgeDepthM: Double = 0.0,
    @SerializedName("total_depth_m") val totalDepthM: Double = 0.0,
    @SerializedName("col_width_m") val colWidthM: Double = 0.0,
    @SerializedName("col_depth_m") val colDepthM: Double = 0.0,
    @SerializedName("bar_x_spacing_m") val barXSpacingM: Double = 0.0,
    @SerializedName("bar_y_spacing_m") val barYSpacingM: Double = 0.0,
    @SerializedName("starter_foot_hook_m") val starterFootHookM: Double = 0.3,
    @SerializedName("run_m") val runM: Double = 0.0,
    @SerializedName("rise_m") val riseM: Double = 0.0,
    @SerializedName("waist_thickness_m") val waistThicknessM: Double = 0.0,
    @SerializedName("tread_m") val treadM: Double = 0.0,
    @SerializedName("riser_m") val riserM: Double = 0.0,
    @SerializedName("landing_length_m") val landingLengthM: Double = 0.0,
    @SerializedName("landing_spacing_m") val landingSpacingM: Double = 0.0,
    @SerializedName("vert_spacing_m") val vertSpacingM: Double = 0.0,
    @SerializedName("horiz_spacing_m") val horizSpacingM: Double = 0.0,
    @SerializedName("boundary_zone_length_m") val boundaryZoneLengthM: Double = 0.0,
    @SerializedName("boundary_tie_spacing_m") val boundaryTieSpacingM: Double = 0.0,
    // Diameter fields in mm (_DIA_MM_FIELDS)
    @SerializedName("chair_dia_mm") val chairDiaMm: Int = 12,
    @SerializedName("main_bar_dia_mm") val mainBarDiaMm: Int = 0,
    @SerializedName("dist_bar_dia_mm") val distBarDiaMm: Int = 0,
    @SerializedName("top_extra_dia_mm") val topExtraDiaMm: Int = 0,
    @SerializedName("top_bar_dia_mm") val topBarDiaMm: Int = 0,
    @SerializedName("bottom_bar_dia_mm") val bottomBarDiaMm: Int = 0,
    @SerializedName("extra_bar_dia_mm") val extraBarDiaMm: Int = 0,
    @SerializedName("stirrup_dia_mm") val stirrupDiaMm: Int = 0,
    @SerializedName("primary_bar_dia_mm") val primaryBarDiaMm: Int = 0,
    @SerializedName("secondary_bar_dia_mm") val secondaryBarDiaMm: Int = 0,
    @SerializedName("tie_dia_mm") val tieDiaMm: Int = 0,
    @SerializedName("bar_x_dia_mm") val barXDiaMm: Int = 0,
    @SerializedName("bar_y_dia_mm") val barYDiaMm: Int = 0,
    @SerializedName("starter_dia_mm") val starterDiaMm: Int = 0,
    @SerializedName("landing_bar_dia_mm") val landingBarDiaMm: Int = 0,
    @SerializedName("vert_bar_dia_mm") val vertBarDiaMm: Int = 0,
    @SerializedName("horiz_bar_dia_mm") val horizBarDiaMm: Int = 0,
    @SerializedName("boundary_bar_dia_mm") val boundaryBarDiaMm: Int = 0,
    @SerializedName("boundary_tie_dia_mm") val boundaryTieDiaMm: Int = 0,
    // Integer count fields (_INT_FIELDS)
    @SerializedName("cranks_per_bar") val cranksPerBar: Int = 0,
    @SerializedName("bends_90_per_bar") val bends90PerBar: Int = 0,
    @SerializedName("top_extra_sides") val topExtraSides: Int = 0,
    @SerializedName("top_bar_count") val topBarCount: Int = 0,
    @SerializedName("bottom_bar_count") val bottomBarCount: Int = 0,
    @SerializedName("extra_bar_count") val extraBarCount: Int = 0,
    @SerializedName("stirrup_legs") val stirrupLegs: Int = 2,
    @SerializedName("primary_bar_count") val primaryBarCount: Int = 0,
    @SerializedName("secondary_bar_count") val secondaryBarCount: Int = 0,
    @SerializedName("starter_count") val starterCount: Int = 0,
    @SerializedName("num_steps") val numSteps: Int = 0,
    @SerializedName("num_landings") val numLandings: Int = 0,
    @SerializedName("boundary_bar_count") val boundaryBarCount: Int = 0,
) {
    fun normalized(): CqOfflineMember = copy(
        id = safeStr(id),
        memberType = safeStr(memberType),
        subtype = safeStr(subtype),
    )

    fun toDomain(): MemberInput {
        val norm = normalized()
        return MemberInput(
            id = norm.id,
            memberType = norm.memberType.trim().lowercase(),
            subtype = norm.subtype,
        qty = if (qty == qty.toLong().toDouble()) qty.toInt() else qty,
        concreteGrade = concreteGrade,
        steelGrade = steelGrade,
        lxM = lxM,
        lyM = lyM,
        thicknessM = thicknessM,
        dropDepthM = dropDepthM,
        wallThickM = wallThickM,
        chairDiaMm = chairDiaMm,
        chairRatePerM2 = chairRatePerM2,
        mainBarDiaMm = mainBarDiaMm,
        mainSpacingM = mainSpacingM,
        distBarDiaMm = distBarDiaMm,
        distSpacingM = distSpacingM,
        cranksPerBar = cranksPerBar,
        bends90PerBar = bends90PerBar,
        topExtraSides = topExtraSides,
        topExtraDiaMm = topExtraDiaMm,
        topExtraSpacingM = topExtraSpacingM,
        widthM = widthM,
        depthM = depthM,
        lengthM = lengthM,
        heightM = heightM,
        slabThicknessM = slabThicknessM,
        topBarCount = topBarCount,
        topBarDiaMm = topBarDiaMm,
        bottomBarCount = bottomBarCount,
        bottomBarDiaMm = bottomBarDiaMm,
        extraBarCount = extraBarCount,
        extraBarDiaMm = extraBarDiaMm,
        stirrupLegs = stirrupLegs,
        stirrupDiaMm = stirrupDiaMm,
        stirrupSpacingM = stirrupSpacingM,
        primaryBarCount = primaryBarCount,
        primaryBarDiaMm = primaryBarDiaMm,
        secondaryBarCount = secondaryBarCount,
        secondaryBarDiaMm = secondaryBarDiaMm,
        includeLap = includeLap,
        tieDiaMm = tieDiaMm,
        tieConfSpacingM = tieConfSpacingM,
        tieUnconfSpacingM = tieUnconfSpacingM,
        breadthM = breadthM,
        edgeDepthM = edgeDepthM,
        totalDepthM = totalDepthM,
        colWidthM = colWidthM,
        colDepthM = colDepthM,
        barXDiaMm = barXDiaMm,
        barXSpacingM = barXSpacingM,
        barYDiaMm = barYDiaMm,
        barYSpacingM = barYSpacingM,
        starterCount = starterCount,
        starterDiaMm = starterDiaMm,
        starterFootHookM = starterFootHookM,
        runM = runM,
        riseM = riseM,
        waistThicknessM = waistThicknessM,
        treadM = treadM,
        riserM = riserM,
        numSteps = numSteps,
        landingLengthM = landingLengthM,
        numLandings = numLandings,
        landingBarDiaMm = landingBarDiaMm,
        landingSpacingM = landingSpacingM,
        vertBarDiaMm = vertBarDiaMm,
        vertSpacingM = vertSpacingM,
        horizBarDiaMm = horizBarDiaMm,
        horizSpacingM = horizSpacingM,
        boundaryZoneLengthM = boundaryZoneLengthM,
        boundaryBarCount = boundaryBarCount,
        boundaryBarDiaMm = boundaryBarDiaMm,
            boundaryTieDiaMm = boundaryTieDiaMm,
            boundaryTieSpacingM = boundaryTieSpacingM,
        )
    }

    companion object {
        private fun dimM(raw: Any?): Double =
            UnitConversions.roundHalfUp(UnitConversions.parseLengthToMeters(raw), 6)

        private fun spacingM(raw: Any?): Double {
            val parsed = UnitConversions.parseSpacingMeters(raw) ?: 0.0
            return UnitConversions.roundHalfUp(parsed, 6)
        }

        private fun diaMm(raw: Any?): Int {
            val v = UnitConversions.toFiniteDouble(raw) ?: return 0
            if (v <= 0.0) return 0
            return UnitConversions.snapDiameterMm(v)
        }

        fun fromDomain(member: MemberInput): CqOfflineMember {
            val qtyVal = UnitConversions.toFiniteDouble(member.qty) ?: 1.0
            return CqOfflineMember(
                id = member.id,
                memberType = member.memberType.trim().uppercase(),
                subtype = member.subtype,
                qty = qtyVal,
                concreteGrade = member.concreteGrade,
                steelGrade = member.steelGrade,
                chairRatePerM2 = member.chairRatePerM2,
                includeLap = member.includeLap,
                lxM = dimM(member.lxM),
                lyM = dimM(member.lyM),
                thicknessM = dimM(member.thicknessM),
                dropDepthM = dimM(member.dropDepthM),
                wallThickM = dimM(member.wallThickM),
                mainSpacingM = spacingM(member.mainSpacingM),
                distSpacingM = spacingM(member.distSpacingM),
                topExtraSpacingM = spacingM(member.topExtraSpacingM),
                widthM = dimM(member.widthM),
                depthM = dimM(member.depthM),
                lengthM = dimM(member.lengthM),
                heightM = dimM(member.heightM),
                slabThicknessM = dimM(member.slabThicknessM),
                stirrupSpacingM = spacingM(member.stirrupSpacingM),
                tieConfSpacingM = spacingM(member.tieConfSpacingM),
                tieUnconfSpacingM = spacingM(member.tieUnconfSpacingM),
                breadthM = dimM(member.breadthM),
                edgeDepthM = dimM(member.edgeDepthM),
                totalDepthM = dimM(member.totalDepthM),
                colWidthM = dimM(member.colWidthM),
                colDepthM = dimM(member.colDepthM),
                barXSpacingM = spacingM(member.barXSpacingM),
                barYSpacingM = spacingM(member.barYSpacingM),
                starterFootHookM = dimM(member.starterFootHookM),
                runM = dimM(member.runM),
                riseM = dimM(member.riseM),
                waistThicknessM = dimM(member.waistThicknessM),
                treadM = dimM(member.treadM),
                riserM = dimM(member.riserM),
                landingLengthM = dimM(member.landingLengthM),
                landingSpacingM = spacingM(member.landingSpacingM),
                vertSpacingM = spacingM(member.vertSpacingM),
                horizSpacingM = spacingM(member.horizSpacingM),
                boundaryZoneLengthM = dimM(member.boundaryZoneLengthM),
                boundaryTieSpacingM = spacingM(member.boundaryTieSpacingM),
                chairDiaMm = diaMm(member.chairDiaMm).let { if (it == 0) (UnitConversions.toFiniteDouble(member.chairDiaMm)?.roundToInt() ?: 0) else it },
                mainBarDiaMm = diaMm(member.mainBarDiaMm),
                distBarDiaMm = diaMm(member.distBarDiaMm),
                topExtraDiaMm = diaMm(member.topExtraDiaMm),
                topBarDiaMm = diaMm(member.topBarDiaMm),
                bottomBarDiaMm = diaMm(member.bottomBarDiaMm),
                extraBarDiaMm = diaMm(member.extraBarDiaMm),
                stirrupDiaMm = diaMm(member.stirrupDiaMm),
                primaryBarDiaMm = diaMm(member.primaryBarDiaMm),
                secondaryBarDiaMm = diaMm(member.secondaryBarDiaMm),
                tieDiaMm = diaMm(member.tieDiaMm),
                barXDiaMm = diaMm(member.barXDiaMm),
                barYDiaMm = diaMm(member.barYDiaMm),
                starterDiaMm = diaMm(member.starterDiaMm),
                landingBarDiaMm = diaMm(member.landingBarDiaMm),
                vertBarDiaMm = diaMm(member.vertBarDiaMm),
                horizBarDiaMm = diaMm(member.horizBarDiaMm),
                boundaryBarDiaMm = diaMm(member.boundaryBarDiaMm),
                boundaryTieDiaMm = diaMm(member.boundaryTieDiaMm),
                cranksPerBar = member.cranksPerBar,
                bends90PerBar = member.bends90PerBar,
                topExtraSides = member.topExtraSides,
                topBarCount = member.topBarCount,
                bottomBarCount = member.bottomBarCount,
                extraBarCount = member.extraBarCount,
                stirrupLegs = member.stirrupLegs,
                primaryBarCount = member.primaryBarCount,
                secondaryBarCount = member.secondaryBarCount,
                starterCount = member.starterCount,
                numSteps = member.numSteps,
                numLandings = member.numLandings,
                boundaryBarCount = member.boundaryBarCount,
            )
        }
    }
}

data class CqOfflineMaterialBreakdown(
    @SerializedName("net_wet_m3") val netWetM3: Double = 0.0,
    @SerializedName("gross_wet_m3") val grossWetM3: Double = 0.0,
    @SerializedName("dry_vol_m3") val dryVolM3: Double = 0.0,
    @SerializedName("gross_wet_cuft") val grossWetCuft: Double = 0.0,
    @SerializedName("gross_wet_brass") val grossWetBrass: Double = 0.0,
    @SerializedName("cement_m3") val cementM3: Double = 0.0,
    @SerializedName("cement_bags") val cementBags: Double = 0.0,
    @SerializedName("cement_kg") val cementKg: Double = 0.0,
    @SerializedName("sand_m3") val sandM3: Double = 0.0,
    @SerializedName("sand_kg") val sandKg: Double = 0.0,
    @SerializedName("sand_cuft") val sandCuft: Double = 0.0,
    @SerializedName("sand_brass") val sandBrass: Double = 0.0,
    @SerializedName("agg_total_m3") val aggTotalM3: Double = 0.0,
    @SerializedName("agg_20mm_m3") val agg20mmM3: Double = 0.0,
    @SerializedName("agg_10mm_m3") val agg10mmM3: Double = 0.0,
    @SerializedName("agg_kg") val aggKg: Double = 0.0,
    @SerializedName("agg_20mm_kg") val agg20mmKg: Double = 0.0,
    @SerializedName("agg_10mm_kg") val agg10mmKg: Double = 0.0,
) {
    fun toDomain(): MaterialBreakdown = MaterialBreakdown(
        netWetM3 = netWetM3,
        grossWetM3 = grossWetM3,
        dryVolM3 = dryVolM3,
        grossWetCuft = grossWetCuft,
        grossWetBrass = grossWetBrass,
        cementM3 = cementM3,
        cementBags = cementBags,
        cementKg = cementKg,
        sandM3 = sandM3,
        sandKg = sandKg,
        sandCuft = sandCuft,
        sandBrass = sandBrass,
        aggTotalM3 = aggTotalM3,
        agg20mmM3 = agg20mmM3,
        agg10mmM3 = agg10mmM3,
        aggKg = aggKg,
        agg20mmKg = agg20mmKg,
        agg10mmKg = agg10mmKg,
    )

    companion object {
        fun fromDomain(m: MaterialBreakdown): CqOfflineMaterialBreakdown = CqOfflineMaterialBreakdown(
            netWetM3 = m.netWetM3,
            grossWetM3 = m.grossWetM3,
            dryVolM3 = m.dryVolM3,
            grossWetCuft = m.grossWetCuft,
            grossWetBrass = m.grossWetBrass,
            cementM3 = m.cementM3,
            cementBags = m.cementBags,
            cementKg = m.cementKg,
            sandM3 = m.sandM3,
            sandKg = m.sandKg,
            sandCuft = m.sandCuft,
            sandBrass = m.sandBrass,
            aggTotalM3 = m.aggTotalM3,
            agg20mmM3 = m.agg20mmM3,
            agg10mmM3 = m.agg10mmM3,
            aggKg = m.aggKg,
            agg20mmKg = m.agg20mmKg,
            agg10mmKg = m.agg10mmKg,
        )
    }
}

data class CqOfflineBarSummary(
    @SerializedName("dia_mm") val diaMm: Int = 0,
    @SerializedName("total_length_m") val totalLengthM: Double = 0.0,
    @SerializedName("weight_kg") val weightKg: Double = 0.0,
    @SerializedName("bars_12m") val bars12m: Int = 0,
    @SerializedName("bundles") val bundles: Int = 0,
) {
    fun toDomain(): BarSummary = BarSummary(diaMm, totalLengthM, weightKg, bars12m, bundles)

    companion object {
        fun fromDomain(b: BarSummary): CqOfflineBarSummary =
            CqOfflineBarSummary(b.diaMm, b.totalLengthM, b.weightKg, b.bars12m, b.bundles)
    }
}

data class CqOfflineBbsLineItem(
    @SerializedName("mark") val mark: String = "",
    @SerializedName("dia_mm") val diaMm: Int = 0,
    @SerializedName("count") val count: Int = 0,
    @SerializedName("cut_length_m") val cutLengthM: Double = 0.0,
    @SerializedName("laps_per_bar") val lapsPerBar: Int = 0,
    @SerializedName("total_length_m") val totalLengthM: Double = 0.0,
    @SerializedName("weight_kg") val weightKg: Double = 0.0,
) {
    fun normalized(): CqOfflineBbsLineItem = copy(mark = safeStr(mark))

    fun toDomain(): BbsLineItem =
        BbsLineItem(safeStr(mark), diaMm, count, cutLengthM, lapsPerBar, totalLengthM, weightKg)

    companion object {
        fun fromDomain(line: BbsLineItem): CqOfflineBbsLineItem = CqOfflineBbsLineItem(
            line.mark,
            line.diaMm,
            line.count,
            line.cutLengthM,
            line.lapsPerBar,
            line.totalLengthM,
            line.weightKg,
        )
    }
}

typealias CqOfflineBbsLine = CqOfflineBbsLineItem

data class CqOfflineMemberResult(
    @SerializedName("id") val id: String = "",
    @SerializedName("net_wet_m3") val netWetM3: Double = 0.0,
    @SerializedName("steel_kg") val steelKg: Double = 0.0,
    @SerializedName("steel_intensity_kg_m3") val steelIntensityKgM3: Double = 0.0,
    @SerializedName("warnings") val warnings: List<String> = emptyList(),
    @SerializedName("bbs_lines") val bbsLines: List<CqOfflineBbsLineItem> = emptyList(),
) {
    fun normalized(): CqOfflineMemberResult = copy(
        id = safeStr(id),
        warnings = safeStringList(warnings),
        bbsLines = safeList<CqOfflineBbsLineItem>(bbsLines).map { it.normalized() },
    )

    fun toDomain(): MemberResult {
        val norm = normalized()
        return MemberResult(
            id = norm.id,
            netWetM3 = norm.netWetM3,
            steelKg = norm.steelKg,
            steelIntensityKgM3 = norm.steelIntensityKgM3,
            warnings = norm.warnings,
            bbsLines = norm.bbsLines.map { it.toDomain() },
        )
    }

    companion object {
        fun fromDomain(r: MemberResult): CqOfflineMemberResult = CqOfflineMemberResult(
            id = r.id,
            netWetM3 = r.netWetM3,
            steelKg = r.steelKg,
            steelIntensityKgM3 = r.steelIntensityKgM3,
            warnings = r.warnings,
            bbsLines = r.bbsLines.map { CqOfflineBbsLineItem.fromDomain(it) },
        )
    }
}

typealias CqOfflineMemberSummary = CqOfflineMemberResult

data class CqOfflineBoqSummary(
    @SerializedName("materials") val materials: CqOfflineMaterialBreakdown = CqOfflineMaterialBreakdown(),
    @SerializedName("total_net_steel_kg") val totalNetSteelKg: Double = 0.0,
    @SerializedName("total_binding_wire_kg") val totalBindingWireKg: Double = 0.0,
    @SerializedName("bar_summary") val barSummary: List<CqOfflineBarSummary> = emptyList(),
    @SerializedName("members") val members: List<CqOfflineMemberResult> = emptyList(),
    @SerializedName("warnings") val warnings: List<String> = emptyList(),
) {
    fun normalized(): CqOfflineBoqSummary = copy(
        materials = safeObj(materials) { CqOfflineMaterialBreakdown() },
        barSummary = safeList(barSummary),
        members = safeList<CqOfflineMemberResult>(members).map { it.normalized() },
        warnings = safeStringList(warnings),
    )

    fun toDomain(): BoqResult {
        val norm = normalized()
        return BoqResult(
            materials = norm.materials.toDomain(),
            totalNetSteelKg = norm.totalNetSteelKg,
            totalBindingWireKg = norm.totalBindingWireKg,
            barSummary = norm.barSummary.map { it.toDomain() },
            members = norm.members.map { it.toDomain() },
            warnings = norm.warnings,
        )
    }

    companion object {
        fun fromDomain(r: BoqResult): CqOfflineBoqSummary = CqOfflineBoqSummary(
            materials = CqOfflineMaterialBreakdown.fromDomain(r.materials),
            totalNetSteelKg = r.totalNetSteelKg,
            totalBindingWireKg = r.totalBindingWireKg,
            barSummary = r.barSummary.map { CqOfflineBarSummary.fromDomain(it) },
            members = r.members.map { CqOfflineMemberResult.fromDomain(it) },
            warnings = r.warnings,
        )
    }
}

data class CqOfflineBundle(
    @SerializedName("schema_version") val schemaVersion: String = CQOFFLINE_SCHEMA_VERSION,
    @SerializedName("job_id") val jobId: String = "",
    @SerializedName("source_snapshot_sha256") val sourceSnapshotSha256: String = "",
    @SerializedName("requires_web_resignoff") val requiresWebResignoff: Boolean = false,
    @SerializedName("signed_by") val signedBy: String = "",
    @SerializedName("signed_at") val signedAt: String = "",
    @SerializedName("project_meta") val projectMeta: Map<String, Any?> = emptyMap(),
    @SerializedName("mix_config") val mixConfig: CqOfflineMixConfig = CqOfflineMixConfig(),
    @SerializedName("members") val members: List<CqOfflineMember> = emptyList(),
    @SerializedName("boq_summary") val boqSummary: CqOfflineBoqSummary? = null,
) {
    fun normalized(): CqOfflineBundle = copy(
        schemaVersion = safeStr(schemaVersion),
        jobId = safeStr(jobId),
        sourceSnapshotSha256 = safeStr(sourceSnapshotSha256),
        signedBy = safeStr(signedBy),
        signedAt = safeStr(signedAt),
        projectMeta = safeMap(projectMeta),
        mixConfig = safeObj(mixConfig) { CqOfflineMixConfig() }.normalized(),
        members = safeList<CqOfflineMember>(members).map { it.normalized() },
        boqSummary = boqSummary?.normalized(),
    )
}

private fun safeStr(value: Any?, fallback: String = ""): String =
    (value as? String) ?: fallback

private inline fun <reified T : Any> safeObj(value: Any?, fallback: () -> T): T =
    (value as? T) ?: fallback()

private inline fun <reified T : Any> safeList(value: Any?): List<T> =
    (value as? List<*>)?.filterIsInstance<T>() ?: emptyList()

private fun safeStringList(value: Any?): List<String> {
    val raw = value as? List<*> ?: return emptyList()
    return raw.mapNotNull { it as? String }
}

private fun safeMap(value: Any?): Map<String, Any?> {
    val raw = value as? Map<*, *> ?: return emptyMap()
    return buildMap {
        for ((k, v) in raw) {
            if (k != null) put(k.toString(), v)
        }
    }
}

/** Snake_case Gson codec matching `backend/app/exporter.py` `.cqoffline.json` 1:1. */
object CqOfflineCodec {
    internal val gson: Gson = GsonBuilder().serializeNulls().create()
    private val mapType = object : TypeToken<Map<String, Any?>>() {}.type

    fun encode(bundle: CqOfflineBundle): String = gson.toJson(bundle)

    fun decode(json: String): CqOfflineBundle {
        val trimmed = json.trim()
        require(trimmed.isNotEmpty()) { "Empty .cqoffline.json payload." }
        val parsed = try {
            gson.fromJson(trimmed, CqOfflineBundle::class.java)
        } catch (exc: JsonSyntaxException) {
            throw IllegalArgumentException("Malformed .cqoffline.json: ${exc.message}", exc)
        } ?: throw IllegalArgumentException("Malformed .cqoffline.json: null object.")

        val bundle = parsed.normalized()
        require(bundle.schemaVersion.isNotBlank()) { "Missing schema_version in .cqoffline.json." }
        require(bundle.jobId.isNotBlank()) { "Missing job_id in .cqoffline.json." }
        return bundle
    }

    fun encodeMixConfig(config: MixConfig): String =
        gson.toJson(CqOfflineMixConfig.fromDomain(config))

    fun decodeMixConfig(json: String?): MixConfig {
        if (json.isNullOrBlank() || json.trim() == "{}") return MixConfig()
        val parsed = gson.fromJson(json, CqOfflineMixConfig::class.java) ?: return MixConfig()
        return parsed.normalized().toDomain()
    }

    fun encodeMember(member: MemberInput): String =
        gson.toJson(CqOfflineMember.fromDomain(member))

    fun decodeMember(json: String): MemberInput {
        val parsed = gson.fromJson(json, CqOfflineMember::class.java)
            ?: throw IllegalArgumentException("Malformed member JSON.")
        return parsed.normalized().toDomain()
    }

    fun encodeProjectMeta(meta: Map<String, Any?>): String = gson.toJson(meta)

    fun decodeProjectMeta(json: String?): Map<String, Any?> {
        if (json.isNullOrBlank()) return emptyMap()
        return safeMap(gson.fromJson<Map<String, Any?>>(json, mapType))
    }
}
