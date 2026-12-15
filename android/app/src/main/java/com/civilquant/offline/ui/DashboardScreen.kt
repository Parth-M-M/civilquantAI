package com.civilquant.offline.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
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
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.DoneAll
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.civilquant.offline.data.remote.Stage3RowDto
import com.civilquant.offline.domain.AppMode
import com.civilquant.offline.domain.BoqUiState
import com.civilquant.offline.domain.MemberInput
import com.civilquant.offline.domain.MixConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.roundToInt

private val ELEMENT_TYPES = listOf("SLAB", "BEAM", "COLUMN", "FOOTING", "STAIRCASE", "SHEAR_WALL")

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun DashboardScreen(
    uiState: BoqUiState,
    // Online callbacks
    onSelectRemoteRow: (String) -> Unit,
    onLoadRowCropPng: (rowId: String, zoom: Int) -> Unit,
    onLoadPageImagePng: (sourceFile: String?, pageNumber: Int) -> Unit,
    onEditRemoteRow: (rowId: String, updates: Map<String, Any?>) -> Unit,
    onAcceptAiPatch: (rowId: String, fieldName: String) -> Unit,
    onRevertAiPatch: (rowId: String, fieldName: String) -> Unit,
    onAddRemoteRow: (Map<String, Any?>) -> Unit,
    onSplitRemoteRow: (rowId: String, specs: List<Map<String, Any?>>) -> Unit,
    onExcludeRemoteRow: (rowId: String, reason: String) -> Unit,
    onApproveRemoteRow: (rowId: String, ackFlag: Boolean) -> Unit,
    onBulkApproveRemoteRows: () -> Unit,
    // Offline callbacks
    onUpdateMixConfig: (MixConfig) -> Unit,
    onSaveMember: (MemberInput) -> Unit,
    onDeleteMember: (String) -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    if (uiState.appMode == AppMode.ONLINE) {
        OnlineStage3Inspector(
            uiState = uiState,
            onSelectRemoteRow = onSelectRemoteRow,
            onLoadRowCropPng = onLoadRowCropPng,
            onLoadPageImagePng = onLoadPageImagePng,
            onEditRemoteRow = onEditRemoteRow,
            onAcceptAiPatch = onAcceptAiPatch,
            onRevertAiPatch = onRevertAiPatch,
            onAddRemoteRow = onAddRemoteRow,
            onSplitRemoteRow = onSplitRemoteRow,
            onExcludeRemoteRow = onExcludeRemoteRow,
            onApproveRemoteRow = onApproveRemoteRow,
            onBulkApproveRemoteRows = onBulkApproveRemoteRows,
            onGoToUploadTab = onGoToUploadTab,
        )
    } else {
        OfflineWorkspaceDashboard(
            uiState = uiState,
            onUpdateMixConfig = onUpdateMixConfig,
            onSaveMember = onSaveMember,
            onDeleteMember = onDeleteMember,
            onGoToUploadTab = onGoToUploadTab,
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun OnlineStage3Inspector(
    uiState: BoqUiState,
    onSelectRemoteRow: (String) -> Unit,
    onLoadRowCropPng: (String, Int) -> Unit,
    onLoadPageImagePng: (String?, Int) -> Unit,
    onEditRemoteRow: (String, Map<String, Any?>) -> Unit,
    onAcceptAiPatch: (String, String) -> Unit,
    onRevertAiPatch: (String, String) -> Unit,
    onAddRemoteRow: (Map<String, Any?>) -> Unit,
    onSplitRemoteRow: (String, List<Map<String, Any?>>) -> Unit,
    onExcludeRemoteRow: (String, String) -> Unit,
    onApproveRemoteRow: (String, Boolean) -> Unit,
    onBulkApproveRemoteRows: () -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    val activeJob = uiState.activeRemoteJob
    val statusColors = LocalCivilQuantColors.current

    if (activeJob == null) {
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
                Text(
                    "Upload drawings or open a server job on the Upload tab to inspect Stage 3 rows.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Button(onClick = onGoToUploadTab) { Text("Go to Upload Tab") }
            }
        }
        return
    }

    val rows = uiState.remoteRows
    val selectedRow = rows.firstOrNull { it.rowId == uiState.selectedRowId } ?: rows.firstOrNull()

    var showFullPage by remember(activeJob.job.id) { mutableStateOf(false) }
    var serverZoomPct by remember { mutableFloatStateOf(100f) }
    var showAddRowDialog by remember { mutableStateOf(false) }
    var showSplitDialog by remember { mutableStateOf(false) }
    var showExcludeDialog by remember { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Header + Bulk Actions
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
                        text = "Stage 3 Inspector • Job ${activeJob.job.id}",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "Status: ${activeJob.job.status} • Rows: ${rows.size}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { showAddRowDialog = true }) {
                            Icon(Icons.Default.Add, contentDescription = null)
                            Spacer(Modifier.padding(horizontal = 2.dp))
                            Text("Add Missing Row")
                        }
                        OutlinedButton(
                            onClick = onBulkApproveRemoteRows,
                            enabled = !uiState.isBusy && rows.isNotEmpty(),
                        ) {
                            Icon(Icons.Default.DoneAll, contentDescription = null)
                            Spacer(Modifier.padding(horizontal = 2.dp))
                            Text("Bulk Approve All")
                        }
                    }
                }
            }
        }

        // Row selector strip
        item {
            if (rows.isEmpty()) {
                Text(
                    text = "No Stage 3 rows extracted yet. Add a manual row or resume the job.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            } else {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(rows, key = { it.rowId }) { row ->
                        val isSelected = selectedRow?.rowId == row.rowId
                        FilterChip(
                            selected = isSelected,
                            onClick = {
                                showFullPage = false
                                onSelectRemoteRow(row.rowId)
                            },
                            label = {
                                Text("${row.mark.ifBlank { row.rowId }} (${row.elementType}) • ${row.manualReviewStatus}")
                            },
                        )
                    }
                }
            }
        }

        if (selectedRow != null) {
            // Crop / Full Page Zoom Viewer Card
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        val imageBytes = if (showFullPage) uiState.selectedPagePngBytes else uiState.selectedCropPngBytes
                        var viewerScale by remember(imageBytes) { mutableFloatStateOf(1f) }
                        var panOffset by remember(imageBytes) { mutableStateOf(Offset.Zero) }

                        val bitmapState by produceState<BlueprintBitmapState>(
                            initialValue = if (imageBytes == null || imageBytes.isEmpty()) {
                                BlueprintBitmapState.Empty
                            } else {
                                BlueprintBitmapState.Loading
                            },
                            imageBytes,
                        ) {
                            val bytes = imageBytes
                            if (bytes == null || bytes.isEmpty()) {
                                value = BlueprintBitmapState.Empty
                            } else {
                                value = BlueprintBitmapState.Loading
                                val decoded = withContext(Dispatchers.Default) {
                                    decodeSampledImageBitmap(bytes, maxEdgePx = 2048)
                                }
                                value = if (decoded != null) {
                                    BlueprintBitmapState.Ready(decoded)
                                } else {
                                    BlueprintBitmapState.Error
                                }
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = if (showFullPage) {
                                    "Full Page Viewer (${(viewerScale * 100f).roundToInt()}%)"
                                } else {
                                    "Crop Fetch: ${serverZoomPct.roundToInt()}% • View: ${(viewerScale * 100f).roundToInt()}%"
                                },
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                if (viewerScale != 1f || panOffset != Offset.Zero) {
                                    TextButton(
                                        onClick = {
                                            viewerScale = 1f
                                            panOffset = Offset.Zero
                                        },
                                    ) {
                                        Text("Reset")
                                    }
                                }
                                OutlinedButton(
                                    onClick = {
                                        if (showFullPage) {
                                            onLoadPageImagePng(selectedRow.sourceFile.ifBlank { null }, selectedRow.pageNumber)
                                        } else {
                                            onLoadRowCropPng(selectedRow.rowId, serverZoomPct.roundToInt().coerceIn(25, 400))
                                        }
                                    },
                                ) {
                                    Icon(Icons.Default.Refresh, contentDescription = null)
                                    Spacer(Modifier.padding(horizontal = 2.dp))
                                    Text("Fetch")
                                }
                            }
                        }

                        SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                            SegmentedButton(
                                selected = !showFullPage,
                                onClick = {
                                    showFullPage = false
                                    onLoadRowCropPng(selectedRow.rowId, serverZoomPct.roundToInt().coerceIn(25, 400))
                                },
                                shape = SegmentedButtonDefaults.itemShape(index = 0, count = 2),
                            ) {
                                Text("Row Crop")
                            }
                            SegmentedButton(
                                selected = showFullPage,
                                onClick = {
                                    showFullPage = true
                                    onLoadPageImagePng(selectedRow.sourceFile.ifBlank { null }, selectedRow.pageNumber)
                                },
                                shape = SegmentedButtonDefaults.itemShape(index = 1, count = 2),
                            ) {
                                Text("Full Page (${selectedRow.pageNumber})")
                            }
                        }

                        if (!showFullPage) {
                            Slider(
                                value = serverZoomPct,
                                onValueChange = { serverZoomPct = it },
                                valueRange = 25f..400f,
                            )
                        }

                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(240.dp)
                                .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f))
                                .clipToBounds()
                                .pointerInput(imageBytes) {
                                    awaitEachGesture {
                                        awaitFirstDown(requireUnconsumed = false)
                                        do {
                                            val event = awaitPointerEvent()
                                            val pressedCount = event.changes.count { it.pressed }
                                            if (pressedCount >= 2 || viewerScale > 1.01f) {
                                                val zoomChange = event.calculateZoom()
                                                val panChange = event.calculatePan()
                                                val nextScale = (viewerScale * zoomChange).coerceIn(0.5f, 4f)
                                                viewerScale = nextScale
                                                panOffset = if (nextScale <= 1.01f) {
                                                    Offset.Zero
                                                } else {
                                                    val maxPanX = size.width * (nextScale - 1f) * 0.5f + 200f
                                                    val maxPanY = size.height * (nextScale - 1f) * 0.5f + 200f
                                                    Offset(
                                                        x = (panOffset.x + panChange.x).coerceIn(-maxPanX, maxPanX),
                                                        y = (panOffset.y + panChange.y).coerceIn(-maxPanY, maxPanY),
                                                    )
                                                }
                                                event.changes.forEach { change ->
                                                    if (change.positionChanged()) {
                                                        change.consume()
                                                    }
                                                }
                                            }
                                        } while (event.changes.any { it.pressed })
                                    }
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            when (val state = bitmapState) {
                                is BlueprintBitmapState.Ready -> {
                                    Image(
                                        bitmap = state.bitmap,
                                        contentDescription = "Blueprint crop for ${selectedRow.mark}",
                                        contentScale = ContentScale.Fit,
                                        modifier = Modifier
                                            .fillMaxSize()
                                            .graphicsLayer(
                                                scaleX = viewerScale,
                                                scaleY = viewerScale,
                                                translationX = panOffset.x,
                                                translationY = panOffset.y,
                                            ),
                                    )
                                }
                                BlueprintBitmapState.Loading -> {
                                    Text(
                                        text = "Decoding blueprint image...",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                                BlueprintBitmapState.Error -> {
                                    Text(
                                        text = "Could not decode blueprint PNG.",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = statusColors.error,
                                    )
                                }
                                BlueprintBitmapState.Empty -> {
                                    Text(
                                        text = "Tap Fetch or select a row to load PNG crop / full sheet.",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // AI Patches Card
            val aiPatches = extractAiPatches(selectedRow)
            if (aiPatches.isNotEmpty()) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = statusColors.warnContainer.copy(alpha = 0.45f)),
                        border = BorderStroke(1.dp, statusColors.warn),
                    ) {
                        Column(
                            modifier = Modifier.padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Text(
                                text = "AI Verifier Suggestions (${aiPatches.size})",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                            )
                            aiPatches.forEach { patch ->
                                Card(
                                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                                ) {
                                    Column(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .padding(10.dp),
                                        verticalArrangement = Arrangement.spacedBy(4.dp),
                                    ) {
                                        Text(
                                            text = "${patch.fieldName}: '${patch.oldValue}' -> '${patch.newValue}'",
                                            style = MaterialTheme.typography.bodyMedium,
                                            fontWeight = FontWeight.SemiBold,
                                        )
                                        Text(
                                            text = "State: ${patch.decision.ifBlank { if (patch.applied) "APPLIED" else "PENDING" }}",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            Button(
                                                onClick = { onAcceptAiPatch(selectedRow.rowId, patch.fieldName) },
                                                enabled = !uiState.isBusy,
                                            ) {
                                                Icon(Icons.Default.Check, contentDescription = null)
                                                Spacer(Modifier.padding(horizontal = 2.dp))
                                                Text("Accept AI Patch")
                                            }
                                            OutlinedButton(
                                                onClick = { onRevertAiPatch(selectedRow.rowId, patch.fieldName) },
                                                enabled = !uiState.isBusy,
                                            ) {
                                                Icon(Icons.AutoMirrored.Filled.Undo, contentDescription = null)
                                                Spacer(Modifier.padding(horizontal = 2.dp))
                                                Text("Revert AI Patch")
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // Editable Row Form & Row Actions
            item {
                EditableRemoteRowCard(
                    row = selectedRow,
                    isBusy = uiState.isBusy,
                    onSaveEdits = { updates -> onEditRemoteRow(selectedRow.rowId, updates) },
                    onApprove = { ack -> onApproveRemoteRow(selectedRow.rowId, ack) },
                    onOpenSplit = { showSplitDialog = true },
                    onOpenExclude = { showExcludeDialog = true },
                )
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }

    if (showAddRowDialog) {
        AddRemoteRowDialog(
            onDismiss = { showAddRowDialog = false },
            onAdd = { payload ->
                onAddRemoteRow(payload)
                showAddRowDialog = false
            },
        )
    }

    if (showSplitDialog && selectedRow != null) {
        SplitRemoteRowDialog(
            row = selectedRow,
            onDismiss = { showSplitDialog = false },
            onSplit = { specs ->
                onSplitRemoteRow(selectedRow.rowId, specs)
                showSplitDialog = false
            },
        )
    }

    if (showExcludeDialog && selectedRow != null) {
        ExcludeRemoteRowDialog(
            row = selectedRow,
            onDismiss = { showExcludeDialog = false },
            onExclude = { reason ->
                onExcludeRemoteRow(selectedRow.rowId, reason)
                showExcludeDialog = false
            },
        )
    }
}

private data class AiPatchUi(
    val fieldName: String,
    val oldValue: String,
    val newValue: String,
    val applied: Boolean,
    val decision: String,
)

private fun extractAiPatches(row: Stage3RowDto): List<AiPatchUi> {
    val rawList = row.rawMetadata["ai_patches"] as? List<*> ?: return emptyList()
    return rawList.mapNotNull { item ->
        val map = item as? Map<*, *> ?: return@mapNotNull null
        val fieldName = map["field_name"]?.toString()?.trim().orEmpty()
        if (fieldName.isEmpty()) return@mapNotNull null
        AiPatchUi(
            fieldName = fieldName,
            oldValue = map["old_value"]?.toString().orEmpty(),
            newValue = map["new_value"]?.toString().orEmpty(),
            applied = map["applied"] == true,
            decision = map["review_decision"]?.toString().orEmpty(),
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun EditableRemoteRowCard(
    row: Stage3RowDto,
    isBusy: Boolean,
    onSaveEdits: (Map<String, Any?>) -> Unit,
    onApprove: (Boolean) -> Unit,
    onOpenSplit: () -> Unit,
    onOpenExclude: () -> Unit,
) {
    val statusColors = LocalCivilQuantColors.current
    var mark by remember(row.rowId, row.mark) { mutableStateOf(row.mark) }
    var elementType by remember(row.rowId, row.elementType) { mutableStateOf(row.elementType) }
    var width by remember(row.rowId, row.width) { mutableStateOf(row.width) }
    var depthOrThick by remember(row.rowId, row.depthOrThick) { mutableStateOf(row.depthOrThick) }
    var spanOrLength by remember(row.rowId, row.spanOrLength) { mutableStateOf(row.spanOrLength) }
    var breadth by remember(row.rowId, row.breadth) { mutableStateOf(row.breadth) }
    var planCount by remember(row.rowId, row.planCount) { mutableStateOf(row.planCount) }
    var concreteGrade by remember(row.rowId, row.concreteGrade) { mutableStateOf(row.concreteGrade) }
    var steelGrade by remember(row.rowId, row.steelGrade) { mutableStateOf(row.steelGrade) }
    var mainRebar by remember(row.rowId, row.mainRebarSpec) { mutableStateOf(row.mainRebarSpec) }
    var distRebar by remember(row.rowId, row.distOrSecRebarSpec) { mutableStateOf(row.distOrSecRebarSpec) }
    var stirrupRebar by remember(row.rowId, row.stirrupOrTieSpec) { mutableStateOf(row.stirrupOrTieSpec) }
    var ackFlag by remember(row.rowId) { mutableStateOf(false) }

    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
    ) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Row ${row.rowId} • ${row.statusFlag}",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    text = "Review: ${row.manualReviewStatus} • Verifier: ${row.verifierStatus}",
                    style = MaterialTheme.typography.labelSmall,
                    color = if (row.manualReviewStatus == "VERIFIED") statusColors.ok else statusColors.warn,
                )
            }

            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                ELEMENT_TYPES.forEach { t ->
                    FilterChip(
                        selected = elementType.equals(t, ignoreCase = true),
                        onClick = { elementType = t },
                        label = { Text(t, style = MaterialTheme.typography.labelSmall) },
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = mark,
                    onValueChange = { mark = it },
                    label = { Text("Mark") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
                OutlinedTextField(
                    value = planCount,
                    onValueChange = { planCount = it },
                    label = { Text("Plan Count") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = width,
                    onValueChange = { width = it },
                    label = { Text("Width") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
                OutlinedTextField(
                    value = depthOrThick,
                    onValueChange = { depthOrThick = it },
                    label = { Text("Depth / Thick") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = spanOrLength,
                    onValueChange = { spanOrLength = it },
                    label = { Text("Span / Length") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
                OutlinedTextField(
                    value = breadth,
                    onValueChange = { breadth = it },
                    label = { Text("Breadth / Ly") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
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
            }
            OutlinedTextField(
                value = mainRebar,
                onValueChange = { mainRebar = it },
                label = { Text("Main Rebar Spec") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = distRebar,
                onValueChange = { distRebar = it },
                label = { Text("Dist / Sec Rebar Spec") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = stirrupRebar,
                onValueChange = { stirrupRebar = it },
                label = { Text("Stirrup / Tie Spec") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )

            if (row.statusFlag != "OK") {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = ackFlag, onCheckedChange = { ackFlag = it })
                    Text("Acknowledge review flag (${row.statusFlag}) when approving", style = MaterialTheme.typography.bodySmall)
                }
            }

            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Button(
                    onClick = {
                        onSaveEdits(
                            mapOf(
                                "mark" to mark,
                                "element_type" to elementType,
                                "width" to width,
                                "depth_or_thick" to depthOrThick,
                                "span_or_length" to spanOrLength,
                                "breadth" to breadth,
                                "plan_count" to planCount,
                                "concrete_grade" to concreteGrade,
                                "steel_grade" to steelGrade,
                                "main_rebar_spec" to mainRebar,
                                "dist_or_sec_rebar_spec" to distRebar,
                                "stirrup_or_tie_spec" to stirrupRebar,
                            ),
                        )
                    },
                    enabled = !isBusy,
                ) {
                    Text("Save Row Edits")
                }
                Button(
                    onClick = { onApprove(ackFlag) },
                    enabled = !isBusy,
                    colors = ButtonDefaults.buttonColors(containerColor = statusColors.ok),
                ) {
                    Icon(Icons.Default.Check, contentDescription = null)
                    Text("Approve")
                }
                OutlinedButton(onClick = onOpenSplit, enabled = !isBusy) {
                    Text("Split Bay")
                }
                OutlinedButton(onClick = onOpenExclude, enabled = !isBusy) {
                    Icon(Icons.Default.Close, contentDescription = null, tint = statusColors.error)
                    Text("Exclude", color = statusColors.error)
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AddRemoteRowDialog(
    onDismiss: () -> Unit,
    onAdd: (Map<String, Any?>) -> Unit,
) {
    var elementType by remember { mutableStateOf("BEAM") }
    var mark by remember { mutableStateOf("") }
    var width by remember { mutableStateOf("230mm") }
    var depth by remember { mutableStateOf("450mm") }
    var span by remember { mutableStateOf("4.5m") }
    var mainRebar by remember { mutableStateOf("3-16mm bot, 2-12mm top") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Add Missing Stage 3 Row") },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    ELEMENT_TYPES.forEach { t ->
                        FilterChip(
                            selected = elementType == t,
                            onClick = { elementType = t },
                            label = { Text(t, style = MaterialTheme.typography.labelSmall) },
                        )
                    }
                }
                OutlinedTextField(value = mark, onValueChange = { mark = it }, label = { Text("Mark (e.g. B12)") }, singleLine = true)
                OutlinedTextField(value = width, onValueChange = { width = it }, label = { Text("Width") }, singleLine = true)
                OutlinedTextField(value = depth, onValueChange = { depth = it }, label = { Text("Depth / Thick") }, singleLine = true)
                OutlinedTextField(value = span, onValueChange = { span = it }, label = { Text("Span / Length") }, singleLine = true)
                OutlinedTextField(value = mainRebar, onValueChange = { mainRebar = it }, label = { Text("Main Rebar") }, singleLine = true)
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onAdd(
                        mapOf(
                            "element_type" to elementType,
                            "mark" to mark.trim(),
                            "width" to width.trim(),
                            "depth_or_thick" to depth.trim(),
                            "span_or_length" to span.trim(),
                            "plan_count" to "1",
                            "main_rebar_spec" to mainRebar.trim(),
                        ),
                    )
                },
                enabled = mark.isNotBlank(),
            ) {
                Text("Add Row")
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
private fun SplitRemoteRowDialog(
    row: Stage3RowDto,
    onDismiss: () -> Unit,
    onSplit: (List<Map<String, Any?>>) -> Unit,
) {
    var bay1Span by remember { mutableStateOf(row.spanOrLength.ifBlank { "3.0m" }) }
    var bay2Span by remember { mutableStateOf("3.0m") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Split Bay (${row.mark.ifBlank { row.rowId }})") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = bay1Span, onValueChange = { bay1Span = it }, label = { Text("Bay 1 Span/Length") }, singleLine = true)
                OutlinedTextField(value = bay2Span, onValueChange = { bay2Span = it }, label = { Text("Bay 2 Span/Length") }, singleLine = true)
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onSplit(
                        listOf(
                            mapOf("mark" to "${row.mark}-A", "span_or_length" to bay1Span.trim()),
                            mapOf("mark" to "${row.mark}-B", "span_or_length" to bay2Span.trim()),
                        ),
                    )
                },
            ) {
                Text("Split")
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
private fun ExcludeRemoteRowDialog(
    row: Stage3RowDto,
    onDismiss: () -> Unit,
    onExclude: (String) -> Unit,
) {
    var reason by remember { mutableStateOf("Duplicate / non-structural callout") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Exclude Row (${row.mark.ifBlank { row.rowId }})") },
        text = {
            OutlinedTextField(
                value = reason,
                onValueChange = { reason = it },
                label = { Text("Exclusion Reason") },
                modifier = Modifier.fillMaxWidth(),
            )
        },
        confirmButton = {
            Button(
                onClick = { onExclude(reason.trim()) },
                enabled = reason.isNotBlank(),
            ) {
                Text("Exclude")
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun OfflineWorkspaceDashboard(
    uiState: BoqUiState,
    onUpdateMixConfig: (MixConfig) -> Unit,
    onSaveMember: (MemberInput) -> Unit,
    onDeleteMember: (String) -> Unit,
    onGoToUploadTab: () -> Unit,
) {
    val active = uiState.activeProject
    val statusColors = LocalCivilQuantColors.current

    if (active == null) {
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
                Text("No Offline Project Open", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text(
                    "Create a project or import a .cqoffline.json bundle on the Upload tab.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Button(onClick = onGoToUploadTab) { Text("Go to Upload Tab") }
            }
        }
        return
    }

    var editingMember by remember { mutableStateOf<MemberInput?>(null) }
    var isCreatingNewMember by remember { mutableStateOf(false) }

    var mixMode by remember(active.projectId, active.mixConfig) { mutableStateOf(active.mixConfig.mode) }
    var concreteGrade by remember(active.projectId, active.mixConfig) { mutableStateOf(active.mixConfig.concreteGrade) }
    var steelGrade by remember(active.projectId, active.mixConfig) { mutableStateOf(active.mixConfig.steelGrade) }
    var wastageStr by remember(active.projectId, active.mixConfig) {
        mutableStateOf(active.mixConfig.wastagePercent.toString())
    }
    var cementKgStr by remember(active.projectId, active.mixConfig) {
        mutableStateOf(active.mixConfig.cementKgPerM3?.toString().orEmpty())
    }
    var bagsStr by remember(active.projectId, active.mixConfig) {
        mutableStateOf(active.mixConfig.bagsPerM3?.toString().orEmpty())
    }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (active.requiresWebResignoff) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = statusColors.warnContainer),
                    border = BorderStroke(1.dp, statusColors.warn),
                ) {
                    Text(
                        text = "REQUIRES WEB RE-SIGNOFF: Local edits latched requires_web_resignoff=true. Push back to GCS or re-verify on the web dashboard to unlock final Stage 5 certification.",
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(12.dp),
                    )
                }
            }
        }

        // MixConfig Editor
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
                        text = "${active.name} • Concrete & Mix Configuration",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold,
                    )
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        listOf("nominal_m20" to "Nominal M20", "design" to "Design Mix", "custom" to "Custom")
                            .forEach { (m, label) ->
                                FilterChip(
                                    selected = mixMode == m,
                                    onClick = { mixMode = m },
                                    label = { Text(label) },
                                )
                            }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = concreteGrade,
                            onValueChange = { concreteGrade = it },
                            label = { Text("Concrete Grade") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = steelGrade,
                            onValueChange = { steelGrade = it },
                            label = { Text("Steel Grade") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = wastageStr,
                            onValueChange = { wastageStr = it },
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
                            onUpdateMixConfig(
                                active.mixConfig.copy(
                                    mode = mixMode,
                                    concreteGrade = concreteGrade.trim().ifBlank { "M20" },
                                    steelGrade = steelGrade.trim().ifBlank { "Fe415" },
                                    wastagePercent = wastageStr.toDoubleOrNull() ?: 0.0,
                                    cementKgPerM3 = if (mixMode == "design") cementKgStr.toDoubleOrNull() ?: 380.0 else null,
                                    bagsPerM3 = if (mixMode == "custom") bagsStr.toDoubleOrNull() ?: 6.5 else null,
                                ),
                            )
                        },
                        enabled = !uiState.isBusy,
                    ) {
                        Text("Apply Mix & Recalculate")
                    }
                }
            }
        }

        // Members Header + Add
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Structural Members (${active.members.size})",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                )
                Button(
                    onClick = {
                        isCreatingNewMember = true
                        editingMember = defaultMemberForType("SLAB", active.members.size + 1)
                    },
                ) {
                    Icon(Icons.Default.Add, contentDescription = null)
                    Spacer(Modifier.padding(horizontal = 3.dp))
                    Text("Add Member")
                }
            }
        }

        if (active.members.isEmpty()) {
            item {
                Text(
                    text = "No structural members yet. Tap Add Member to model Slabs, Beams, Columns, Footings, Staircases, or Shear Walls.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } else {
            items(active.members, key = { it.id }) { member ->
                val result = uiState.calculationResult?.boqResult?.members?.firstOrNull { it.id == member.id }
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.35f)),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "${member.id} • ${member.memberType.uppercase()}${if (member.subtype.isNotBlank()) " (${member.subtype})" else ""}",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                            )
                            Text(
                                text = "Qty: ${member.qty} • Concrete: ${member.concreteGrade ?: active.mixConfig.concreteGrade} • Steel: ${member.steelGrade ?: active.mixConfig.steelGrade}",
                                style = MaterialTheme.typography.bodySmall,
                            )
                            if (result != null) {
                                Text(
                                    text = String.format(
                                        java.util.Locale.US,
                                        "Vol: %.3f m3 • Steel: %.2f kg (%.1f kg/m3)",
                                        result.netWetM3,
                                        result.steelKg,
                                        result.steelIntensityKgM3,
                                    ),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = statusColors.ok,
                                )
                            }
                        }
                        Row {
                            IconButton(
                                onClick = {
                                    isCreatingNewMember = false
                                    editingMember = member
                                },
                            ) {
                                Icon(Icons.Default.Edit, contentDescription = "Edit member")
                            }
                            IconButton(onClick = { onDeleteMember(member.id) }) {
                                Icon(Icons.Default.Delete, contentDescription = "Delete member", tint = statusColors.error)
                            }
                        }
                    }
                }
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }

    editingMember?.let { current ->
        OfflineMemberEditorDialog(
            initial = current,
            isNew = isCreatingNewMember,
            onDismiss = { editingMember = null },
            onSave = { saved ->
                onSaveMember(saved)
                editingMember = null
            },
        )
    }
}

private fun defaultMemberForType(type: String, index: Int): MemberInput {
    val norm = type.trim().lowercase()
    return when (norm) {
        "beam" -> RebarPresets.forElementType("BEAM").first().applyTo(
            MemberInput(id = "B$index", memberType = "beam", qty = 1, widthM = 0.23, depthM = 0.45, lengthM = 4.5, slabThicknessM = 0.125),
        )
        "column" -> RebarPresets.forElementType("COLUMN").first().applyTo(
            MemberInput(id = "C$index", memberType = "column", qty = 1, widthM = 0.30, depthM = 0.45, heightM = 3.2),
        )
        "footing" -> RebarPresets.forElementType("FOOTING").first().applyTo(
            MemberInput(id = "F$index", memberType = "footing", qty = 1, lengthM = 1.8, breadthM = 1.8, edgeDepthM = 0.30, totalDepthM = 0.55, colWidthM = 0.30, colDepthM = 0.45),
        )
        "staircase" -> RebarPresets.forElementType("STAIRCASE").first().applyTo(
            MemberInput(id = "ST$index", memberType = "staircase", qty = 1, widthM = 1.2, waistThicknessM = 0.15, runM = 3.0, riseM = 1.6, treadM = 0.25, riserM = 0.16, numSteps = 10, landingLengthM = 1.2, numLandings = 1),
        )
        "shear_wall" -> RebarPresets.forElementType("SHEAR_WALL").first().applyTo(
            MemberInput(id = "SW$index", memberType = "shear_wall", qty = 1, thicknessM = 0.25, heightM = 3.2, lengthM = 3.0),
        )
        else -> RebarPresets.forElementType("SLAB").first().applyTo(
            MemberInput(id = "S$index", memberType = "slab", subtype = "two_way", qty = 1, lxM = 4.0, lyM = 5.0, thicknessM = 0.15),
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun OfflineMemberEditorDialog(
    initial: MemberInput,
    isNew: Boolean,
    onDismiss: () -> Unit,
    onSave: (MemberInput) -> Unit,
) {
    var draft by remember(initial.id) { mutableStateOf(initial) }
    var idText by remember(initial.id) { mutableStateOf(initial.id) }
    var qtyText by remember(initial.id) { mutableStateOf(initial.qty.toString()) }

    val dimDefaults = remember(initial.id, draft.memberType) { initMemberDims(draft) }
    var dim1Raw by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.raw1) }
    var dim2Raw by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.raw2) }
    var dim3Raw by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.raw3) }
    var dim4Raw by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.raw4) }

    var dim1Meters by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.m1) }
    var dim2Meters by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.m2) }
    var dim3Meters by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.m3) }
    var dim4Meters by remember(initial.id, draft.memberType) { mutableStateOf(dimDefaults.m4) }

    val parsedQty = OfflineMemberFormValidator.parsePositiveQty(qtyText)
    val allRequiredDimsValid = OfflineMemberFormValidator.areRequiredDimsValid(
        memberType = draft.memberType,
        dim1Meters = dim1Meters,
        dim2Meters = dim2Meters,
        dim3Meters = dim3Meters,
        dim4Meters = dim4Meters,
    )
    val canSave = OfflineMemberFormValidator.isFormValid(
        idText = idText,
        qtyRaw = qtyText,
        memberType = draft.memberType,
        dim1Meters = dim1Meters,
        dim2Meters = dim2Meters,
        dim3Meters = dim3Meters,
        dim4Meters = dim4Meters,
    )

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(if (isNew) "Add Structural Member" else "Edit ${initial.id}") },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (isNew) {
                    Text("Element Type", style = MaterialTheme.typography.labelMedium)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        ELEMENT_TYPES.forEach { t ->
                            FilterChip(
                                selected = draft.memberType.equals(t, ignoreCase = true),
                                onClick = {
                                    val next = defaultMemberForType(t, 1).copy(id = idText.ifBlank { "${t.take(2)}1" })
                                    draft = next
                                    idText = next.id
                                },
                                label = { Text(t, style = MaterialTheme.typography.labelSmall) },
                            )
                        }
                    }
                }

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = idText,
                        onValueChange = {
                            idText = it
                            draft = draft.copy(id = it)
                        },
                        enabled = isNew,
                        label = { Text("Member ID") },
                        isError = idText.isBlank(),
                        supportingText = if (idText.isBlank()) {
                            { Text("Member ID is required") }
                        } else {
                            null
                        },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedTextField(
                        value = qtyText,
                        onValueChange = {
                            qtyText = it
                            OfflineMemberFormValidator.parsePositiveQty(it)?.let { validQty ->
                                draft = draft.copy(qty = validQty)
                            }
                        },
                        label = { Text("Qty") },
                        isError = parsedQty == null,
                        supportingText = if (parsedQty == null) {
                            { Text("Must be > 0") }
                        } else {
                            null
                        },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        singleLine = true,
                        modifier = Modifier.weight(0.6f),
                    )
                }

                // Rebar Quick Presets
                val presets = RebarPresets.forElementType(draft.memberType)
                if (presets.isNotEmpty()) {
                    Text("Rebar Quick Preset", style = MaterialTheme.typography.labelMedium)
                    presets.forEach { preset ->
                        OutlinedButton(
                            onClick = { draft = preset.applyTo(draft) },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(preset.label, style = MaterialTheme.typography.labelSmall)
                        }
                    }
                }

                when (draft.memberType.lowercase()) {
                    "slab" -> {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("two_way", "one_way", "sunk").forEach { sub ->
                                FilterChip(
                                    selected = draft.subtype == sub,
                                    onClick = { draft = draft.copy(subtype = sub) },
                                    label = { Text(sub) },
                                )
                            }
                        }
                        DimensionInputField(
                            label = "Lx Span",
                            rawValue = dim1Raw,
                            onRawValueChange = { dim1Raw = it },
                            onMetersChange = { m ->
                                dim1Meters = m
                                if (m != null) draft = draft.copy(lxM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Ly Span",
                            rawValue = dim2Raw,
                            onRawValueChange = { dim2Raw = it },
                            onMetersChange = { m ->
                                dim2Meters = m
                                if (m != null) draft = draft.copy(lyM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Slab Thickness",
                            rawValue = dim3Raw,
                            onRawValueChange = { dim3Raw = it },
                            onMetersChange = { m ->
                                dim3Meters = m
                                if (m != null) draft = draft.copy(thicknessM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                    }
                    "beam" -> {
                        DimensionInputField(
                            label = "Beam Width (b)",
                            rawValue = dim1Raw,
                            onRawValueChange = { dim1Raw = it },
                            onMetersChange = { m ->
                                dim1Meters = m
                                if (m != null) draft = draft.copy(widthM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Beam Total Depth (D)",
                            rawValue = dim2Raw,
                            onRawValueChange = { dim2Raw = it },
                            onMetersChange = { m ->
                                dim2Meters = m
                                if (m != null) draft = draft.copy(depthM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Beam Length",
                            rawValue = dim3Raw,
                            onRawValueChange = { dim3Raw = it },
                            onMetersChange = { m ->
                                dim3Meters = m
                                if (m != null) draft = draft.copy(lengthM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Slab Deduction Thickness",
                            rawValue = dim4Raw,
                            onRawValueChange = { dim4Raw = it },
                            onMetersChange = { m ->
                                dim4Meters = m
                                if (m != null) draft = draft.copy(slabThicknessM = m)
                            },
                            initialUnit = DimUnit.MM,
                            allowZero = true,
                        )
                    }
                    "column" -> {
                        DimensionInputField(
                            label = "Column Width (b)",
                            rawValue = dim1Raw,
                            onRawValueChange = { dim1Raw = it },
                            onMetersChange = { m ->
                                dim1Meters = m
                                if (m != null) draft = draft.copy(widthM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Column Depth (D)",
                            rawValue = dim2Raw,
                            onRawValueChange = { dim2Raw = it },
                            onMetersChange = { m ->
                                dim2Meters = m
                                if (m != null) draft = draft.copy(depthM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Column Height (H)",
                            rawValue = dim3Raw,
                            onRawValueChange = { dim3Raw = it },
                            onMetersChange = { m ->
                                dim3Meters = m
                                if (m != null) draft = draft.copy(heightM = m)
                            },
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text("Include IS-456 Lap", style = MaterialTheme.typography.bodySmall)
                            Switch(checked = draft.includeLap, onCheckedChange = { draft = draft.copy(includeLap = it) })
                        }
                    }
                    "footing" -> {
                        DimensionInputField(
                            label = "Footing Length",
                            rawValue = dim1Raw,
                            onRawValueChange = { dim1Raw = it },
                            onMetersChange = { m ->
                                dim1Meters = m
                                if (m != null) draft = draft.copy(lengthM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Footing Breadth",
                            rawValue = dim2Raw,
                            onRawValueChange = { dim2Raw = it },
                            onMetersChange = { m ->
                                dim2Meters = m
                                if (m != null) draft = draft.copy(breadthM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Edge Depth",
                            rawValue = dim3Raw,
                            onRawValueChange = { dim3Raw = it },
                            onMetersChange = { m ->
                                dim3Meters = m
                                if (m != null) draft = draft.copy(edgeDepthM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Total Depth",
                            rawValue = dim4Raw,
                            onRawValueChange = { dim4Raw = it },
                            onMetersChange = { m ->
                                dim4Meters = m
                                if (m != null) draft = draft.copy(totalDepthM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                    }
                    "staircase" -> {
                        DimensionInputField(
                            label = "Flight Width",
                            rawValue = dim1Raw,
                            onRawValueChange = { dim1Raw = it },
                            onMetersChange = { m ->
                                dim1Meters = m
                                if (m != null) draft = draft.copy(widthM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Waist Thickness",
                            rawValue = dim2Raw,
                            onRawValueChange = { dim2Raw = it },
                            onMetersChange = { m ->
                                dim2Meters = m
                                if (m != null) draft = draft.copy(waistThicknessM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Horizontal Run",
                            rawValue = dim3Raw,
                            onRawValueChange = { dim3Raw = it },
                            onMetersChange = { m ->
                                dim3Meters = m
                                if (m != null) draft = draft.copy(runM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Total Rise",
                            rawValue = dim4Raw,
                            onRawValueChange = { dim4Raw = it },
                            onMetersChange = { m ->
                                dim4Meters = m
                                if (m != null) draft = draft.copy(riseM = m)
                            },
                        )
                    }
                    "shear_wall" -> {
                        DimensionInputField(
                            label = "Wall Thickness",
                            rawValue = dim1Raw,
                            onRawValueChange = { dim1Raw = it },
                            onMetersChange = { m ->
                                dim1Meters = m
                                if (m != null) draft = draft.copy(thicknessM = m)
                            },
                            initialUnit = DimUnit.MM,
                        )
                        DimensionInputField(
                            label = "Wall Height",
                            rawValue = dim2Raw,
                            onRawValueChange = { dim2Raw = it },
                            onMetersChange = { m ->
                                dim2Meters = m
                                if (m != null) draft = draft.copy(heightM = m)
                            },
                        )
                        DimensionInputField(
                            label = "Wall Length",
                            rawValue = dim3Raw,
                            onRawValueChange = { dim3Raw = it },
                            onMetersChange = { m ->
                                dim3Meters = m
                                if (m != null) draft = draft.copy(lengthM = m)
                            },
                        )
                    }
                }

                if (!allRequiredDimsValid) {
                    Text(
                        text = "Enter valid values for all required dimensions before saving.",
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val validQty = parsedQty ?: return@Button
                    onSave(draft.copy(id = idText.trim(), qty = validQty))
                },
                enabled = canSave,
            ) {
                Text("Save Member")
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

private data class MemberDimDefaults(
    val raw1: String,
    val raw2: String,
    val raw3: String,
    val raw4: String,
    val m1: Double?,
    val m2: Double?,
    val m3: Double?,
    val m4: Double?,
)

private fun initMemberDims(member: MemberInput): MemberDimDefaults {
    fun pair(raw: Any?, unit: DimUnit, allowZero: Boolean = false): Pair<String, Double?> {
        val meters = parseMemberLengthMeters(raw, allowZero = allowZero)
        val formatted = if (meters != null) {
            DimensionInputParser.formatMetersForUnit(meters, unit, allowZero = allowZero)
        } else {
            ""
        }
        return formatted to meters
    }

    val (r1, m1) = when (member.memberType.lowercase()) {
        "slab" -> pair(member.lxM, DimUnit.M)
        "beam" -> pair(member.widthM, DimUnit.MM)
        "column" -> pair(member.widthM, DimUnit.MM)
        "footing" -> pair(member.lengthM, DimUnit.M)
        "staircase" -> pair(member.widthM, DimUnit.M)
        "shear_wall" -> pair(member.thicknessM, DimUnit.MM)
        else -> "" to null
    }
    val (r2, m2) = when (member.memberType.lowercase()) {
        "slab" -> pair(member.lyM, DimUnit.M)
        "beam" -> pair(member.depthM, DimUnit.MM)
        "column" -> pair(member.depthM, DimUnit.MM)
        "footing" -> pair(member.breadthM, DimUnit.M)
        "staircase" -> pair(member.waistThicknessM, DimUnit.MM)
        "shear_wall" -> pair(member.heightM, DimUnit.M)
        else -> "" to null
    }
    val (r3, m3) = when (member.memberType.lowercase()) {
        "slab" -> pair(member.thicknessM, DimUnit.MM)
        "beam" -> pair(member.lengthM, DimUnit.M)
        "column" -> pair(member.heightM, DimUnit.M)
        "footing" -> pair(member.edgeDepthM, DimUnit.MM)
        "staircase" -> pair(member.runM, DimUnit.M)
        "shear_wall" -> pair(member.lengthM, DimUnit.M)
        else -> "" to null
    }
    val (r4, m4) = when (member.memberType.lowercase()) {
        "beam" -> pair(member.slabThicknessM, DimUnit.MM, allowZero = true)
        "footing" -> pair(member.totalDepthM, DimUnit.MM)
        "staircase" -> pair(member.riseM, DimUnit.M)
        else -> "" to null
    }
    return MemberDimDefaults(r1, r2, r3, r4, m1, m2, m3, m4)
}

private fun parseMemberLengthMeters(raw: Any?, allowZero: Boolean = false): Double? {
    if (raw == null || raw is Boolean) return null
    if (raw is Number) {
        val v = raw.toDouble()
        if (!v.isFinite() || v < 0.0) return null
        return if (v == 0.0) (if (allowZero) 0.0 else null) else v
    }
    if (raw is String) {
        return DimensionInputParser.parseToMeters(raw, DimUnit.M, allowZero = allowZero)
    }
    return null
}

private sealed interface BlueprintBitmapState {
    data object Empty : BlueprintBitmapState
    data object Loading : BlueprintBitmapState
    data class Ready(val bitmap: ImageBitmap) : BlueprintBitmapState
    data object Error : BlueprintBitmapState
}

private fun decodeSampledImageBitmap(bytes: ByteArray, maxEdgePx: Int = 2048): ImageBitmap? =
    try {
        val bounds = BitmapFactory.Options().apply {
            inJustDecodeBounds = true
        }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        val width = bounds.outWidth
        val height = bounds.outHeight
        if (width <= 0 || height <= 0) {
            null
        } else {
            var inSampleSize = 1
            while ((width / inSampleSize) > maxEdgePx || (height / inSampleSize) > maxEdgePx) {
                inSampleSize *= 2
            }
            val decodeOpts = BitmapFactory.Options().apply {
                this.inSampleSize = inSampleSize
            }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, decodeOpts)?.asImageBitmap()
        }
    } catch (_: OutOfMemoryError) {
        null
    } catch (_: Exception) {
        null
    }
