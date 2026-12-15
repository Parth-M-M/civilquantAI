package com.civilquant.offline.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CloudDownload
import androidx.compose.material.icons.filled.CloudUpload
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.PictureAsPdf
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.SaveAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.civilquant.offline.data.remote.GcsSyncConfig
import com.civilquant.offline.domain.AppMode
import com.civilquant.offline.domain.BoqUiState
import com.civilquant.offline.domain.MixConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Locale

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ResultsScreen(
    uiState: BoqUiState,
    // Online callbacks
    onCalculateRemoteJob: (MixConfig?, String?) -> Unit,
    onDownloadRemoteArtifact: suspend (String) -> Result<ByteArray>,
    onSyncRemoteGcs: (String) -> Unit,
    onSaveRemoteToOffline: (String) -> Unit,
    // Offline callbacks
    onExportOfflinePdf: suspend (File) -> Result<File>,
    onExportOfflineBundleJson: suspend () -> String,
    onPushOfflineGcs: (GcsSyncConfig) -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val statusColors = LocalCivilQuantColors.current

    var localMessage by remember { mutableStateOf<String?>(null) }
    var isLocalError by remember { mutableStateOf(false) }
    var pendingArtifact by rememberSaveable { mutableStateOf<String?>(null) }

    val remoteExportLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("*/*"),
    ) { uri: Uri? ->
        val artifact = pendingArtifact ?: return@rememberLauncherForActivityResult
        pendingArtifact = null
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            val res = onDownloadRemoteArtifact(artifact)
            res.onSuccess { bytes ->
                writeBytesToUri(context, uri, bytes)
                    .onSuccess {
                        isLocalError = false
                        localMessage = "Saved $artifact (${bytes.size} bytes)."
                    }.onFailure { err ->
                        isLocalError = true
                        localMessage = err.message ?: "Failed to write $artifact."
                    }
            }.onFailure { err ->
                isLocalError = true
                localMessage = err.message ?: "Failed to download $artifact."
            }
        }
    }

    val offlinePdfLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("application/pdf"),
    ) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            val tempFile = File(context.cacheDir, "civilquant_offline_export.pdf")
            try {
                val res = onExportOfflinePdf(tempFile)
                res.onSuccess { file ->
                    val writeRes = withContext(Dispatchers.IO) {
                        val bytes = file.readBytes()
                        writeBytesToUriInternal(context, uri, bytes)
                    }
                    writeRes.onSuccess {
                        isLocalError = false
                        localMessage = "Saved A4 BOQ PDF."
                    }.onFailure { err ->
                        isLocalError = true
                        localMessage = err.message ?: "Failed to write A4 BOQ PDF."
                    }
                }.onFailure { err ->
                    isLocalError = true
                    localMessage = err.message ?: "PDF export failed."
                }
            } finally {
                withContext(NonCancellable + Dispatchers.IO) {
                    tempFile.delete()
                }
            }
        }
    }

    val offlineJsonLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("application/json"),
    ) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            try {
                val json = onExportOfflineBundleJson()
                writeBytesToUri(context, uri, json.toByteArray(Charsets.UTF_8))
                    .onSuccess {
                        isLocalError = false
                        localMessage = "Exported .cqoffline.json bundle."
                    }.onFailure { err ->
                        isLocalError = true
                        localMessage = err.message ?: "Failed to write .cqoffline.json."
                    }
            } catch (exc: Exception) {
                isLocalError = true
                localMessage = exc.message ?: "Failed to export .cqoffline.json."
            }
        }
    }

    if (uiState.appMode == AppMode.ONLINE) {
        val detail = uiState.activeRemoteJob
        if (detail == null) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(24.dp),
                contentAlignment = Alignment.Center,
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text("No Online Job Selected", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Button(onClick = onGoToUploadTab) { Text("Select Job on Upload Tab") }
                }
            }
            return
        }

        var mixMode by remember(detail.job.id) { mutableStateOf("nominal_m20") }
        var concreteGrade by remember(detail.job.id) { mutableStateOf("M20") }
        var steelGrade by remember(detail.job.id) { mutableStateOf("Fe500") }
        var wastage by remember(detail.job.id) { mutableStateOf("0") }
        var cementKgStr by remember(detail.job.id) { mutableStateOf("380") }
        var bagsStr by remember(detail.job.id) { mutableStateOf("6.5") }
        var projectName by remember(detail.job.id) { mutableStateOf("CivilQuant Project ${detail.job.id}") }

        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (localMessage != null) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = if (isLocalError) statusColors.errorContainer else MaterialTheme.colorScheme.primaryContainer,
                        ),
                    ) {
                        Text(
                            text = localMessage!!,
                            color = if (isLocalError) statusColors.error else MaterialTheme.colorScheme.onPrimaryContainer,
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.padding(10.dp),
                        )
                    }
                }
            }

            // Stage 4 Calculate Card
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = "Stage 4 Deterministic BOQ & BBS Calculate",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                        OutlinedTextField(
                            value = projectName,
                            onValueChange = { projectName = it },
                            label = { Text("Report Project Title") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("nominal_m20" to "Nominal M20", "design" to "Design", "custom" to "Custom")
                                .forEach { (m, lbl) ->
                                    FilterChip(
                                        selected = mixMode == m,
                                        onClick = { mixMode = m },
                                        label = { Text(lbl) },
                                    )
                                }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedTextField(
                                value = concreteGrade,
                                onValueChange = { concreteGrade = it },
                                label = { Text("Concrete") },
                                singleLine = true,
                                modifier = Modifier.weight(1f),
                            )
                            OutlinedTextField(
                                value = steelGrade,
                                onValueChange = { steelGrade = it },
                                label = { Text("Steel") },
                                singleLine = true,
                                modifier = Modifier.weight(1f),
                            )
                            OutlinedTextField(
                                value = wastage,
                                onValueChange = { wastage = it },
                                label = { Text("Wastage %") },
                                singleLine = true,
                                modifier = Modifier.weight(1f),
                            )
                        }
                        if (mixMode == "design") {
                            OutlinedTextField(
                                value = cementKgStr,
                                onValueChange = { cementKgStr = it },
                                label = { Text("Cement (kg/m3)") },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        } else if (mixMode == "custom") {
                            OutlinedTextField(
                                value = bagsStr,
                                onValueChange = { bagsStr = it },
                                label = { Text("Cement Bags per m3") },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                        Button(
                            onClick = {
                                onCalculateRemoteJob(
                                    MixConfig(
                                        mode = mixMode,
                                        concreteGrade = concreteGrade.ifBlank { "M20" },
                                        steelGrade = steelGrade.ifBlank { "Fe500" },
                                        wastagePercent = wastage.toDoubleOrNull() ?: 0.0,
                                        cementKgPerM3 = if (mixMode == "design") cementKgStr.toDoubleOrNull() ?: 380.0 else null,
                                        bagsPerM3 = if (mixMode == "custom") bagsStr.toDoubleOrNull() ?: 6.5 else null,
                                    ),
                                    projectName.trim().ifBlank { null },
                                )
                            },
                            enabled = !uiState.isBusy,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(Icons.Default.PlayArrow, contentDescription = null)
                            Spacer(Modifier.padding(horizontal = 3.dp))
                            Text("Calculate Stage 4 BOQ")
                        }
                    }
                }
            }

            // Stage 5 Exports & GCS Sync
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(
                        1.dp,
                        if (detail.stage5Unlocked) statusColors.ok else statusColors.warn,
                    ),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = if (detail.stage5Unlocked) "Stage 5 Exports Unlocked" else "Stage 5 Exports (Requires Passed Sign-Off + Stage 4C)",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                            color = if (detail.stage5Unlocked) statusColors.ok else statusColors.warn,
                        )
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            listOf(
                                "boq_pdf" to "${detail.job.id}_boq.pdf",
                                "boq_csv" to "${detail.job.id}_boq.csv",
                                "bbs_csv" to "${detail.job.id}_bbs.csv",
                                "takeoff_csv" to "${detail.job.id}_takeoff.csv",
                                "cqoffline_json" to "${detail.job.id}.cqoffline.json",
                            ).forEach { (artifact, suggestedName) ->
                                OutlinedButton(
                                    onClick = {
                                        pendingArtifact = artifact
                                        remoteExportLauncher.launch(suggestedName)
                                    },
                                    enabled = !uiState.isBusy && detail.stage5Unlocked,
                                ) {
                                    Icon(Icons.Default.Download, contentDescription = null)
                                    Spacer(Modifier.padding(horizontal = 2.dp))
                                    Text(artifact)
                                }
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(
                                onClick = { onSyncRemoteGcs("push") },
                                enabled = !uiState.isBusy && detail.stage5Unlocked,
                                modifier = Modifier.weight(1f),
                            ) {
                                Icon(Icons.Default.CloudUpload, contentDescription = null)
                                Text("Push GCS")
                            }
                            OutlinedButton(
                                onClick = { onSyncRemoteGcs("pull") },
                                enabled = !uiState.isBusy,
                                modifier = Modifier.weight(1f),
                            ) {
                                Icon(Icons.Default.CloudDownload, contentDescription = null)
                                Text("Pull GCS")
                            }
                        }
                        Button(
                            onClick = { onSaveRemoteToOffline(detail.job.id) },
                            enabled = !uiState.isBusy,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(Icons.Default.SaveAlt, contentDescription = null)
                            Spacer(Modifier.padding(horizontal = 4.dp))
                            Text("Save to Offline Mode")
                        }
                    }
                }
            }

            // Stage 4D Advisory Memo
            val advisory = uiState.remoteAdvisoryMd ?: detail.advisoryMarkdown
            if (!advisory.isNullOrBlank()) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                    ) {
                        Column(
                            modifier = Modifier.padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Text(
                                text = "Stage 4D Advisory Memo",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                            )
                            Text(text = advisory, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }

            // BOQ Summary Map
            val boqSummary = uiState.remoteCalcResult?.boqResult ?: detail.boqSummary
            if (!boqSummary.isNullOrEmpty()) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                    ) {
                        Column(
                            modifier = Modifier.padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Text(
                                text = "Server BOQ Result",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                            )
                            boqSummary.entries.take(24).forEach { (k, v) ->
                                Text(
                                    text = "$k: $v",
                                    style = MaterialTheme.typography.labelSmall,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                        }
                    }
                }
            }

            item { Spacer(Modifier.height(16.dp)) }
        }
    } else {
        // OFFLINE BOQ RESULTS & EXPORTS
        val active = uiState.activeProject
        val calc = uiState.calculationResult
        val reportModel = uiState.lastReportModel
        var showPushGcsDialog by remember { mutableStateOf(false) }

        if (active == null || calc == null || reportModel == null) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(24.dp),
                contentAlignment = Alignment.Center,
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text("No Offline BOQ Computed", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Button(onClick = onGoToUploadTab) { Text("Select Offline Project") }
                }
            }
            return
        }

        val stage5Allowed = calc.report.passed && calc.report.stage5Unlocked && !active.requiresWebResignoff

        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (localMessage != null) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = if (isLocalError) statusColors.errorContainer else MaterialTheme.colorScheme.primaryContainer,
                        ),
                    ) {
                        Text(
                            text = localMessage!!,
                            color = if (isLocalError) statusColors.error else MaterialTheme.colorScheme.onPrimaryContainer,
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.padding(10.dp),
                        )
                    }
                }
            }

            // Export Actions Card
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = "${reportModel.projectName} • Offline BOQ & Export",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = "${reportModel.mixLabel} • Concrete ${reportModel.concreteGrade} • Steel ${reportModel.steelGrade}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        if (!stage5Allowed) {
                            Text(
                                text = "A4 PDF export is gated until Stage 4C bounds pass and web re-sign-off is valid (check Audit tab). You can still export or push .cqoffline.json.",
                                style = MaterialTheme.typography.bodySmall,
                                color = statusColors.warn,
                            )
                        }
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Button(
                                onClick = { offlinePdfLauncher.launch("${active.projectId}_boq.pdf") },
                                enabled = !uiState.isBusy && stage5Allowed,
                            ) {
                                Icon(Icons.Default.PictureAsPdf, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("Export A4 PDF")
                            }
                            OutlinedButton(
                                onClick = { offlineJsonLauncher.launch("${active.projectId}.cqoffline.json") },
                                enabled = !uiState.isBusy,
                            ) {
                                Icon(Icons.Default.Download, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("Export .cqoffline.json")
                            }
                            OutlinedButton(
                                onClick = { showPushGcsDialog = true },
                                enabled = !uiState.isBusy,
                            ) {
                                Icon(Icons.Default.CloudUpload, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("Push GCS")
                            }
                        }
                    }
                }
            }

            // Materials Table
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            text = "1. Concrete & Material Procurement",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                        )
                        reportModel.materialRows.forEach { (label, value) ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text(label, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(0.38f))
                                Text(
                                    value,
                                    style = MaterialTheme.typography.labelSmall,
                                    fontFamily = FontFamily.Monospace,
                                    modifier = Modifier.weight(0.62f),
                                )
                            }
                            HorizontalDivider(alpha = 0.25f)
                        }
                    }
                }
            }

            // 12m Rebar Bundle Table
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            text = "2. 12m Rebar & Commercial Bundles",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                        )
                        Row(modifier = Modifier.fillMaxWidth()) {
                            Text("Dia", style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold, modifier = Modifier.weight(0.18f))
                            Text("Len(m)", style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold, modifier = Modifier.weight(0.24f))
                            Text("Wt(kg)", style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold, modifier = Modifier.weight(0.24f))
                            Text("12m", style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold, modifier = Modifier.weight(0.16f))
                            Text("Bdl", style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold, modifier = Modifier.weight(0.18f))
                        }
                        if (reportModel.barSummaryRows.isEmpty()) {
                            Text("No rebar computed.", style = MaterialTheme.typography.bodySmall)
                        } else {
                            reportModel.barSummaryRows.forEach { bar ->
                                Row(modifier = Modifier.fillMaxWidth()) {
                                    Text("${bar.diaMm}mm", style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(0.18f))
                                    Text(String.format(Locale.US, "%.1f", bar.totalLengthM), style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(0.24f))
                                    Text(String.format(Locale.US, "%.1f", bar.weightKg), style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(0.24f))
                                    Text("${bar.bars12m}", style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(0.16f))
                                    Text("${bar.bundles}", style = MaterialTheme.typography.labelSmall, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(0.18f))
                                }
                            }
                        }
                    }
                }
            }

            // Member Breakdown
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            text = "3. Member Breakdown (${reportModel.memberRows.size})",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                        )
                        reportModel.memberRows.forEach { m ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text(m.id, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold)
                                Text(
                                    String.format(Locale.US, "%.3f m3 • %.1f kg (%.1f kg/m3)", m.netWetM3, m.steelKg, m.steelIntensityKgM3),
                                    style = MaterialTheme.typography.labelSmall,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                        }
                    }
                }
            }

            if (uiState.syncHistory.isNotEmpty()) {
                item {
                    Text(
                        text = "GCS Sync History (${uiState.syncHistory.size})",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                    )
                }
                items(uiState.syncHistory, key = { it.id }) { h ->
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
                        Column(modifier = Modifier.padding(10.dp)) {
                            Text("${h.direction.uppercase()} • ${h.status.uppercase()} • ${h.objectUri}", style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold)
                            if (h.message.isNotBlank()) {
                                Text(h.message, style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }

            item { Spacer(Modifier.height(16.dp)) }
        }

        if (showPushGcsDialog) {
            PushGcsDialog(
                defaultBucket = uiState.gcsConfig?.bucketName.orEmpty(),
                defaultPrefix = uiState.gcsConfig?.prefix.orEmpty(),
                onDismiss = { showPushGcsDialog = false },
                onPush = { cfg ->
                    onPushOfflineGcs(cfg)
                    showPushGcsDialog = false
                },
            )
        }
    }
}

@Composable
private fun HorizontalDivider(alpha: Float) {
    HorizontalDivider(color = MaterialTheme.colorScheme.outline.copy(alpha = alpha))
}

@Composable
private fun PushGcsDialog(
    defaultBucket: String,
    defaultPrefix: String,
    onDismiss: () -> Unit,
    onPush: (GcsSyncConfig) -> Unit,
) {
    var bucket by remember { mutableStateOf(defaultBucket) }
    var prefix by remember { mutableStateOf(defaultPrefix) }
    var token by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Push .cqoffline.json to GCS") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = bucket, onValueChange = { bucket = it }, label = { Text("GCS Bucket") }, singleLine = true)
                OutlinedTextField(value = prefix, onValueChange = { prefix = it }, label = { Text("Prefix (optional)") }, singleLine = true)
                OutlinedTextField(value = token, onValueChange = { token = it }, label = { Text("OAuth Access Token") }, singleLine = true)
            }
        },
        confirmButton = {
            Button(
                onClick = { onPush(GcsSyncConfig(bucket, prefix, token)) },
                enabled = bucket.isNotBlank() && token.isNotBlank(),
            ) {
                Text("Push")
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

private suspend fun writeBytesToUri(
    context: android.content.Context,
    uri: Uri,
    bytes: ByteArray,
): Result<Unit> = withContext(Dispatchers.IO) {
    writeBytesToUriInternal(context, uri, bytes)
}

private fun writeBytesToUriInternal(
    context: android.content.Context,
    uri: Uri,
    bytes: ByteArray,
): Result<Unit> = try {
    val stream = context.contentResolver.openOutputStream(uri)
        ?: return Result.failure(IllegalStateException("Unable to open output stream for selected destination."))
    stream.use { out ->
        out.write(bytes)
        out.flush()
    }
    Result.success(Unit)
} catch (exc: Exception) {
    Result.failure(exc)
}
