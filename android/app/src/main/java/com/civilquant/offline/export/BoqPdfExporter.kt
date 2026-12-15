package com.civilquant.offline.export

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import com.civilquant.offline.domain.BarSummary
import com.civilquant.offline.domain.MemberInput
import com.civilquant.offline.domain.MemberResult
import com.civilquant.offline.domain.MixConfig
import com.civilquant.offline.domain.VerifiedCalculationResult
import java.io.File
import java.io.FileOutputStream
import java.util.Locale

data class OfflineProjectRecord(
    val projectId: String,
    val jobId: String? = null,
    val name: String,
    val sourceSnapshotSha256: String? = null,
    val requiresWebResignoff: Boolean = false,
    val mixConfig: MixConfig = MixConfig(),
    val members: List<MemberInput> = emptyList(),
    val signedBy: String? = null,
    val updatedAtEpochMs: Long = 0L,
)

data class BoqPdfReportModel(
    val projectName: String,
    val jobId: String,
    val requiresWebResignoff: Boolean,
    val baselinePassed: Boolean,
    val mixLabel: String,
    val concreteGrade: String,
    val steelGrade: String,
    val materialRows: List<Pair<String, String>>,
    val barSummaryRows: List<BarSummary>,
    val memberRows: List<MemberResult>,
    val warnings: List<String>,
)

interface PdfCanvasBackend {
    fun writeA4Pdf(model: BoqPdfReportModel, outputFile: File): File
}

/**
 * Multi-page A4 (595 x 842 pt) Android [PdfDocument] backend rendering procurement BOQ,
 * 12m commercial rebar bundle BBS, member summaries, and audit warnings.
 */
class AndroidPdfDocumentBackend : PdfCanvasBackend {

    private class PageCursor(
        private val document: PdfDocument,
        private val model: BoqPdfReportModel,
    ) {
        var pageNumber: Int = 1
            private set
        var page: PdfDocument.Page = startNewPage(pageNumber)
            private set
        val canvas: Canvas
            get() = page.canvas
        var y: Float = MARGIN_TOP

        private fun startNewPage(num: Int): PdfDocument.Page {
            val info = PdfDocument.PageInfo.Builder(PAGE_WIDTH, PAGE_HEIGHT, num).create()
            return document.startPage(info)
        }

        fun ensureSpace(neededPt: Float, headerPaint: Paint, dividerPaint: Paint) {
            if (y + neededPt <= MAX_Y) return
            drawFooter(headerPaint)
            document.finishPage(page)
            pageNumber += 1
            page = startNewPage(pageNumber)
            y = MARGIN_TOP
            canvas.drawText(
                "CivilQuant BOQ — ${fitText(model.projectName, 44)} (cont.)",
                MARGIN_LEFT,
                y,
                headerPaint,
            )
            y += 10f
            canvas.drawLine(MARGIN_LEFT, y, MARGIN_RIGHT, y, dividerPaint)
            y += 16f
        }

        fun finishAll(footerPaint: Paint) {
            drawFooter(footerPaint)
            document.finishPage(page)
        }

        private fun drawFooter(paint: Paint) {
            canvas.drawText(
                "Page $pageNumber | Job: ${fitText(model.jobId, 28)} | IS-456 / IS-2502 / IS-1200",
                MARGIN_LEFT,
                PAGE_HEIGHT - 22f,
                paint,
            )
        }
    }

    override fun writeA4Pdf(model: BoqPdfReportModel, outputFile: File): File {
        outputFile.parentFile?.mkdirs()
        val document = PdfDocument()

        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(15, 23, 42)
            textSize = 15f
            typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
        }
        val sectionPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(15, 23, 42)
            textSize = 11f
            typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
        }
        val tableHeaderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(30, 41, 59)
            textSize = 9f
            typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
        }
        val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(30, 41, 59)
            textSize = 9f
            typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.NORMAL)
        }
        val monoPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(15, 23, 42)
            textSize = 8.5f
            typeface = Typeface.MONOSPACE
        }
        val mutedPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(100, 116, 139)
            textSize = 8f
            typeface = Typeface.SANS_SERIF
        }
        val warnPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(180, 83, 9)
            textSize = 8.5f
            typeface = Typeface.SANS_SERIF
        }
        val dividerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(203, 213, 225)
            strokeWidth = 0.8f
        }

        try {
            val cursor = PageCursor(document, model)

            // Title & Project Metadata
            cursor.canvas.drawText("CivilQuant Commercial BOQ & Bar Bending Schedule", MARGIN_LEFT, cursor.y, titlePaint)
            cursor.y += 16f
            cursor.canvas.drawText(
                "Project: ${fitText(model.projectName, 48)}   |   Job ID: ${fitText(model.jobId, 24)}",
                MARGIN_LEFT,
                cursor.y,
                bodyPaint,
            )
            cursor.y += 13f
            cursor.canvas.drawText(
                "Mix: ${fitText(model.mixLabel, 44)}   |   Concrete: ${model.concreteGrade}   |   Steel: ${model.steelGrade}",
                MARGIN_LEFT,
                cursor.y,
                bodyPaint,
            )
            cursor.y += 13f
            val signoffLabel = if (model.requiresWebResignoff) "REQUIRES WEB RE-SIGNOFF" else "VERIFIED SIGN-OFF"
            val baselineLabel = if (model.baselinePassed) "STAGE 4C PASSED" else "STAGE 4C BLOCKED"
            cursor.canvas.drawText(
                "Audit Status: $signoffLabel   |   Baseline: $baselineLabel",
                MARGIN_LEFT,
                cursor.y,
                tableHeaderPaint,
            )
            cursor.y += 8f
            cursor.canvas.drawLine(MARGIN_LEFT, cursor.y, MARGIN_RIGHT, cursor.y, dividerPaint)
            cursor.y += 18f

            // Section 1: Concrete & Material Procurement
            cursor.ensureSpace(40f, mutedPaint, dividerPaint)
            cursor.canvas.drawText("1. Concrete & Steel Procurement Summary", MARGIN_LEFT, cursor.y, sectionPaint)
            cursor.y += 14f
            for ((label, value) in model.materialRows) {
                cursor.ensureSpace(16f, mutedPaint, dividerPaint)
                cursor.canvas.drawText(fitText(label, 34), MARGIN_LEFT, cursor.y, bodyPaint)
                cursor.canvas.drawText(fitText(value, 54), 215f, cursor.y, monoPaint)
                cursor.y += 13f
            }
            cursor.y += 10f

            // Section 2: 12m Bar & Commercial Bundle BBS Summary
            cursor.ensureSpace(44f, mutedPaint, dividerPaint)
            cursor.canvas.drawText("2. Reinforcement Summary (12m Standard Bars & 50kg/100kg Bundles)", MARGIN_LEFT, cursor.y, sectionPaint)
            cursor.y += 14f
            cursor.canvas.drawText("Dia (mm)", MARGIN_LEFT, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("Total Length (m)", 130f, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("Weight (kg)", 255f, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("12m Bars", 365f, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("Bundles", 460f, cursor.y, tableHeaderPaint)
            cursor.y += 5f
            cursor.canvas.drawLine(MARGIN_LEFT, cursor.y, MARGIN_RIGHT, cursor.y, dividerPaint)
            cursor.y += 12f

            if (model.barSummaryRows.isEmpty()) {
                cursor.canvas.drawText("No reinforcement bars computed.", MARGIN_LEFT, cursor.y, mutedPaint)
                cursor.y += 14f
            } else {
                for (bar in model.barSummaryRows) {
                    cursor.ensureSpace(16f, mutedPaint, dividerPaint)
                    cursor.canvas.drawText("${bar.diaMm} mm", MARGIN_LEFT, cursor.y, monoPaint)
                    cursor.canvas.drawText(fmt2(bar.totalLengthM), 130f, cursor.y, monoPaint)
                    cursor.canvas.drawText(fmt2(bar.weightKg), 255f, cursor.y, monoPaint)
                    cursor.canvas.drawText("${bar.bars12m}", 365f, cursor.y, monoPaint)
                    cursor.canvas.drawText("${bar.bundles}", 460f, cursor.y, monoPaint)
                    cursor.y += 13f
                }
            }
            cursor.y += 10f

            // Section 3: Member Summary
            cursor.ensureSpace(44f, mutedPaint, dividerPaint)
            cursor.canvas.drawText("3. Structural Member Breakdown", MARGIN_LEFT, cursor.y, sectionPaint)
            cursor.y += 14f
            cursor.canvas.drawText("Member ID", MARGIN_LEFT, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("Net Wet (m3)", 210f, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("Steel (kg)", 330f, cursor.y, tableHeaderPaint)
            cursor.canvas.drawText("Intensity (kg/m3)", 435f, cursor.y, tableHeaderPaint)
            cursor.y += 5f
            cursor.canvas.drawLine(MARGIN_LEFT, cursor.y, MARGIN_RIGHT, cursor.y, dividerPaint)
            cursor.y += 12f

            renderMemberRows(
                memberRows = model.memberRows,
                ensureSpace = { needed -> cursor.ensureSpace(needed, mutedPaint, dividerPaint) },
                drawMono = { text, x -> cursor.canvas.drawText(text, x, cursor.y, monoPaint) },
                drawMuted = { text, x -> cursor.canvas.drawText(text, x, cursor.y, mutedPaint) },
                advanceY = { dy -> cursor.y += dy },
            )
            cursor.y += 10f

            // Section 4: Warnings & Audit Notes
            if (model.warnings.isNotEmpty()) {
                cursor.ensureSpace(34f, mutedPaint, dividerPaint)
                cursor.canvas.drawText("4. Engineering Warnings & Audit Notes", MARGIN_LEFT, cursor.y, sectionPaint)
                cursor.y += 14f
                for (warning in model.warnings) {
                    cursor.ensureSpace(16f, mutedPaint, dividerPaint)
                    cursor.canvas.drawText("• ${fitText(warning, 86)}", MARGIN_LEFT, cursor.y, warnPaint)
                    cursor.y += 13f
                }
            }

            cursor.finishAll(mutedPaint)
            FileOutputStream(outputFile).use { out ->
                document.writeTo(out)
                out.flush()
            }
            return outputFile
        } finally {
            document.close()
        }
    }

    companion object {
        const val PAGE_WIDTH: Int = 595
        const val PAGE_HEIGHT: Int = 842
        const val MARGIN_LEFT: Float = 36f
        const val MARGIN_RIGHT: Float = 559f
        const val MARGIN_TOP: Float = 42f
        const val MAX_Y: Float = 800f

        internal fun renderMemberRows(
            memberRows: List<MemberResult>,
            ensureSpace: (Float) -> Unit,
            drawMono: (text: String, x: Float) -> Unit,
            drawMuted: (text: String, x: Float) -> Unit,
            advanceY: (Float) -> Unit,
        ) {
            if (memberRows.isEmpty()) {
                drawMuted("No members recorded.", MARGIN_LEFT)
                advanceY(14f)
            } else {
                for (member in memberRows) {
                    ensureSpace(16f)
                    drawMono(fitText(member.id, 28), MARGIN_LEFT)
                    drawMono(fmt4(member.netWetM3), 210f)
                    drawMono(fmt2(member.steelKg), 330f)
                    drawMono(fmt2(member.steelIntensityKgM3), 435f)
                    advanceY(13f)
                }
            }
        }

        private fun fitText(text: String, maxChars: Int): String =
            if (text.length <= maxChars) text else text.take(maxChars - 1) + "…"

        private fun fmt2(v: Double): String = String.format(Locale.US, "%.2f", v)
        private fun fmt4(v: Double): String = String.format(Locale.US, "%.4f", v)
    }
}

/**
 * Builds deterministic procurement BOQ/BBS report models from [VerifiedCalculationResult]
 * and writes A4 PDF files via an injectable [PdfCanvasBackend].
 */
class BoqPdfExporter(
    private val backend: PdfCanvasBackend = AndroidPdfDocumentBackend(),
) {

    fun buildReportModel(
        project: OfflineProjectRecord,
        calcResult: VerifiedCalculationResult,
    ): BoqPdfReportModel {
        val boq = calcResult.boqResult
        val mat = boq.materials
        val mix = project.mixConfig
        val concreteGrade = mix.concreteGrade.trim().ifEmpty { "M20" }
        val steelGrade = mix.steelGrade.trim().ifEmpty { "Fe415" }
        val requiresResignoff = project.requiresWebResignoff || !calcResult.signoff.isValid

        val mixBase = when (mix.mode.trim().lowercase()) {
            "design" -> "Design Mix (${fmt2(mix.cementKgPerM3 ?: 0.0)} kg/m3, FA ${fmt2(mix.fineAggFraction)})"
            "custom" -> "Custom Mix (${fmt2(mix.bagsPerM3 ?: 0.0)} bags/m3, 1:${fmtTrim(mix.fineAggRatio)}:${fmtTrim(mix.coarseAggRatio)})"
            else -> "Nominal $concreteGrade (1:${fmtTrim(mix.fineAggRatio)}:${fmtTrim(mix.coarseAggRatio)})"
        }
        val mixLabel = if (mix.wastagePercent > 0.0) {
            "$mixBase + ${fmtTrim(mix.wastagePercent)}% wastage"
        } else {
            mixBase
        }

        val materialRows = listOf(
            "Gross Concrete" to "${fmt4(mat.grossWetM3)} m3 (${fmt4(mat.grossWetCuft)} cu.ft | ${fmt4(mat.grossWetBrass)} brass)",
            "Net Wet Concrete" to "${fmt4(mat.netWetM3)} m3 (Dry: ${fmt4(mat.dryVolM3)} m3)",
            "Cement" to "${fmt2(mat.cementBags)} bags (${fmt2(mat.cementKg)} kg | ${fmt4(mat.cementM3)} m3)",
            "Sand (Fine Agg)" to "${fmt4(mat.sandM3)} m3 (${fmt2(mat.sandKg)} kg | ${fmt4(mat.sandBrass)} brass)",
            "20mm Aggregate" to "${fmt4(mat.agg20mmM3)} m3 (${fmt2(mat.agg20mmKg)} kg)",
            "10mm Aggregate" to "${fmt4(mat.agg10mmM3)} m3 (${fmt2(mat.agg10mmKg)} kg)",
            "Total Steel" to "${fmt2(boq.totalNetSteelKg)} kg",
            "Binding Wire" to "${fmt2(boq.totalBindingWireKg)} kg",
        )

        val warnings = buildList {
            for (w in boq.warnings) {
                if (w.isNotBlank() && !contains(w)) add(w)
            }
            for (v in calcResult.report.violations) {
                val msg = "${v.code}: ${v.message}".trim()
                if (!contains(msg)) add(msg)
            }
            if (requiresResignoff) {
                val reason = calcResult.signoff.invalidatedReason ?: "ANDROID_OFFLINE_EDIT"
                add("REQUIRES_WEB_RESIGNOFF: $reason")
            }
        }

        return BoqPdfReportModel(
            projectName = project.name.trim().ifEmpty { "Untitled Project" },
            jobId = project.jobId?.trim()?.ifEmpty { null } ?: project.projectId,
            requiresWebResignoff = requiresResignoff,
            baselinePassed = calcResult.report.passed,
            mixLabel = mixLabel,
            concreteGrade = concreteGrade,
            steelGrade = steelGrade,
            materialRows = materialRows,
            barSummaryRows = boq.barSummary,
            memberRows = boq.members,
            warnings = warnings,
        )
    }

    fun exportToFile(model: BoqPdfReportModel, outputFile: File): File =
        backend.writeA4Pdf(model, outputFile)

    companion object {
        private fun fmt2(v: Double): String = String.format(Locale.US, "%.2f", v)
        private fun fmt4(v: Double): String = String.format(Locale.US, "%.4f", v)
        private fun fmtTrim(v: Double): String =
            if (v == v.toLong().toDouble()) v.toLong().toString() else String.format(Locale.US, "%.2f", v)
    }
}
