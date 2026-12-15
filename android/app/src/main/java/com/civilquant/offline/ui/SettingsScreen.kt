package com.civilquant.offline.ui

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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.civilquant.offline.domain.BoqUiState

internal const val GCS_AUTH_MODE_SERVICE_ACCOUNT = "service_account"
internal const val GCS_AUTH_MODE_OAUTH_REFRESH = "oauth_refresh"

private val BYOK_PROVIDERS = listOf(
    "gemini",
    "openai",
    "openrouter",
    "groq",
    "kimi",
    "mistral",
    "anthropic",
    "ollama",
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SettingsScreen(
    uiState: BoqUiState,
    onSetServerUrl: (String) -> Unit,
    onSignup: (String, String) -> Unit,
    onVerifyEmail: (String) -> Unit,
    onLogin: (String, String) -> Unit,
    onForgotPassword: (String) -> Unit,
    onResetPassword: (String, String) -> Unit,
    onLogout: () -> Unit,
    onRefreshMe: () -> Unit,
    onDeleteAccount: () -> Unit,
    onRefreshApiKeys: () -> Unit,
    onSaveApiKey: (
        provider: String,
        apiKey: String?,
        slotId: String?,
        priority: Int,
        modelChain: List<String>,
        baseUrl: String?,
        isActive: Boolean,
    ) -> Unit,
    onTestApiKey: (String) -> Unit,
    onDeleteApiKey: (String) -> Unit,
    onRefreshRemoteGcs: () -> Unit,
    onSaveRemoteGcs: (
        bucketName: String,
        prefix: String,
        authMode: String,
        serviceAccountJson: String?,
        oauthRefreshToken: String?,
    ) -> Unit,
    onTestRemoteGcs: () -> Unit,
) {
    val statusColors = LocalCivilQuantColors.current

    var serverUrlInput by remember(uiState.serverUrl) { mutableStateOf(uiState.serverUrl) }
    var authTab by remember { mutableStateOf("login") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var verifyToken by remember(uiState.lastVerifyEmailToken) {
        mutableStateOf(uiState.lastVerifyEmailToken.orEmpty())
    }
    var resetToken by remember(uiState.lastResetToken) {
        mutableStateOf(uiState.lastResetToken.orEmpty())
    }
    var newPassword by remember { mutableStateOf("") }
    var showDeleteAccountConfirm by remember { mutableStateOf(false) }

    // BYOK Vault form
    var editingSlotId by remember { mutableStateOf<String?>(null) }
    var pendingKeySave by remember { mutableStateOf(false) }
    var selectedProvider by remember { mutableStateOf("gemini") }
    var apiKeyInput by remember { mutableStateOf("") }
    var priorityInput by remember { mutableStateOf("1") }
    var modelChainInput by remember { mutableStateOf("gemini-2.5-flash") }
    var providerBaseUrl by remember { mutableStateOf("") }
    var slotActive by remember { mutableStateOf(true) }

    LaunchedEffect(uiState.isBusy, uiState.errorMessage, uiState.apiKeys) {
        if (pendingKeySave && !uiState.isBusy) {
            pendingKeySave = false
            if (uiState.errorMessage == null) {
                editingSlotId = null
                apiKeyInput = ""
            }
        }
        if (editingSlotId != null && uiState.apiKeys.none { it.id == editingSlotId }) {
            editingSlotId = null
        }
    }

    // Remote GCS form
    var gcsBucket by remember(uiState.remoteGcsConfig?.bucketName) {
        mutableStateOf(uiState.remoteGcsConfig?.bucketName ?: uiState.gcsConfig?.bucketName.orEmpty())
    }
    var gcsPrefix by remember(uiState.remoteGcsConfig?.prefix) {
        mutableStateOf(uiState.remoteGcsConfig?.prefix ?: uiState.gcsConfig?.prefix.orEmpty())
    }
    var gcsAuthMode by remember(uiState.remoteGcsConfig?.authMode) {
        mutableStateOf(uiState.remoteGcsConfig?.authMode ?: GCS_AUTH_MODE_SERVICE_ACCOUNT)
    }
    var gcsCredInput by remember { mutableStateOf("") }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // 1. Server URL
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
                        text = "Backend Server Endpoint",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold,
                    )
                    OutlinedTextField(
                        value = serverUrlInput,
                        onValueChange = { serverUrlInput = it },
                        label = { Text("FastAPI Server URL") },
                        placeholder = { Text("http://10.0.2.2:8000") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = { onSetServerUrl(serverUrlInput) },
                        enabled = serverUrlInput.isNotBlank(),
                    ) {
                        Text("Apply Server URL")
                    }
                }
            }
        }

        // 2. Account / Auth / DPDP Delete Account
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
                        text = "Account & Session (DPDP Compliant)",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold,
                    )
                    if (uiState.authUser != null) {
                        val user = uiState.authUser
                        Text(
                            text = "Signed in as ${user.email}",
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "Verified: ${if (user.emailVerified) "Yes" else "Pending"} • Google Link: ${user.hasGoogleLink}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        uiState.tokenUsage?.let { usage ->
                            Card(
                                colors = CardDefaults.cardColors(
                                    containerColor = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f),
                                ),
                            ) {
                                Text(
                                    text = "Token Usage: ${usage.entries.joinToString(" • ") { "${it.key}=${it.value}" }}",
                                    style = MaterialTheme.typography.labelSmall,
                                    modifier = Modifier.padding(8.dp),
                                )
                            }
                        }
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(onClick = onRefreshMe) {
                                Icon(Icons.Default.Refresh, contentDescription = null)
                                Spacer(Modifier.padding(horizontal = 3.dp))
                                Text("Refresh Profile")
                            }
                            OutlinedButton(onClick = onLogout) {
                                Text("Logout")
                            }
                            Button(
                                onClick = { showDeleteAccountConfirm = true },
                                colors = ButtonDefaults.buttonColors(containerColor = statusColors.error),
                            ) {
                                Text("DPDP Delete Account")
                            }
                        }
                    } else {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("login" to "Login", "signup" to "Signup", "verify" to "Verify Email", "reset" to "Reset PW")
                                .forEach { (key, label) ->
                                    FilterChip(
                                        selected = authTab == key,
                                        onClick = { authTab = key },
                                        label = { Text(label) },
                                    )
                                }
                        }

                        when (authTab) {
                            "login", "signup" -> {
                                OutlinedTextField(
                                    value = email,
                                    onValueChange = { email = it },
                                    label = { Text("Email") },
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedTextField(
                                    value = password,
                                    onValueChange = { password = it },
                                    label = { Text("Password") },
                                    visualTransformation = PasswordVisualTransformation(),
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Button(
                                    onClick = {
                                        if (authTab == "login") onLogin(email.trim(), password)
                                        else onSignup(email.trim(), password)
                                    },
                                    enabled = !uiState.isBusy && email.isNotBlank() && password.isNotBlank(),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text(if (authTab == "login") "Login" else "Create Account")
                                }
                            }
                            "verify" -> {
                                OutlinedTextField(
                                    value = verifyToken,
                                    onValueChange = { verifyToken = it },
                                    label = { Text("Email Verification Token") },
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Button(
                                    onClick = { onVerifyEmail(verifyToken.trim()) },
                                    enabled = !uiState.isBusy && verifyToken.isNotBlank(),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text("Verify Email")
                                }
                            }
                            else -> {
                                OutlinedTextField(
                                    value = email,
                                    onValueChange = { email = it },
                                    label = { Text("Account Email") },
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedButton(
                                    onClick = { onForgotPassword(email.trim()) },
                                    enabled = !uiState.isBusy && email.isNotBlank(),
                                ) {
                                    Text("Request Reset Token")
                                }
                                OutlinedTextField(
                                    value = resetToken,
                                    onValueChange = { resetToken = it },
                                    label = { Text("Reset Token") },
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedTextField(
                                    value = newPassword,
                                    onValueChange = { newPassword = it },
                                    label = { Text("New Password") },
                                    visualTransformation = PasswordVisualTransformation(),
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Button(
                                    onClick = { onResetPassword(resetToken.trim(), newPassword) },
                                    enabled = !uiState.isBusy && resetToken.isNotBlank() && newPassword.isNotBlank(),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text("Reset Password")
                                }
                            }
                        }
                    }
                }
            }
        }

        // 3. BYOK AI Provider Vault
        item {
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
                            text = "BYOK AI Provider Vault",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                        OutlinedButton(onClick = onRefreshApiKeys, enabled = !uiState.isBusy) {
                            Icon(Icons.Default.Refresh, contentDescription = null)
                            Text("Sync")
                        }
                    }

                    if (uiState.apiKeys.isEmpty()) {
                        Text(
                            text = "No saved provider slots loaded. Add a BYOK key below or tap Sync.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    } else {
                        uiState.apiKeys.forEach { slot ->
                            Card(
                                colors = CardDefaults.cardColors(
                                    containerColor = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.45f),
                                ),
                            ) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(10.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = "P${slot.priority} • ${slot.provider.uppercase()} (${slot.maskedKey.ifBlank { "configured" }})",
                                            style = MaterialTheme.typography.bodyMedium,
                                            fontWeight = FontWeight.SemiBold,
                                        )
                                        Text(
                                            text = "Models: ${slot.modelChain.joinToString(", ").ifBlank { "default" }} • Active: ${slot.isActive}",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                    Row {
                                        IconButton(
                                            onClick = {
                                                editingSlotId = slot.id
                                                selectedProvider = slot.provider.lowercase()
                                                    .takeIf { it in BYOK_PROVIDERS }
                                                    ?: selectedProvider
                                                apiKeyInput = ""
                                                priorityInput = slot.priority.toString()
                                                modelChainInput = slot.modelChain.joinToString(", ")
                                                providerBaseUrl = slot.baseUrl.orEmpty()
                                                slotActive = slot.isActive
                                            },
                                        ) {
                                            Icon(Icons.Default.Edit, contentDescription = "Edit Slot")
                                        }
                                        IconButton(onClick = { onTestApiKey(slot.id) }) {
                                            Icon(Icons.Default.PlayArrow, contentDescription = "Ping Test", tint = statusColors.ok)
                                        }
                                        IconButton(onClick = { onDeleteApiKey(slot.id) }) {
                                            Icon(Icons.Default.Delete, contentDescription = "Delete Key", tint = statusColors.error)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = if (editingSlotId != null) {
                                "Update Provider Slot ($editingSlotId)"
                            } else {
                                "Add / Update Provider Key"
                            },
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.SemiBold,
                        )
                        if (editingSlotId != null) {
                            TextButton(
                                onClick = {
                                    editingSlotId = null
                                    apiKeyInput = ""
                                    priorityInput = "1"
                                    modelChainInput = "gemini-2.5-flash"
                                    providerBaseUrl = ""
                                    slotActive = true
                                },
                            ) {
                                Text("Cancel Edit")
                            }
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        BYOK_PROVIDERS.forEach { prov ->
                            FilterChip(
                                selected = selectedProvider == prov,
                                onClick = { selectedProvider = prov },
                                label = { Text(prov) },
                            )
                        }
                    }
                    OutlinedTextField(
                        value = apiKeyInput,
                        onValueChange = { apiKeyInput = it },
                        label = {
                            Text(
                                if (editingSlotId != null) {
                                    "API Key (${selectedProvider}, leave blank to keep existing)"
                                } else {
                                    "API Key (${selectedProvider})"
                                },
                            )
                        },
                        visualTransformation = PasswordVisualTransformation(),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = priorityInput,
                            onValueChange = { priorityInput = it },
                            label = { Text("Priority") },
                            singleLine = true,
                            modifier = Modifier.weight(0.35f),
                        )
                        OutlinedTextField(
                            value = modelChainInput,
                            onValueChange = { modelChainInput = it },
                            label = { Text("Models (comma-separated)") },
                            singleLine = true,
                            modifier = Modifier.weight(0.65f),
                        )
                    }
                    if (selectedProvider == "ollama" || selectedProvider == "openai" || selectedProvider == "openrouter") {
                        OutlinedTextField(
                            value = providerBaseUrl,
                            onValueChange = { providerBaseUrl = it },
                            label = { Text("Custom Base URL (optional)") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("Slot Active", style = MaterialTheme.typography.bodyMedium)
                        Switch(checked = slotActive, onCheckedChange = { slotActive = it })
                    }
                    Button(
                        onClick = {
                            val models = modelChainInput.split(',').map { it.trim() }.filter { it.isNotEmpty() }
                            pendingKeySave = true
                            onSaveApiKey(
                                selectedProvider,
                                apiKeyInput.trim().ifBlank { null },
                                editingSlotId,
                                priorityInput.toIntOrNull() ?: 1,
                                models,
                                providerBaseUrl.trim().ifBlank { null },
                                slotActive,
                            )
                        },
                        enabled = !uiState.isBusy && (editingSlotId != null || apiKeyInput.isNotBlank()),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(if (editingSlotId != null) "Update BYOK Key Slot" else "Save BYOK Key Slot")
                    }
                }
            }
        }

        // 4. GCS Bucket Config & Test
        item {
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
                            text = "Google Cloud Storage (GCS) Bucket",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                        )
                        OutlinedButton(onClick = onRefreshRemoteGcs, enabled = !uiState.isBusy) {
                            Icon(Icons.Default.Refresh, contentDescription = null)
                            Text("Load")
                        }
                    }
                    uiState.remoteGcsLeastPrivilegeNote?.let { note ->
                        Text(
                            text = note,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    uiState.remoteGcsConfig?.let { cfg ->
                        Text(
                            text = "Current: gs://${cfg.bucketName}/${cfg.prefix} • Credentials: ${cfg.maskedCredential.ifBlank { if (cfg.hasCredentials) "saved" else "none" }}",
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                    OutlinedTextField(
                        value = gcsBucket,
                        onValueChange = { gcsBucket = it },
                        label = { Text("Bucket Name") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = gcsPrefix,
                        onValueChange = { gcsPrefix = it },
                        label = { Text("Prefix (optional)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(
                            selected = gcsAuthMode == GCS_AUTH_MODE_SERVICE_ACCOUNT,
                            onClick = { gcsAuthMode = GCS_AUTH_MODE_SERVICE_ACCOUNT },
                            label = { Text("Service Account JSON") },
                        )
                        FilterChip(
                            selected = gcsAuthMode == GCS_AUTH_MODE_OAUTH_REFRESH,
                            onClick = { gcsAuthMode = GCS_AUTH_MODE_OAUTH_REFRESH },
                            label = { Text("OAuth Refresh Token") },
                        )
                    }
                    OutlinedTextField(
                        value = gcsCredInput,
                        onValueChange = { gcsCredInput = it },
                        label = {
                            Text(
                                if (gcsAuthMode == GCS_AUTH_MODE_SERVICE_ACCOUNT) "Service Account JSON (never hardcoded)"
                                else "OAuth Refresh Token",
                            )
                        },
                        minLines = 2,
                        maxLines = 5,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = {
                                val cred = gcsCredInput.trim().ifBlank { null }
                                onSaveRemoteGcs(
                                    gcsBucket.trim(),
                                    gcsPrefix.trim(),
                                    gcsAuthMode,
                                    if (gcsAuthMode == GCS_AUTH_MODE_SERVICE_ACCOUNT) cred else null,
                                    if (gcsAuthMode == GCS_AUTH_MODE_OAUTH_REFRESH) cred else null,
                                )
                                gcsCredInput = ""
                            },
                            enabled = !uiState.isBusy && gcsBucket.isNotBlank(),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("Save GCS")
                        }
                        OutlinedButton(
                            onClick = onTestRemoteGcs,
                            enabled = !uiState.isBusy,
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("Test GCS")
                        }
                    }
                }
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }

    if (showDeleteAccountConfirm) {
        AlertDialog(
            onDismissRequest = { showDeleteAccountConfirm = false },
            title = { Text("Delete Account (DPDP)") },
            text = { Text("This permanently deletes your server account, jobs, and BYOK keys. Offline Room v5 projects remain on this device.") },
            confirmButton = {
                Button(
                    onClick = {
                        showDeleteAccountConfirm = false
                        onDeleteAccount()
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = statusColors.error),
                ) {
                    Text("Delete Permanently")
                }
            },
            dismissButton = {
                TextButton(onClick = { showDeleteAccountConfirm = false }) { Text("Cancel") }
            },
        )
    }
}
