package com.civilquant.offline.ui

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.CloudDownload
import androidx.compose.material.icons.filled.CloudUpload
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.FolderOpen
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.SaveAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.civilquant.offline.data.remote.GcsSyncConfig
import com.civilquant.offline.data.remote.UploadFilePart
import com.civilquant.offline.domain.AppMode
import com.civilquant.offline.domain.BoqUiState
import com.civilquant.offline.domain.MixConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val SHEET_ROLES = listOf(
    "UNKNOWN",
    "FRAMING_PLAN",
    "BEAM_SCHEDULE",
    "COLUMN_SCHEDULE",
    "SLAB_SCHEDULE",
    "FOOTING_SCHEDULE",
    "STAIRCASE_DETAIL",
    "SHEAR_WALL_DETAIL",
    "GENERAL_NOTES",
)

private val ALLOWED_BLUEPRINT_EXTS = setOf(
    ".pdf",
    ".dxf",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".bmp",
    ".webp",
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ProjectListScreen(
    uiState: BoqUiState,
    onSetAppMode: (AppMode) -> Unit,
    onPrivacyAcceptedChange: (Boolean) -> Unit,
    onUploadBlueprints: (List<UploadFilePart>, Boolean, Map<String, String>) -> Unit,
    onRefreshRemoteJobs: () -> Unit,
    onSelectRemoteJob: (String) -> Unit,
    onResumeRemoteJob: (String) -> Unit,
    onDeleteRemoteJob: (String) -> Unit,
    onSaveRemoteToOffline: (String) -> Unit,
    onCreateOfflineProject: (String, MixConfig) -> Unit,
    onSelectOfflineProject: (String) -> Unit,
    onDeleteOfflineProject: (String) -> Unit,
    onImportBundleJson: (String) -> Unit,
    onPullFromGcs: (GcsSyncConfig, String) -> Unit,
    onOpenInspectTab: () -> Unit,
    onOpenVaultTab: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val statusColors = LocalCivilQuantColors.current

    var selectedFiles by remember { mutableStateOf<List<UploadFilePart>>(emptyList()) }
    val sheetRoles = remember { mutableStateMapOf<String, String>() }
    var autoRun by remember { mutableStateOf(true) }
    var localUploadError by remember { mutableStateOf<String?>(null) }
    var readingStatus by remember { mutableStateOf<String?>(null) }

    var showNewProjectDialog by remember { mutableStateOf(false) }
    var showPasteJsonDialog by remember { mutableStateOf(false) }
    var showPullGcsDialog by remember { mutableStateOf(false) }

    val blueprintPicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris: List<Uri> ->
        if (uris.isEmpty()) return@rememberLauncherForActivityResult
        scope.launch {
            readingStatus = "Reading ${uris.size} selected blueprint file(s)..."
            localUploadError = null
            val (loaded, rejected) = withContext(Dispatchers.IO) {
                val loadedList = mutableListOf<UploadFilePart>()
                val rejectedList = mutableListOf<String>()
                for (uri in uris) {
                    try {
                        val fileName = resolveDisplayName(context, uri)
                        val ext = fileName.substringAfterLast('.', "").lowercase()
                            .let { if (it.isEmpty()) "" else ".$it" }
                        if (ext == ".dwg") {
                            rejectedList += "Native .dwg file '$fileName' is not supported. Export to .dxf and re-upload."
                            continue
                        }
                        if (ext !in ALLOWED_BLUEPRINT_EXTS) {
                            rejectedList += "Unsupported file '$fileName'. Allowed: PDF, DXF, PNG/JPG/TIFF/BMP/WEBP."
                            continue
                        }
                        val bytes = readUriBytes(context, uri)
                        if (bytes == null || bytes.isEmpty()) {
                            rejectedList += "Could not read file '$fileName' (empty or unreadable)."
                            continue
                        }
                        val mime = context.contentResolver.getType(uri) ?: "application/octet-stream"
                        loadedList += UploadFilePart(fileName = fileName, contentType = mime, bytes = bytes)
                    } catch (exc: SecurityException) {
                        rejectedList += "Permission denied reading selected file: ${exc.message ?: "SecurityException"}"
                    } catch (exc: IOException) {
                        rejectedList += "I/O error reading selected file: ${exc.message ?: "IOException"}"
                    } catch (exc: Exception) {
                        rejectedList += "Failed to read selected file: ${exc.message ?: exc::class.java.simpleName}"
                    }
                }
                loadedList to rejectedList
            }
            if (loaded.isNotEmpty()) {
                loaded.forEach { part -> sheetRoles.putIfAbsent(part.fileName, "UNKNOWN") }
                selectedFiles = (selectedFiles + loaded).distinctBy { it.fileName }
            }
            localUploadError = rejected.takeIf { it.isNotEmpty() }?.joinToString("\n")
            readingStatus = null
        }
    }

    val offlineBundlePicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            readingStatus = "Reading .cqoffline.json bundle..."
            localUploadError = null
            val result = withContext(Dispatchers.IO) {
                try {
                    val bytes = readUriBytes(context, uri)
                    if (bytes == null || bytes.isEmpty()) {
                        Result.failure(IllegalStateException("Selected .cqoffline.json file is empty or unreadable."))
                    } else {
                        Result.success(bytes.toString(Charsets.UTF_8))
                    }
                } catch (exc: SecurityException) {
                    Result.failure(
                        IllegalStateException(
                            "Permission denied reading .cqoffline.json: ${exc.message ?: "SecurityException"}",
                            exc,
                        ),
                    )
                } catch (exc: IOException) {
                    Result.failure(
                        IllegalStateException(
                            "I/O error reading .cqoffline.json: ${exc.message ?: "IOException"}",
                            exc,
                        ),
                    )
                } catch (exc: Exception) {
                    Result.failure(
                        IllegalStateException(
                            exc.message ?: "Failed to read .cqoffline.json.",
                            exc,
                        ),
                    )
                }
            }
            readingStatus = null
            result.onSuccess { json ->
                onImportBundleJson(json)
            }.onFailure { err ->
                localUploadError = err.message ?: "Selected .cqoffline.json file is empty or unreadable."
            }
        }
    }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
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
                        text = "Workspace Mode",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                    )
                    SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                        SegmentedButton(
                            selected = uiState.appMode == AppMode.ONLINE,
                            onClick = { onSetAppMode(AppMode.ONLINE) },
                            shape = SegmentedButtonDefaults.itemShape(index = 0, count = 2),
                        ) {
                            Text("Online Server")
                        }
                        SegmentedButton(
                            selected = uiState.appMode == AppMode.OFFLINE,
                            onClick = { onSetAppMode(AppMode.OFFLINE) },
                            shape = SegmentedButtonDefaults.itemShape(index = 1, count = 2),
                        ) {
                            Text("Offline Room v5")
                        }
                    }
                    Text(
                        text = if (uiState.appMode == AppMode.ONLINE) {
                            "Server: ${uiState.serverUrl} • ${uiState.authUserEmail ?: "Not signed in"}"
                        } else {
                            "Local deterministic IS-456/2502/13920 Room v5 engine (zero network required)"
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }

        if (readingStatus != null) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer),
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            text = readingStatus!!,
                            style = MaterialTheme.typography.bodySmall,
                        )
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                    }
                }
            }
        }

        if (localUploadError != null) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = statusColors.errorContainer),
                    border = BorderStroke(1.dp, statusColors.error),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = localUploadError!!,
                            color = statusColors.error,
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.weight(1f),
                        )
                        TextButton(onClick = { localUploadError = null }) {
                            Text("Dismiss")
                        }
                    }
                }
            }
        }

        if (uiState.appMode == AppMode.ONLINE) {
            if (uiState.authUser == null) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = statusColors.warnContainer),
                        border = BorderStroke(1.dp, statusColors.warn),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(12.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "Sign in on the Vault tab before uploading or listing server jobs.",
                                style = MaterialTheme.typography.bodySmall,
                                modifier = Modifier.weight(1f),
                            )
                            TextButton(onClick = onOpenVaultTab) {
                                Text("Open Vault")
                            }
                        }
                    }
                }
            }

            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.4f)),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text(
                            text = "Multi-Sheet Blueprint Packet Upload",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = "Select PDF, DXF, or raster drawings (PNG/JPG/TIFF). Native .dwg files are blocked client-side; export to .dxf first.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(
                                onClick = {
                                    blueprintPicker.launch(
                                        arrayOf(
                                            "application/pdf",
                                            "image/*",
                                            "application/dxf",
                                            "application/octet-stream",
                                            "*/*",
                                        ),
                                    )
                                },
                                enabled = readingStatus == null,
                            ) {
                                Icon(Icons.Default.FolderOpen, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 4.dp))
                                Text("Pick Files (${selectedFiles.size})")
                            }
                            if (selectedFiles.isNotEmpty()) {
                                TextButton(
                                    onClick = {
                                        selectedFiles = emptyList()
                                        sheetRoles.clear()
                                    },
                                ) {
                                    Text("Clear")
                                }
                            }
                        }

                        selectedFiles.forEach { part ->
                            var roleMenuOpen by remember(part.fileName) { mutableStateOf(false) }
                            val currentRole = sheetRoles[part.fileName] ?: "UNKNOWN"
                            Card(
                                colors = CardDefaults.cardColors(
                                    containerColor = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f),
                                ),
                            ) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = 10.dp, vertical = 6.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = part.fileName,
                                            style = MaterialTheme.typography.bodyMedium,
                                            fontWeight = FontWeight.SemiBold,
                                        )
                                        Text(
                                            text = "${part.bytes.size / 1024} KB • ${part.contentType}",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                    Column {
                                        OutlinedButton(onClick = { roleMenuOpen = true }) {
                                            Text(currentRole, style = MaterialTheme.typography.labelSmall)
                                        }
                                        DropdownMenu(
                                            expanded = roleMenuOpen,
                                            onDismissRequest = { roleMenuOpen = false },
                                        ) {
                                            SHEET_ROLES.forEach { role ->
                                                DropdownMenuItem(
                                                    text = { Text(role) },
                                                    onClick = {
                                                        sheetRoles[part.fileName] = role
                                                        roleMenuOpen = false
                                                    },
                                                )
                                            }
                                        }
                                    }
                                    IconButton(
                                        onClick = {
                                            selectedFiles = selectedFiles.filterNot { it.fileName == part.fileName }
                                            sheetRoles.remove(part.fileName)
                                        },
                                    ) {
                                        Icon(Icons.Default.Delete, contentDescription = "Remove file")
                                    }
                                }
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text("Auto-Run Stage 1–3 Pipeline", style = MaterialTheme.typography.bodyMedium)
                            Switch(checked = autoRun, onCheckedChange = { autoRun = it })
                        }

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Checkbox(
                                checked = uiState.privacyAccepted,
                                onCheckedChange = onPrivacyAcceptedChange,
                            )
                            Text(
                                text = "DPDP Third-Party AI Privacy Notice: I consent to send cropped drawing regions to my configured BYOK AI provider.",
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }

                        Button(
                            onClick = {
                                onUploadBlueprints(selectedFiles, autoRun, sheetRoles.toMap())
                            },
                            enabled = !uiState.isBusy && selectedFiles.isNotEmpty() && (!autoRun || uiState.privacyAccepted),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(Icons.Default.CloudUpload, contentDescription = null)
                            Spacer(Modifier.padding(horizontal = 4.dp))
                            Text("Upload Blueprints")
                        }
                    }
                }
            }

            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "Server Jobs (${uiState.remoteJobs.size})",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold,
                    )
                    OutlinedButton(onClick = onRefreshRemoteJobs, enabled = !uiState.isBusy) {
                        Icon(Icons.Default.Refresh, contentDescription = null)
                        Spacer(Modifier.padding(horizontal = 3.dp))
                        Text("Refresh")
                    }
                }
            }

            if (uiState.remoteJobs.isEmpty()) {
                item {
                    Text(
                        text = "No server jobs loaded yet. Upload a drawing packet or tap Refresh.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            } else {
                items(uiState.remoteJobs, key = { it.id }) { job ->
                    val isActive = uiState.activeRemoteJob?.job?.id == job.id
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = if (isActive) {
                                MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.45f)
                            } else {
                                MaterialTheme.colorScheme.surface
                            },
                        ),
                        border = BorderStroke(
                            1.dp,
                            if (isActive) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline.copy(alpha = 0.35f),
                        ),
                    ) {
                        Column(
                            modifier = Modifier.padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Text(
                                text = "Job ${job.id}",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold,
                            )
                            Text(
                                text = "Status: ${job.status} • Stage: ${job.activeStage}",
                                style = MaterialTheme.typography.bodySmall,
                            )
                            Text(
                                text = "Verifier: ${job.verifierStatus} • Baseline: ${job.baselineStatus}",
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            FlowRow(
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Button(
                                    onClick = {
                                        onSelectRemoteJob(job.id)
                                        onOpenInspectTab()
                                    },
                                ) {
                                    Text("Open")
                                }
                                OutlinedButton(onClick = { onResumeRemoteJob(job.id) }) {
                                    Icon(Icons.Default.PlayArrow, contentDescription = null)
                                    Text("Resume")
                                }
                                OutlinedButton(onClick = { onSaveRemoteToOffline(job.id) }) {
                                    Icon(Icons.Default.SaveAlt, contentDescription = null)
                                    Text("Save Offline")
                                }
                                IconButton(onClick = { onDeleteRemoteJob(job.id) }) {
                                    Icon(
                                        Icons.Default.Delete,
                                        contentDescription = "Delete job",
                                        tint = statusColors.error,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        } else {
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
                            text = "Offline Room v5 Projects",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Button(onClick = { showNewProjectDialog = true }) {
                                Icon(Icons.Default.Add, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("New Offline Project")
                            }
                            OutlinedButton(
                                onClick = {
                                    offlineBundlePicker.launch(arrayOf("application/json", "text/*", "*/*"))
                                },
                                enabled = readingStatus == null,
                            ) {
                                Icon(Icons.Default.FolderOpen, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("Import .cqoffline.json")
                            }
                            OutlinedButton(onClick = { showPasteJsonDialog = true }) {
                                Text("Paste JSON")
                            }
                            OutlinedButton(onClick = { showPullGcsDialog = true }) {
                                Icon(Icons.Default.CloudDownload, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("Pull from GCS")
                            }
                        }
                    }
                }
            }

            if (uiState.projects.isEmpty()) {
                item {
                    Text(
                        text = "No offline projects in Room database yet. Create a blank project, import a .cqoffline.json bundle, or pull from GCS.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            } else {
                items(uiState.projects, key = { it.projectId }) { proj ->
                    val isActive = uiState.activeProject?.projectId == proj.projectId
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = if (isActive) {
                                MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.45f)
                            } else {
                                MaterialTheme.colorScheme.surface
                            },
                        ),
                        border = BorderStroke(
                            1.dp,
                            if (isActive) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline.copy(alpha = 0.35f),
                        ),
                    ) {
                        Column(
                            modifier = Modifier.padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = proj.name,
                                        style = MaterialTheme.typography.titleSmall,
                                        fontWeight = FontWeight.Bold,
                                    )
                                    Text(
                                        text = "ID: ${proj.projectId}${proj.jobId?.let { " • Job: $it" } ?: ""}",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                                if (proj.requiresWebResignoff) {
                                    FilterChip(
                                        selected = true,
                                        onClick = {},
                                        label = { Text("REQUIRES WEB RE-SIGNOFF", style = MaterialTheme.typography.labelSmall) },
                                    )
                                }
                            }
                            Text(
                                text = "Updated: ${formatEpoch(proj.updatedAtEpochMs)}",
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Button(
                                    onClick = {
                                        onSelectOfflineProject(proj.projectId)
                                        onOpenInspectTab()
                                    },
                                ) {
                                    Text(if (isActive) "Active • Inspect" else "Open")
                                }
                                OutlinedButton(onClick = { onDeleteOfflineProject(proj.projectId) }) {
                                    Icon(Icons.Default.Delete, contentDescription = null, tint = statusColors.error)
                                    Spacer(Modifier.padding(horizontal = 3.dp))
                                    Text("Delete", color = statusColors.error)
                                }
                            }
                        }
                    }
                }
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }

    if (showNewProjectDialog) {
        NewOfflineProjectDialog(
            onDismiss = { showNewProjectDialog = false },
            onCreate = { name, mix ->
                onCreateOfflineProject(name, mix)
                showNewProjectDialog = false
                onOpenInspectTab()
            },
        )
    }

    if (showPasteJsonDialog) {
        PasteCqOfflineDialog(
            onDismiss = { showPasteJsonDialog = false },
            onImport = { json ->
                onImportBundleJson(json)
                showPasteJsonDialog = false
                onOpenInspectTab()
            },
        )
    }

    if (showPullGcsDialog) {
        PullGcsDialog(
            defaultBucket = uiState.gcsConfig?.bucketName.orEmpty(),
            defaultPrefix = uiState.gcsConfig?.prefix.orEmpty(),
            onDismiss = { showPullGcsDialog = false },
            onPull = { cfg, jobId ->
                onPullFromGcs(cfg, jobId)
                showPullGcsDialog = false
            },
        )
    }
}

@Composable
private fun NewOfflineProjectDialog(
    onDismiss: () -> Unit,
    onCreate: (String, MixConfig) -> Unit,
) {
    var name by remember { mutableStateOf("") }
    var concreteGrade by remember { mutableStateOf("M20") }
    var steelGrade by remember { mutableStateOf("Fe500") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("New Offline Project") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text("Project Name") },
                    placeholder = { Text("e.g. G+2 Site Inspection") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("M20", "M25", "M30").forEach { grade ->
                        FilterChip(
                            selected = concreteGrade == grade,
                            onClick = { concreteGrade = grade },
                            label = { Text(grade) },
                        )
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("Fe415", "Fe500", "Fe550").forEach { steel ->
                        FilterChip(
                            selected = steelGrade == steel,
                            onClick = { steelGrade = steel },
                            label = { Text(steel) },
                        )
                    }
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val mode = if (concreteGrade == "M20") "nominal_m20" else "design"
                    onCreate(
                        name.ifBlank { "Untitled Site Project" },
                        MixConfig(mode = mode, concreteGrade = concreteGrade, steelGrade = steelGrade),
                    )
                },
            ) {
                Text("Create")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        },
    )
}

@Composable
private fun PasteCqOfflineDialog(
    onDismiss: () -> Unit,
    onImport: (String) -> Unit,
) {
    var rawJson by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Paste .cqoffline.json Bundle") },
        text = {
            OutlinedTextField(
                value = rawJson,
                onValueChange = { rawJson = it },
                label = { Text("Bundle JSON") },
                minLines = 6,
                maxLines = 10,
                modifier = Modifier.fillMaxWidth(),
            )
        },
        confirmButton = {
            Button(
                onClick = { onImport(rawJson) },
                enabled = rawJson.isNotBlank(),
            ) {
                Text("Import")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        },
    )
}

@Composable
private fun PullGcsDialog(
    defaultBucket: String,
    defaultPrefix: String,
    onDismiss: () -> Unit,
    onPull: (GcsSyncConfig, String) -> Unit,
) {
    var bucket by remember { mutableStateOf(defaultBucket) }
    var prefix by remember { mutableStateOf(defaultPrefix) }
    var jobId by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Pull .cqoffline.json from GCS") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = bucket,
                    onValueChange = { bucket = it },
                    label = { Text("GCS Bucket Name") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = prefix,
                    onValueChange = { prefix = it },
                    label = { Text("Prefix (optional)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = jobId,
                    onValueChange = { jobId = it },
                    label = { Text("Job ID") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = token,
                    onValueChange = { token = it },
                    label = { Text("OAuth Access Token") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onPull(GcsSyncConfig(bucket, prefix, token), jobId) },
                enabled = bucket.isNotBlank() && jobId.isNotBlank() && token.isNotBlank(),
            ) {
                Text("Pull")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        },
    )
}

private fun resolveDisplayName(context: Context, uri: Uri): String {
    context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
        if (cursor.moveToFirst()) {
            val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0) {
                val name = cursor.getString(idx)
                if (!name.isNullOrBlank()) return name
            }
        }
    }
    return uri.lastPathSegment?.substringAfterLast('/')?.ifBlank { null } ?: "drawing.pdf"
}

private fun readUriBytes(context: Context, uri: Uri): ByteArray? =
    context.contentResolver.openInputStream(uri)?.use { it.readBytes() }

private fun formatEpoch(epochMs: Long): String {
    if (epochMs <= 0L) return "just now"
    return SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US).format(Date(epochMs))
}
